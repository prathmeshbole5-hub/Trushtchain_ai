# Live AI Provider Validation (`LIVE_AI_PROVIDER_VALIDATION.md`)

**Status**:
- Provider abstraction, retry/backoff on `429`/`5xx`/timeouts, multi-provider fallback (`openai → gemini → anthropic → explicit heuristic fallback`), provider-reported token extraction, cost persistence, and API-key redaction: `Implemented` & `Passed` via mocked HTTP responses (`test_phase9_14_llm_provider_retries_fallback_usage_and_redaction`).
- Live external LLM API calls (`OPENAI_API_KEY`, `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`): `Blocked` / `Not tested` (no provider API keys configured in this environment; `/api/ops/probe-ai` returned `blocked_no_credentials`).

## 1. Telemetry & Error Classification
`LLMProvider` records sanitized `LLMCallTelemetry` per call (no keys or raw prompts):
- `provider`, `model`, `duration_ms`, `input_tokens`, `output_tokens`, `estimated_cost_usd`
- `provider_reported_usage` (`True` when provider JSON returns `usage`/`usageMetadata`)
- `failure_type`: `timeout | rate_limit | auth_error | provider_outage | malformed_response | network_error`
- `retry_count`, `fallback_used`

## 2. Explicit Fallback Policy
- Transient `rate_limit` (`429`), `provider_outage` (`5xx`), and `timeout` retry up to `LLM_MAX_RETRIES`.
- `auth_error` (`401`/`403`) and `malformed_response` do not waste retries.
- In `auto` mode, failure of primary provider falls back to the next configured provider before falling back explicitly to heuristic mode (`analysis_mode="heuristic_fallback"`), visibly labeled in UI and PDF reports.
