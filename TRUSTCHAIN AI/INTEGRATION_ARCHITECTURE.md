# Integration Architecture (`INTEGRATION_ARCHITECTURE.md`)

**Status**: `Implemented` (Connector Registry, Encrypted Vault, RBAC, Lifecycle & Import Logs); `Blocked` for Live External OAuth Sync until provider client IDs/secrets are configured.

## 1. Connector Registry
Managed via `backend/app/services/connector_service.py` and `/api/connectors`:
- `google_drive` (OAuth2, scope `drive.readonly`) — `Not Connected` when `GOOGLE_DRIVE_CLIENT_ID` is unset.
- `onedrive` (OAuth2, scopes `Files.Read.All`, `offline_access`) — `Not Connected` when `ONEDRIVE_CLIENT_ID` is unset.
- `sharepoint` (OAuth2, scopes `Sites.Read.All`, `Files.Read.All`) — `Planned`.
- `dropbox` (OAuth2, scope `files.content.read`) — `Planned`.
- `enterprise_repo` (S3 / WebDAV service credential) — `Not Connected` until configured.

## 2. Credential Security & Lifecycle
- **Encryption at Rest**: Credentials are encrypted via PBKDF2-HMAC-SHA256 key derivation + SHA-256 CTR stream + HMAC-SHA256 authentication tag (`encrypt_credentials` / `decrypt_credentials`), never stored in plaintext or exposed to frontend code.
- **Honest Connection Handling**: Unconfigured OAuth providers reject simulated credential payloads (`400 Bad Request`) and never fake a `Connected` state.
- **Token Expiry & Revocation**: Expired tokens automatically surface status `Error`; `/api/connectors/{id}/disconnect` wipes stored credentials and transitions status to `Revoked`.
- **Tenant Isolation & Logging**: All configs (`connector_configs`) and import records (`connector_import_logs`) are scoped to `organization_id` and require `manage_org` for mutations.
