import logging
import re
from dataclasses import dataclass
from app.core.config import settings
from app.core.llm_provider import llm_provider
from app.services.claim_extraction_service import ExtractedClaimData
from app.services.document_service import ExtractedChunk

logger = logging.getLogger(__name__)


@dataclass
class NLIResult:
    label: str  # Entailment | Contradiction | Neutral
    entailment_score: float
    contradiction_score: float
    neutral_score: float
    model_name: str
    backend: str  # huggingface_nli | llm_nli | heuristic_nli
    rationale: str


class NLIVerificationService:
    """
    Natural Language Inference (NLI) service for claim-evidence verification.
    Supports Hugging Face CrossEncoder (when transformers/torch are installed),
    LLM-assisted NLI, and a transparent heuristic NLI fallback.
    """

    def __init__(self) -> None:
        self._cross_encoder = None
        self._attempted = False

    def _get_cross_encoder(self):
        if self._attempted:
            return self._cross_encoder
        self._attempted = True
        try:
            from sentence_transformers import CrossEncoder

            self._cross_encoder = CrossEncoder(settings.NLI_MODEL)
            logger.info("Loaded NLI CrossEncoder: %s", settings.NLI_MODEL)
        except Exception as exc:
            logger.info("NLI CrossEncoder unavailable (%s); using heuristic/LLM NLI fallback.", exc)
            self._cross_encoder = None
        return self._cross_encoder

    @property
    def backend_name(self) -> str:
        if self._get_cross_encoder() is not None:
            return "huggingface_nli"
        if llm_provider.is_ai_available:
            return "llm_nli"
        return "heuristic_nli_fallback"

    async def classify(
        self,
        claim: ExtractedClaimData,
        chunk: ExtractedChunk,
        hybrid_score: float,
    ) -> NLIResult:
        ce = self._get_cross_encoder()
        if ce is not None:
            try:
                scores = ce.predict([(chunk.text, claim.text)], apply_softmax=True)[0]
                # Standard NLI label order for nli-deberta-v3: [contradiction, entailment, neutral]
                c_score = float(scores[0])
                e_score = float(scores[1])
                n_score = float(scores[2])
                label = (
                    "Entailment"
                    if e_score >= c_score and e_score >= n_score
                    else "Contradiction"
                    if c_score >= e_score and c_score >= n_score
                    else "Neutral"
                )
                return NLIResult(
                    label=label,
                    entailment_score=round(e_score, 4),
                    contradiction_score=round(c_score, 4),
                    neutral_score=round(n_score, 4),
                    model_name=settings.NLI_MODEL,
                    backend="huggingface_nli",
                    rationale=f"NLI CrossEncoder classified relationship as {label} (E={e_score:.2f}, C={c_score:.2f}, N={n_score:.2f}).",
                )
            except Exception as exc:
                logger.warning("CrossEncoder inference failed (%s); falling back.", exc)

        if llm_provider.is_ai_available:
            system_prompt = (
                "You are an NLI verifier. Given PREMISE (evidence) and HYPOTHESIS (claim), "
                "return JSON with: label ('Entailment'|'Contradiction'|'Neutral'), "
                "entailment_score (0..1), contradiction_score (0..1), neutral_score (0..1), rationale (string). "
                "Scores should sum to ~1.0."
            )
            user_prompt = f"PREMISE (Page {chunk.page_number}): {chunk.text}\nHYPOTHESIS (Page {claim.page_number}): {claim.text}"
            res = await llm_provider.generate_json(system_prompt, user_prompt)
            if res and res.get("label") in ("Entailment", "Contradiction", "Neutral"):
                return NLIResult(
                    label=res["label"],
                    entailment_score=round(float(res.get("entailment_score", 0.33)), 4),
                    contradiction_score=round(float(res.get("contradiction_score", 0.33)), 4),
                    neutral_score=round(float(res.get("neutral_score", 0.34)), 4),
                    model_name=f"llm-nli:{llm_provider.resolve_active_provider()[1]}",
                    backend="llm_nli",
                    rationale=str(res.get("rationale") or "LLM-assisted NLI classification."),
                )

        return self._heuristic_nli(claim, chunk, hybrid_score)

    def _heuristic_nli(
        self,
        claim: ExtractedClaimData,
        chunk: ExtractedChunk,
        hybrid_score: float,
    ) -> NLIResult:
        claim_nums = {round(n["value"], 4) for n in claim.numerical_values if "value" in n}
        chunk_nums = self._extract_nums(chunk.text)

        neg_words = ("not ", "never ", "no ", "failed ", "without ", "unable ", "cannot ", "lack ")
        claim_neg = any(w in claim.text.lower() for w in neg_words)
        chunk_neg = any(w in chunk.text.lower() for w in neg_words)

        # Contradiction signals
        if claim_nums and chunk_nums and hybrid_score >= 0.20:
            if not claim_nums.intersection(chunk_nums) and chunk.page_number != claim.page_number:
                c_s, e_s, n_s = 0.78, 0.08, 0.14
                return NLIResult(
                    label="Contradiction",
                    entailment_score=e_s,
                    contradiction_score=c_s,
                    neutral_score=n_s,
                    model_name="heuristic-nli-v1",
                    backend="heuristic_nli",
                    rationale=f"Evidence on p.{chunk.page_number} reports conflicting numerical values {sorted(chunk_nums)[:3]} vs claim {sorted(claim_nums)[:3]}.",
                )

        if claim_neg != chunk_neg and hybrid_score >= 0.25:
            c_s, e_s, n_s = 0.71, 0.11, 0.18
            return NLIResult(
                label="Contradiction",
                entailment_score=e_s,
                contradiction_score=c_s,
                neutral_score=n_s,
                model_name="heuristic-nli-v1",
                backend="heuristic_nli",
                rationale=f"Negation asymmetry detected between claim and evidence on p.{chunk.page_number}.",
            )

        # Entailment signals
        if hybrid_score >= 0.34:
            if claim_nums and claim_nums.intersection(chunk_nums):
                e_s, c_s, n_s = 0.82, 0.05, 0.13
                return NLIResult(
                    label="Entailment",
                    entailment_score=e_s,
                    contradiction_score=c_s,
                    neutral_score=n_s,
                    model_name="heuristic-nli-v1",
                    backend="heuristic_nli",
                    rationale=f"Evidence on p.{chunk.page_number} aligns semantically and matches numerical figures.",
                )
            if chunk.page_number != claim.page_number:
                e_s, c_s, n_s = 0.68, 0.08, 0.24
                return NLIResult(
                    label="Entailment",
                    entailment_score=e_s,
                    contradiction_score=c_s,
                    neutral_score=n_s,
                    model_name="heuristic-nli-v1",
                    backend="heuristic_nli",
                    rationale=f"Cross-page evidence on p.{chunk.page_number} semantically aligns with claim (hybrid score {hybrid_score:.2f}).",
                )

        # Neutral
        n_s = 0.68 if hybrid_score >= 0.18 else 0.80
        e_s = round(min(0.28, hybrid_score * 0.6), 4)
        c_s = round(1.0 - n_s - e_s, 4)
        return NLIResult(
            label="Neutral",
            entailment_score=e_s,
            contradiction_score=max(0.0, c_s),
            neutral_score=n_s,
            model_name="heuristic-nli-v1",
            backend="heuristic_nli",
            rationale=f"Excerpt on p.{chunk.page_number} is topically related (hybrid {hybrid_score:.2f}) but does not conclusively entail or refute.",
        )

    @staticmethod
    def _extract_nums(text: str) -> set[float]:
        nums: set[float] = set()
        for m in re.finditer(r"\b\d{1,3}(?:,\d{3})*(?:\.\d+)?|\b\d+(?:\.\d+)?", text):
            raw = m.group(0).replace(",", "")
            if re.fullmatch(r"(19|20)\d{2}", raw):
                continue
            try:
                nums.add(round(float(raw), 4))
            except ValueError:
                pass
        return nums


nli_verification_service = NLIVerificationService()
