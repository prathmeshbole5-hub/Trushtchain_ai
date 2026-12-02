# Security & Privacy Validation Report (`SECURITY_VALIDATION.md`)

**Disclaimer**: This document records TrustChain AI's internal automated security validation and Phase 9 hardening review. It is **not** a formal compliance certification or independent third-party penetration test.

## 1. Phase 9 Security Hardening Remediations
During the Phase 9.1 repository audit, several legacy Phase 1–4 endpoints lacked `AuthContext` / `organization_id` checks. All of the following were remediated and retested:
- `backend/app/api/audits.py`: Scoped `/audits/{audit_id}/feedback`, `/feedback/analytics`, `/audits/{audit_id}/extraction-quality`, `/models/*`, and added `Last-Event-ID` + auth to SSE streams.
- `backend/app/api/investigations.py`: Scoped `DELETE /audits/{audit_id}/chat`, `/documents/{audit_id}/versions`, `/documents/compare`, `/comparisons/{comparison_id}`, and `/investigations/{investigation_id}/risks`.
- `backend/app/api/security_ops.py`: Added `_verify_scope_belongs_to_org()` to `/api/integrity/verify` and `/api/integrity/{scope_id}/checkpoint`.
- `backend/app/api/phase8_ops.py`: Added organization ownership check to `/api/investigations/{investigation_id}/budget`.

## 2. Measured Security Validation Suite Results (`2026-12-01`)
Executed via `security_validation_service.run_validation_suite()` and `pytest tests/test_security_phase5.py tests/test_productization_phase9.py`:

| Test Case | Expected Result | Actual Result | Pass/Fail | Severity | Remediation | Retest Status |
|---|---|---|---|---|---|---|
| `SEC-01` | Expired JWT rejected with 401 | Rejected HTTP 401 | Pass | Critical | Verified | Passed |
| `SEC-02` | Viewer role cannot upload or manage org | Viewer permissions=`['view_results']` | Pass | High | Verified | Passed |
| `SEC-03` | Path traversal & invalid magic bytes rejected | `path_blocked=True, sig_blocked=True` | Pass | Critical | Verified | Passed |
| `SEC-04` | Prompt injection neutralized & unauthorized agent tool blocked | `sanitized=True, tool_blocked=True` | Pass | Critical | Verified | Passed |
| `SEC-05` | Connector credentials encrypted at rest | `plaintext_hidden=True, roundtrip=True` | Pass | Critical | Verified | Passed |
| `SEC-06` | Organization-scoped cache isolation enforced | `cross_tenant_rows=0` | Pass | High | Verified | Passed |
| `SEC-07` | Audit event SHA-256 hash chain verified | `status=no_events` / `verified` | Pass | High | Verified | Passed |
| `SEC-08` | Production blocks insecure dev JWT/SQLite defaults | `blocked=True` | Pass | Critical | Verified | Passed |

## 3. Indirect Prompt Injection & Untrusted Document Handling
- Document text and external source excerpts are treated as untrusted input.
- `sanitize_untrusted_text()` strips embedded directive patterns before prompt construction.
- `BaseAgent.assert_tool_permission()` enforces server-side `TOOL_PERMISSION_MATRIX` so model output cannot escalate tools or bypass `require_permission()`.
- `AgentFindingContract` schema rejects self-assertions of `Verified by evidence`.
