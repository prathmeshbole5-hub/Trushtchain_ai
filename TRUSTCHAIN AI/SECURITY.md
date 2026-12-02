# TrustChain AI — Security Architecture

## Authentication & Session Management
- **Password Hashing**: Argon2id via `argon2-cffi`. Plaintext passwords are never stored or logged.
- **Tokens & Cookies**: Short-lived JWT access tokens (30 min default) and rotated SHA-256-hashed refresh tokens stored in `HttpOnly`, `SameSite=Lax` cookies (`Secure=True` when `COOKIE_SECURE=true`).
- **CSRF Protection**: Double-submit CSRF cookie (`tc_csrf_token`) validated against `X-CSRF-Token` on state-changing cookie-authenticated requests.
- **Brute-Force Protection**: Sliding-window rate limiting on `/api/auth/login` plus 5-minute account lockout after 5 consecutive failed attempts.

## Role-Based Access Control (RBAC) & Tenant Isolation
- Roles: `Super Admin`, `Organization Admin`, `Auditor`, `Reviewer`, `Viewer`.
- Every tenant-owned record (`Audit`, `Investigation`) is scoped to `organization_id`.
- `X-Organization-Id` headers are always validated against `OrganizationMembership` in the database; unauthorized cross-organization access returns `403 Forbidden`.

## Document Upload & Storage Security
- Magic-byte file signature validation (`%PDF-`, DOCX `PK\x03\x04` + `[Content_Types].xml`, PNG, JPEG, UTF-8 TXT).
- Path traversal prevention and randomized storage keys.
- Supports local storage (dev) and S3-compatible object storage with AES-256 server-side encryption (prod).

## Tamper-Evident Audit Integrity
- Every `AuditEvent` is chained via `current_hash = SHA256(previous_hash + ":" + canonical_payload_hash)`.
- Optional HMAC-SHA256 signed `IntegrityCheckpoint` records anchor chain heads.
- **Limitation**: Local hash chaining detects tampering of individual rows; a privileged attacker with database and signing-key access could rewrite an entire chain unless checkpoints are exported externally.
