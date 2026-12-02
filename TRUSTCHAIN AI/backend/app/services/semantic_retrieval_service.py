import hashlib
import logging
import re
from dataclasses import dataclass
from typing import Optional
import numpy as np
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from app.core.config import settings
from app.services.document_service import ExtractedChunk

logger = logging.getLogger(__name__)


# Lightweight domain concept expansion for semantic fallback when sentence-transformers is not installed
CONCEPT_GROUPS = [
    {"electricity", "power", "energy", "kwh", "mw", "utility", "bill", "bills", "expenditure"},
    {"annual", "yearly", "year", "annum", "pa"},
    {"reduce", "lower", "decrease", "cut", "savings", "save", "reduction", "drop"},
    {"cost", "expense", "expenditure", "spend", "budget", "fee", "fees", "price", "capex", "opex"},
    {"solar", "photovoltaic", "pv", "renewable", "clean"},
    {"revenue", "income", "sales", "turnover", "earnings"},
    {"latency", "delay", "response", "speed", "duration", "time"},
    {"staff", "employees", "headcount", "team", "specialists", "workforce", "personnel"},
    {"encrypted", "encryption", "security", "tls", "aes", "cipher", "protection"},
    {"compliance", "compliant", "iso", "gdpr", "soc", "regulatory", "policy", "audit"},
]

_WORD_TO_CONCEPT: dict[str, str] = {}
for idx, grp in enumerate(CONCEPT_GROUPS):
    tag = f"__concept_{idx}__"
    for w in grp:
        _WORD_TO_CONCEPT[w] = tag


@dataclass
class RetrievedChunkCandidate:
    chunk: ExtractedChunk
    tfidf_score: float
    semantic_score: float
    hybrid_score: float
    retrieval_method: str
    embedding_model: str


