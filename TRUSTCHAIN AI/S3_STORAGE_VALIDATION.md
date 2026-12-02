# S3-Compatible Object Storage Validation (`S3_STORAGE_VALIDATION.md`)

**Status**:
- S3 upload, private ACL, AES-256 SSE, metadata tagging, transient-error retries, org-scoped read/delete, hash verification, short-lived presigned URLs, and cross-organization rejection: `Implemented` & `Passed` against a mocked `boto3` client (`test_phase9_14_s3_storage_abstraction_with_mocked_boto3`).
- Live S3 / MinIO server execution: `Blocked` / `Not tested` (MinIO/Docker unavailable on local workstation).

## 1. Security & Access Controls Enforced in `StorageService`
- **Private by Default**: `put_object` explicitly sets `ACL="private"` and `ServerSideEncryption="AES256"`.
- **Object Metadata**: Stores `{"organization_id": org_id, "sha256": doc_sha}`.
- **Ownership Verification**: `_assert_org_ownership(storage_ref, organization_id)` validates `documents/{organization_id}/` prefix (S3) or `UPLOAD_DIR/{organization_id}/` path (local) before reads, hash checks, deletions, or presigned URL generation (`403 Forbidden` on cross-org access).
- **Presigned URL Expiry**: `generate_presigned_url()` clamps TTL between `30s` and `900s` (default `300s`).
- **Retry Behavior**: `save_document()` retries transient S3 upload errors up to 3 attempts with backoff.
- **Health Probe**: `storage_health()` executes `head_bucket` when `STORAGE_BACKEND=s3` rather than assuming connectivity from env vars.
