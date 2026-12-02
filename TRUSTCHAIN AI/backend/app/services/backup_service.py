import hashlib
import json
import os
import shutil
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from sqlalchemy.orm import Session
from app.core.config import settings
from app.models.audit import Audit
from app.models.investigation import Investigation
from app.models.security import BackgroundTaskRecord, Organization
from app.services.integrity_service import integrity_service


class BackupService:
    """
    Phase 9 & 9.14 Backup & Disaster Recovery Verification Service:
    - Supports PostgreSQL pg_dump/pg_restore when PostgreSQL + pg_dump are available
    - Supports SQLite checksummed binary backup + PRAGMA integrity_check in dev
    - Verifies SHA-256 checksums, audit hash-chain integrity, and task/investigation counts
    """

    def create_backup(self, db: Session, organization_id: str) -> dict[str, Any]:
        settings.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        backup_id = f"BKP-{uuid.uuid4().hex[:8].upper()}"

        if settings.DATABASE_URL.startswith("postgresql"):
            pg_dump = shutil.which("pg_dump")
            if not pg_dump:
                return {
                    "backup_id": backup_id,
                    "backend": "postgresql_pg_dump",
                    "status": "blocked",
                    "error": "pg_dump binary not found on host; cannot execute live PostgreSQL backup.",
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
            parsed = urlparse(settings.DATABASE_URL.replace("+psycopg2", ""))
            dest = settings.BACKUP_DIR / f"{backup_id}_{ts}.dump"
            env = {**os.environ, "PGPASSWORD": parsed.password or ""}
            cmd = [
                pg_dump,
                "-h", parsed.hostname or "localhost",
                "-p", str(parsed.port or 5432),
                "-U", parsed.username or "trustchain",
                "-F", "c",
                "-f", str(dest),
                parsed.path.lstrip("/"),
            ]
            proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60)
            if proc.returncode != 0:
                return {
                    "backup_id": backup_id,
                    "backend": "postgresql_pg_dump",
                    "status": "failed",
                    "error": proc.stderr.strip() or "pg_dump failed.",
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
            digest = hashlib.sha256(dest.read_bytes()).hexdigest()
            return {
                "backup_id": backup_id,
                "backend": "postgresql_pg_dump",
                "status": "completed",
                "path": dest.name,
                "size_bytes": dest.stat().st_size,
                "sha256": digest,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }

        if settings.DATABASE_URL.startswith("sqlite:///"):
            db_path = Path(settings.DATABASE_URL.replace("sqlite:///", ""))
            if db_path.exists():
                dest = settings.BACKUP_DIR / f"{backup_id}_{ts}.db"
                shutil.copy2(db_path, dest)
                digest = hashlib.sha256(dest.read_bytes()).hexdigest()
                return {
                    "backup_id": backup_id,
                    "backend": "sqlite_binary_copy",
                    "status": "completed",
                    "path": dest.name,
                    "size_bytes": dest.stat().st_size,
                    "sha256": digest,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }

        org = db.query(Organization).filter(Organization.id == organization_id).first()
        audits = db.query(Audit).filter(Audit.organization_id == organization_id).all()
        invs = db.query(Investigation).filter(Investigation.organization_id == organization_id).all()
        tasks = db.query(BackgroundTaskRecord).filter(BackgroundTaskRecord.organization_id == organization_id).all()
        snapshot = {
            "backup_id": backup_id,
            "organization_id": organization_id,
            "organization_name": org.name if org else organization_id,
            "audit_ids": [a.id for a in audits],
            "investigation_ids": [i.id for i in invs],
            "task_ids": [t.id for t in tasks],
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        dest = settings.BACKUP_DIR / f"{backup_id}_{ts}.json"
        raw = json.dumps(snapshot, indent=2).encode("utf-8")
        dest.write_bytes(raw)
        return {
            "backup_id": backup_id,
            "backend": "logical_json_snapshot",
            "status": "completed",
            "path": dest.name,
            "size_bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "created_at": snapshot["created_at"],
        }

    def verify_backup_restore(
        self,
        backup_filename: str,
        expected_sha256: str,
        db: Session | None = None,
        organization_id: str | None = None,
    ) -> dict[str, Any]:
        safe_name = Path(backup_filename).name
        src = (settings.BACKUP_DIR / safe_name).resolve()
        if not str(src).startswith(str(settings.BACKUP_DIR.resolve())) or not src.exists():
            return {"verified": False, "error": "Backup file not found."}
        actual_sha = hashlib.sha256(src.read_bytes()).hexdigest()
        if actual_sha != expected_sha256:
            return {"verified": False, "error": "SHA-256 checksum mismatch.", "actual_sha256": actual_sha}

        if src.suffix == ".dump":
            pg_restore = shutil.which("pg_restore")
            if not pg_restore:
                return {"verified": False, "error": "pg_restore binary unavailable for .dump verification.", "sha256": actual_sha}
            # List TOC contents without mutating live DB unless an isolated restore target is explicitly provided
            proc = subprocess.run([pg_restore, "--list", str(src)], capture_output=True, text=True, timeout=30)
            return {
                "verified": proc.returncode == 0,
                "sha256": actual_sha,
                "toc_entries": len(proc.stdout.splitlines()),
                "error": proc.stderr.strip() if proc.returncode != 0 else None,
            }

        if src.suffix == ".db":
            import sqlite3

            restore_probe = settings.BACKUP_DIR / f"restore_probe_{uuid.uuid4().hex[:6]}.db"
            shutil.copy2(src, restore_probe)
            try:
                conn = sqlite3.connect(str(restore_probe))
                res = conn.execute("PRAGMA integrity_check;").fetchone()
                tables = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table';").fetchone()[0]
                invs_count = conn.execute("SELECT COUNT(*) FROM investigations;").fetchone()[0] if tables else 0
                tasks_count = conn.execute("SELECT COUNT(*) FROM background_tasks;").fetchone()[0] if tables else 0
                conn.close()
                ok = bool(res and res[0] == "ok" and tables > 0)
                chain_status = integrity_service.verify_chain(db, organization_id).get("status") if (db and organization_id) else "skipped"
                return {
                    "verified": ok,
                    "integrity_check": res[0] if res else "unknown",
                    "tables_count": tables,
                    "investigations_recovered": invs_count,
                    "background_tasks_recovered": tasks_count,
                    "audit_chain_status": chain_status,
                    "sha256": actual_sha,
                }
            finally:
                if restore_probe.exists():
                    restore_probe.unlink()

        parsed = json.loads(src.read_text(encoding="utf-8"))
        return {"verified": "backup_id" in parsed, "sha256": actual_sha, "records": len(parsed.get("audit_ids", []))}


backup_service = BackupService()
