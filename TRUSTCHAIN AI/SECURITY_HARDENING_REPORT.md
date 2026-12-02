# Security Hardening Report (`SECURITY_HARDENING_REPORT.md`)

**Disclaimer**: This report summarizes automated security and multi-tenant isolation testing conducted in TrustChain AI. It is **not** an independent third-party penetration test or compliance certification.

## 1. Cross-Tenant Isolation Verified (`test_phase9_14_comprehensive_security_token_rotation_and_cross_tenant` & `test_productization_phase9.py`)
All cross-organization access attempts returned `403 Forbidden` (or `404` / empty org-filtered lists) across:
- Audits (`GET /api/audits/{id}`, `/results`, `/quality-summary`, `/extraction-quality`, `/feedback`)
- Documents & Versions (`GET /api/documents/{id}/versions`, S3/local `StorageService.read_document` & `generate_presigned_url`)
- Investigations (`GET /api/investigations/{id}/results`, `/risks`, `POST /budget`)
- Claims & Evidence (`GET /api/audits/{id}/claims`, `/evidence`)
- Reports & Exports (`GET /api/audits/{id}/export/pdf`, `/export/csv`, `/api/investigations/{id}/export/pdf`)
- Evaluation Datasets & Annotations (`GET /api/evaluation/datasets/{id}/export/json`, `POST /annotations`)
- Cost Records & Cached Results (`cost_routing_service.get_cached` org-scoped)
- Background Tasks (`GET /api/tasks`) & SSE Streams (`GET /api/audits/{id}/stream`)
- Connector Configurations (`POST /api/connectors/{id}/disconnect`)

## 2. Authentication, Token Lifecycle & Injection Hardening
| Control | Verification | Severity | Status |
|---|---|---|---|
| Refresh Token Rotation | Old rotated `tc_refresh_token` rejected with `401` on reuse | Critical | Passed |
| Logout Revocation | Refresh token rejected with `401` after `/api/auth/logout` | High | Passed |
| Expired JWT Rejection | Expired access token rejected with `401` (`SEC-01`) | Critical | Passed |
| RBAC Enforcement | `Viewer` blocked (`403`) from upload, annotation, connector config | High | Passed |
| Upload & Path Traversal | `../../etc/passwd` & fake PDF header rejected (`400`, `SEC-03`) | Critical | Passed |
| Prompt Injection & Tool RBAC | Directives redacted (`[REDACTED_UNTRUSTED_DIRECTIVE]`) & server-side `TOOL_PERMISSION_MATRIX` enforces `PermissionError` (`SEC-04`) | Critical | Passed |
| Secret Redaction in Logs | `redact_sensitive_text()` masks `Bearer` tokens, `sk-*`, `AIza*`, `sk-ant-*`, passwords | Critical | Passed |
| Audit Event Integrity | SHA-256 hash chain & tamper detection (`SEC-07`) | High | Passed |

> [!NOTE]
> Input sanitization alone is not treated as a complete defense against prompt injection; uploaded documents and external retrieved excerpts remain untrusted data, and all tool permissions and organization boundaries are enforced server-side.
