# Backup, Restore & Incident Recovery (`BACKUP_AND_RECOVERY.md`)

**Status**: `Implemented` & `Tested` (SQLite binary checksummed backup & isolated restore verification); Live PostgreSQL `pg_dump`/`pg_restore` procedure `Documented` / `Not yet tested` against live Postgres.

## 1. Automated In-App Backup & Restore Verification
- **Create Backup**: `POST /api/ops/backup` (requires `manage_org` permission).
  - SQLite dev: Copies `trustchain.db` into `backend/backups/<backup_id>_<timestamp>.db` and computes SHA-256 digest.
  - Non-SQLite: Writes a checksummed logical JSON snapshot of organization audit/investigation references.
- **Verify Restore Integrity**: `POST /api/ops/backup/verify` with `{ backup_filename, expected_sha256 }`.
  - Verifies SHA-256 digest match, copies `.db` to an isolated probe file, runs `PRAGMA integrity_check`, counts tables, removes probe file, and records `rel_backup` status in `LaunchReadinessItem`.

## 2. Production PostgreSQL Backup & Restore
```bash
# Backup
pg_dump -U trustchain -h $PGHOST -F c -f trustchain_backup_$(date +%F_%H%M).dump trustchain
sha256sum trustchain_backup_*.dump > trustchain_backup.sha256

# Restore into clean database
pg_restore -U trustchain -h $PGHOST -d trustchain --clean --if-exists trustchain_backup.dump
```

## 3. Incident Response Procedure
1. **Detection**: Monitor `/metrics` (`error_rate_pct`, `llm_failures`, `worker.failed`) and `X-Request-ID` JSON logs.
2. **Containment**: Revoke compromised sessions (`refresh_tokens.revoked=true`), rotate `JWT_SECRET_KEY`, or disable affected connectors (`/api/connectors/{id}/disconnect`).
3. **Recovery**: Recover interrupted investigations via `POST /api/orchestrator/{investigation_id}/recover` (preserves completed tasks, clears expired worker leases) or restore database from verified backup.
4. **Verification**: Run `POST /api/integrity/verify` on affected audits/investigations and `POST /api/security/validate`.
