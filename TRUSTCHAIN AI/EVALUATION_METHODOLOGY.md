# Evaluation Methodology (`EVALUATION_METHODOLOGY.md`)

**Status**: `Implemented` & `Tested`.

## 1. Execution Architecture
`EvaluationLabService.run_evaluation()` executes the real TrustChain AI retrieval, claim extraction, NLI, contradiction, and missing-information pipelines on every sample in a versioned dataset (`phase6_single_engine`, `phase7_multi_agent`, `phase7_adversarial`, `phase8_verified`).

## 2. Core Metrics & Sample Size Honesty
Every metric reports exact sample counts (`sample_counts`) and returns `None` (`N/A` in UI) when the required ground-truth labels are absent:
- Classification: `accuracy`, `precision`, `recall`, `f1`, `false_positive_rate`, `false_negative_rate`.
- Retrieval & Citations: `evidence_retrieval_precision`, `evidence_retrieval_recall`, `citation_accuracy`.
- Specialized Checks: `contradiction_detection_accuracy`, `missing_info_detection_accuracy`, `claim_extraction_accuracy`.
- Safety & Oversight: `verification_coverage`, `unsupported_finding_rate`, `human_disagreement_rate`.
- Insufficient Sample Guard: Runs with `sample_size < 10` set `insufficient_sample_size = true` with an explicit warning.

## 3. Calibration & Signal Separation
- Calibration reports `brier_score`, 5-bin `expected_calibration_error` (ECE), `reliability_bins`, `calibration_by_domain`, and `calibration_by_verification_method`.
- **Strict Separation**: `model_confidence`, `retrieval_similarity`, `nli_entailment`/`nli_contradiction`, `heuristic_score`, and `human_reviewed_correctness` are reported as distinct signals and never collapsed into a single synthetic score.

## 4. Regression Detection & Promotion Policy
Every `EvaluationRunDetail` records `app_version`, `model_provider`, `model_identifier`, `model_version`, `prompt_version`, `retrieval_config`, `dataset_version`, `domain`, `execution_config`, `cost_usd`, and `avg_latency_ms`.
`/api/evaluation/compare` evaluates configurable thresholds (`max_accuracy_drop`, `max_fpr_increase`, `max_fnr_increase`, `max_citation_drop`, `max_latency_increase_pct`, `max_cost_increase_pct`) plus per-domain accuracy degradation.
Automatic promotion (`auto_promote_allowed`) is strictly blocked whenever regressions exist OR `sample_size < 20`.
