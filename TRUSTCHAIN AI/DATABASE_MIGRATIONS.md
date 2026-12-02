# Database Migrations & Backup / Restore

## Schema Management
- On startup, `Base.metadata.create_all(bind=engine)` creates any new tables, and `run_safe_migrations(engine)` safely adds new columns to existing SQLite tables without deleting historical records.
- Legacy Phase 1–4 audits and investigations are automatically assigned to `ORG-DEFAULT` (`Default Workspace Organization`).

## Backup & Restore (PostgreSQL)
- **Backup**:
  ```bash
  pg_dump -U trustchain -h localhost -F c -f trustchain_backup_$(date +%F).dump trustchain
  ```
- **Restore**:
  ```bash
  pg_restore -U trustchain -h localhost -d trustchain --clean --if-exists trustchain_backup.dump
  ```
- For SQLite development databases, copy `backend/trustchain.db` while the backend process is stopped.
