# Disaster Recovery & Backup Validation (`DISASTER_RECOVERY_TEST.md`)

**Status**:
- SQLite binary backup, SHA-256 checksum verification, isolated restore probe (`PRAGMA integrity_check`), and record count verification: `Tested locally` & `Passed`.
- PostgreSQL `pg_dump` / `pg_restore` implementation: `Implemented` in `backend/app/services/backup_service.py`; live PostgreSQL restore `Blocked` (`pg_dump`/PostgreSQL unavailable on local host).

## 1. Measured Local DR Verification (`2026-12-01`)
- **Backup ID**: `BKP-BB26AC21` (`BKP-BB26AC21_20261201_144245.db`)
- **Size**: `5,718,016` bytes
- **SHA-256**: `94b4b2d4b070cbf9e959326b379ed5e9b9d635fed0704da6a7a134877508e860`
- **Isolated Restore Check**: `verified=True`, `integrity_check="ok"`, `tables_count=59`, `investigations_recovered=45`, `background_tasks_recovered=89`

## 2. Production Disaster Recovery Targets & Policy
- **Target RPO (Recovery Point Objective)**: `<= 15 minutes` (via WAL archiving / automated snapshots on PostgreSQL).
- **Target RTO (Recovery Time Objective)**: `<= 30 minutes` (automated restore + `app.database.migrate` check + container startup).
- **Backup Frequency**: Daily full `pg_dump -F c` + continuous WAL / point-in-time recovery in production.
- **Retention & Encryption**: 30–90 days encrypted at rest (`AES-256` / KMS) with SHA-256 manifest verification.
- **Responsibilities**: Platform Ops owns DB/S3 backups & secret rotation; Security Lead verifies audit-chain integrity (`POST /api/integrity/verify`) post-restore.