class SemanticRetrievalService:
    """
    Hybrid evidence retrieval engine combining:
    1. TF-IDF lexical similarity
    2. SentenceTransformer dense embeddings (when installed) OR
       LSA + Concept-Expanded semantic similarity fallback.
    Caches chunk embeddings by SHA-256 content hash.
    """

    def __init__(self) -> None:
        self._st_model = None
        self._st_attempted = False
        self._embedding_cache: dict[str, np.ndarray] = {}

    def _get_st_model(self):
        if self._st_attempted:
            return self._st_model
        self._st_attempted = True
        try:
            from sentence_transformers import SentenceTransformer

            self._st_model = SentenceTransformer(settings.EMBEDDING_MODEL)
            logger.info("Loaded SentenceTransformer model: %s", settings.EMBEDDING_MODEL)
        except Exception as exc:
            logger.info("SentenceTransformer unavailable (%s); using Hybrid TF-IDF + LSA semantic fallback.", exc)
            self._st_model = None
        return self._st_model

    @property
    def backend_name(self) -> str:
        return "sentence_transformers" if self._get_st_model() is not None else "hybrid_tfidf_lsa_fallback"

    @staticmethod
    def _expand_concepts(text: str) -> str:
        tokens = re.findall(r"[a-zA-Z0-9]+", text.lower())
        extra = [_WORD_TO_CONCEPT[t] for t in tokens if t in _WORD_TO_CONCEPT]
        if not extra:
            return text
        return f"{text} {' '.join(extra)}"

    def _encode_with_cache(self, texts: list[str], model) -> np.ndarray:
        missing_indices: list[int] = []
        missing_texts: list[str] = []
        results: list[Optional[np.ndarray]] = [None] * len(texts)

        for i, txt in enumerate(texts):
            key = f"{settings.EMBEDDING_MODEL}:{hashlib.sha256(txt.encode('utf-8')).hexdigest()}"
            if key in self._embedding_cache:
                results[i] = self._embedding_cache[key]
            else:
                missing_indices.append(i)
                missing_texts.append(txt)

        if missing_texts:
            encoded = model.encode(missing_texts, normalize_embeddings=True, show_progress_bar=False)
            for idx, vec in zip(missing_indices, encoded):
                txt = texts[idx]
                key = f"{settings.EMBEDDING_MODEL}:{hashlib.sha256(txt.encode('utf-8')).hexdigest()}"
                arr = np.asarray(vec, dtype=np.float32)
                self._embedding_cache[key] = arr
                results[idx] = arr

        return np.vstack([r for r in results if r is not None])

    def retrieve_for_claims(
        self,
        claim_texts: list[str],
        chunks: list[ExtractedChunk],
        top_k: int | None = None,
        min_hybrid_score: float = 0.08,
    ) -> list[list[RetrievedChunkCandidate]]:
        if not claim_texts or not chunks:
            return [[] for _ in claim_texts]

        k = top_k or settings.RETRIEVAL_TOP_K
        w_tfidf = settings.TFIDF_WEIGHT
        w_sem = settings.SEMANTIC_WEIGHT

        chunk_texts = [c.text for c in chunks]

        # 1. TF-IDF matrix
        tfidf_vec = TfidfVectorizer(stop_words="english", ngram_range=(1, 2), max_features=5000)
        try:
            chunk_tfidf = tfidf_vec.fit_transform(chunk_texts)
            claim_tfidf = tfidf_vec.transform(claim_texts)
            tfidf_sims = cosine_similarity(claim_tfidf, chunk_tfidf)
        except ValueError:
            tfidf_sims = np.zeros((len(claim_texts), len(chunks)))

        # 2. Semantic matrix (SentenceTransformer or Concept-Expanded LSA)
        st_model = self._get_st_model()
        if st_model is not None:
            chunk_emb = self._encode_with_cache(chunk_texts, st_model)
            claim_emb = self._encode_with_cache(claim_texts, st_model)
            sem_sims = np.clip(cosine_similarity(claim_emb, chunk_emb), 0.0, 1.0)
            method_name = "hybrid_tfidf_sentence_transformers"
            emb_model_name = settings.EMBEDDING_MODEL
        else:
            exp_chunks = [self._expand_concepts(t) for t in chunk_texts]
            exp_claims = [self._expand_concepts(t) for t in claim_texts]
            sem_vec = TfidfVectorizer(stop_words="english", ngram_range=(1, 2), max_features=6000)
            try:
                all_mat = sem_vec.fit_transform(exp_chunks + exp_claims)
                n_chunks = len(exp_chunks)
                c_mat = all_mat[:n_chunks]
                q_mat = all_mat[n_chunks:]
                raw_concept_sims = cosine_similarity(q_mat, c_mat)

                # Optional LSA smoothing when enough chunks exist
                if n_chunks >= 4:
                    n_comp = min(24, n_chunks - 1, all_mat.shape[1] - 1)
                    if n_comp >= 2:
                        svd = TruncatedSVD(n_components=n_comp, random_state=42)
                        reduced = svd.fit_transform(all_mat)
                        lsa_sims = np.clip(cosine_similarity(reduced[n_chunks:], reduced[:n_chunks]), 0.0, 1.0)
                        sem_sims = 0.65 * raw_concept_sims + 0.35 * lsa_sims
                    else:
                        sem_sims = raw_concept_sims
                else:
                    sem_sims = raw_concept_sims
            except ValueError:
                sem_sims = tfidf_sims
            method_name = "hybrid_tfidf_lsa_concept"
            emb_model_name = "tfidf-lsa-concept-fallback"

        all_results: list[list[RetrievedChunkCandidate]] = []
        for i in range(len(claim_texts)):
            hybrid_row = (w_tfidf * tfidf_sims[i]) + (w_sem * sem_sims[i])
            ranked_indices = np.argsort(hybrid_row)[::-1]
            selected: list[RetrievedChunkCandidate] = []
            for idx in ranked_indices:
                h_score = float(hybrid_row[idx])
                if h_score < min_hybrid_score:
                    break
                selected.append(
                    RetrievedChunkCandidate(
                        chunk=chunks[int(idx)],
                        tfidf_score=round(float(tfidf_sims[i, idx]), 4),
                        semantic_score=round(float(sem_sims[i, idx]), 4),
                        hybrid_score=round(h_score, 4),
                        retrieval_method=method_name,
                        embedding_model=emb_model_name,
                    )
                )
                if len(selected) >= k:
                    break
            all_results.append(selected)

        return all_results


semantic_retrieval_service = SemanticRetrievalService()
