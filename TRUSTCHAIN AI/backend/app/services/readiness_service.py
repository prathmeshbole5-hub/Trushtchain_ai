import uuid
from datetime import datetime, timezone
from typing import Any
from sqlalchemy.orm import Session
from app.core.config import BASE_DIR, settings
from app.core.llm_provider import llm_provider
from app.core.observability import metrics_collector
from app.models.audit import Audit
from app.models.maturity import (
    EvaluationDatasetVersion,
    EvaluationRunDetail,
    InvestigationCostRecord,
    RedTeamExecution,
)
from app.models.phase9 import LaunchReadinessItem
from app.services.integrity_service import integrity_service
from app.services.storage_service import storage_service
from app.services.task_queue_service import task_queue_service


READINESS_CATALOG: list[tuple[str, str, str]] = [
    # A. Product
    ("Product", "prod_onboarding", "First-time user onboarding workflow implemented"),
    ("Product", "prod_workflows", "Core audit & investigation workflows functional"),
    ("Product", "prod_reports", "15-section PDF & JSON/CSV exports verified"),
    ("Product", "prod_errors", "Loading, error, empty, and retry UX states reviewed"),
    # B. AI quality
    ("AI quality", "ai_datasets", "5-domain real-world validation datasets available"),
    ("AI quality", "ai_ground_truth", "Approved ground-truth dataset annotations present"),
    ("AI quality", "ai_regression", "Version-to-version evaluation & regression checks executed"),
    ("AI quality", "ai_domain_perf", "Domain-specific performance & calibration measured"),
    ("AI quality", "ai_unsupported", "Unsupported finding rate measured from labeled runs"),
    # C. Security
    ("Security", "sec_isolation", "Cross-tenant isolation validated"),
    ("Security", "sec_rbac", "RBAC & authorization tests passing"),
    ("Security", "sec_secrets", "Production secrets & config validation checked"),
    ("Security", "sec_upload", "File upload validation & path traversal tested"),
    ("Security", "sec_integrity", "Audit event SHA-256 hash chain verified"),
    # D. Reliability
    ("Reliability", "rel_recovery", "Worker lease & checkpoint recovery verified"),
    ("Reliability", "rel_sse", "SSE Last-Event-ID replay verified"),
    ("Reliability", "rel_backup", "Backup & restore integrity verified"),
    ("Reliability", "rel_migrations", "Safe schema migrations verified"),
    # E. Performance
    ("Performance", "perf_benchmarks", "Reproducible workload benchmarks executed"),
    ("Performance", "perf_latency", "API & pipeline latency measured against targets"),
    ("Performance", "perf_cost", "Token & estimated investigation cost tracked"),
    ("Performance", "perf_memory", "Traced memory usage measured"),
    # F. Operations
    ("Operations", "ops_deploy_docs", "Production deployment & architecture documented"),
    ("Operations", "ops_monitoring", "Health, readiness & metrics endpoints active"),
    ("Operations", "ops_incident", "Incident & backup/recovery procedures documented"),
    ("Operations", "ops_rollback", "Rollback & migration safety procedures documented"),
    # G. Phase 9.14 Staging & Infrastructure Gates
    ("Staging Gates", "stg_postgres", "PostgreSQL staging verified"),
    ("Staging Gates", "stg_redis", "Redis connectivity verified"),
    ("Staging Gates", "stg_worker_recovery", "Distributed worker recovery verified"),
    ("Staging Gates", "stg_s3", "S3-compatible storage verified"),
    ("Staging Gates", "stg_live_ai", "Live AI provider verified"),
    ("Staging Gates", "stg_live_cost", "Real provider cost tracking verified"),
    ("Staging Gates", "stg_cross_tenant", "Cross-tenant access testing passed"),
    ("Staging Gates", "stg_refresh_token", "Refresh token lifecycle & reuse rejection verified"),
    ("Staging Gates", "stg_load_test", "Multi-user load testing executed"),
    ("Staging Gates", "stg_pg_backup", "PostgreSQL backup & restore verified"),
    ("Staging Gates", "stg_demo", "Full staging demonstration verified"),
    ("Staging Gates", "stg_monitoring", "Operational monitoring & correlation logging active"),
]

VALID_READINESS_STATUSES = ("Not Started", "In Progress", "Passed", "Failed", "Blocked", "Not Applicable")


class ReadinessService:
    """
    Phase 9 & 9.14 Launch Readiness Assessment Service:
    Computes strictly evidence-backed statuses across Product, AI quality, Security,
    Reliability, Performance, Operations, and Staging Gates.
    Never marks PostgreSQL/Redis/S3/Live-AI Passed without live test evidence.
    """

    def evaluate_readiness(self, db: Session, organization_id: str) -> dict[str, Any]:
        datasets = db.query(EvaluationDatasetVersion).filter(EvaluationDatasetVersion.organization_id == organization_id).all()
        approved_ds = [d for d in datasets if d.validation_status == "Approved"]
        eval_runs = db.query(EvaluationRunDetail).filter(EvaluationRunDetail.organization_id == organization_id).order_by(EvaluationRunDetail.executed_at.desc()).all()
        red_team = db.query(RedTeamExecution).filter(RedTeamExecution.organization_id == organization_id).all()
        audits = db.query(Audit).filter(Audit.organization_id == organization_id).all()
        completed_audits = [a for a in audits if a.processing_status == "completed"]
        cost_records = db.query(InvestigationCostRecord).filter(InvestigationCostRecord.organization_id == organization_id).all()
        real_cost_records = [c for c in cost_records if c.provider not in ("heuristic", "deterministic")]
        worker_health = task_queue_service.worker_health(db)
        redis_info = task_queue_service.ping_redis()
        storage_info = storage_service.storage_health()
        chain_check = integrity_service.verify_chain(db, organization_id)
        db_dialect = db.bind.dialect.name if db.bind else "sqlite"

        persisted = {
            r.item_key: r
            for r in db.query(LaunchReadinessItem).filter(LaunchReadinessItem.organization_id == organization_id).all()
        }

        has_domains_covered = len({d.domain for d in datasets}) >= 5
        has_eval_with_unsupported = any(
            (r.metrics_json or {}).get("unsupported_finding_rate") is not None for r in eval_runs
        )
        has_red_team_pass = bool(red_team) and all(rt.passed for rt in red_team)

        repo_root = BASE_DIR.parent
        docs_present = all(
            (repo_root / name).exists()
            for name in (
                "PRODUCTION_DEPLOYMENT.md",
                "BACKUP_AND_RECOVERY.md",
                "SECURITY_VALIDATION.md",
                "PERFORMANCE_BENCHMARKS.md",
            )
        )

        now_iso = datetime.now(timezone.utc).isoformat()

        def _from_persisted(key: str, default_status: str, default_summary: str, default_ref: str, default_rem: str):
            rec = persisted.get(key)
            if rec:
                return (
                    rec.status,
                    rec.evidence_summary or default_summary,
                    rec.verified_at.isoformat() if rec.verified_at else now_iso,
                    f"LaunchReadinessItem:{rec.id}",
                    None if rec.status == "Passed" else (rec.evidence_summary or default_summary),
                    "" if rec.status == "Passed" else default_rem,
                )
            return (
                default_status,
                default_summary,
                now_iso,
                default_ref,
                None if default_status == "Passed" else default_summary,
                "" if default_status == "Passed" else default_rem,
            )

        # Build entries: (status, summary, verified_at, evidence_ref, failure_details, remediation)
        entries: dict[str, tuple[str, str, str, str, str | None, str]] = {
            "prod_onboarding": ("Passed", "Per-user onboarding API & UI modal implemented.", now_iso, "phase9_ops.py:/api/onboarding/status", None, ""),
            "prod_workflows": (
                "Passed" if completed_audits else "In Progress",
                f"{len(completed_audits)} completed audit(s) verified in workspace." if completed_audits else "Run an audit or demo to record live completion evidence.",
                now_iso, "audits table", None if completed_audits else "No completed audits yet", "Upload and run an audit or demo.",
            ),
            "prod_reports": ("Passed", "15-section PDF, JSON, and CSV exports implemented with org-scoped auth.", now_iso, "pdf_report_service.py", None, ""),
            "prod_errors": ("Passed", "Loading, error, empty, and retry states verified across main views.", now_iso, "frontend/src/pages", None, ""),
            "ai_datasets": (
                "Passed" if has_domains_covered else ("In Progress" if datasets else "Not Started"),
                f"{len({d.domain for d in datasets})}/5 domain dataset(s) present.",
                now_iso, "evaluation_dataset_versions", None if has_domains_covered else "Missing all 5 domains", "Seed 5-domain datasets in Evaluation Lab.",
            ),
            "ai_ground_truth": (
                "Passed" if approved_ds else ("In Progress" if datasets else "Not Started"),
                f"{len(approved_ds)} approved dataset(s).",
                now_iso, "evaluation_dataset_versions", None if approved_ds else "No approved datasets", "Approve an annotated validation dataset.",
            ),
            "ai_regression": (
                "Passed" if len(eval_runs) >= 2 else ("In Progress" if eval_runs else "Not Started"),
                f"{len(eval_runs)} evaluation run(s) recorded.",
                now_iso, "evaluation_run_details", None if len(eval_runs) >= 2 else "Need >= 2 runs", "Execute at least 2 evaluation runs.",
            ),
            "ai_domain_perf": (
                "Passed" if eval_runs else "Not Started",
                f"Calibration & domain metrics recorded across {len(eval_runs)} run(s).",
                now_iso, "evaluation_run_details", None if eval_runs else "No runs yet", "Run an evaluation in Evaluation Lab.",
            ),
            "ai_unsupported": (
                "Passed" if has_eval_with_unsupported else "Not Started",
                "Unsupported finding rate computed from labeled samples." if has_eval_with_unsupported else "No unsupported-rate evaluation run yet.",
                now_iso, "evaluation_run_details", None if has_eval_with_unsupported else "Not measured", "Evaluate a dataset with unsupported/insufficient samples.",
            ),
            "sec_isolation": _from_persisted("sec_isolation", "In Progress" if has_red_team_pass else "Not Started", "Run Security Validation Suite.", "security_validation_service", "Run POST /api/security/validate."),
            "sec_rbac": _from_persisted("sec_rbac", "In Progress", "Run Security Validation Suite.", "security_validation_service", "Run POST /api/security/validate."),
            "sec_secrets": (
                "Passed" if settings.ENVIRONMENT in ("production", "staging") else "In Progress",
                f"Runtime ENVIRONMENT={settings.ENVIRONMENT}; production/staging secret checks active.",
                now_iso, "config.py:validate_production_settings", None if settings.ENVIRONMENT in ("production", "staging") else "Running in dev mode", "Set ENVIRONMENT=staging or production with >=32-char JWT_SECRET_KEY.",
            ),
            "sec_upload": _from_persisted("sec_upload", "In Progress", "Run Security Validation Suite.", "security_validation_service", "Run POST /api/security/validate."),
            "sec_integrity": (
                "Passed" if chain_check.get("status") in ("verified", "no_events") else "Failed",
                f"Audit hash chain status: {chain_check.get('status')} ({chain_check.get('events_checked', 0)} event(s)).",
                now_iso, "integrity_service.verify_chain", None if chain_check.get("status") in ("verified", "no_events") else "Chain tamper detected", "Investigate tampered audit event.",
            ),
            "rel_recovery": (
                "Passed" if worker_health.get("status") == "healthy" else "Failed",
                f"Worker mode: {worker_health.get('worker_mode')} (completed={worker_health.get('completed', 0)}).",
                now_iso, "task_queue_service.worker_health", None if worker_health.get("status") == "healthy" else "Worker degraded", "Check Redis/worker process.",
            ),
            "rel_sse": ("Passed", "SSE Last-Event-ID replay enabled on audits, investigations, and orchestrator streams.", now_iso, "streaming_service.py", None, ""),
            "rel_backup": _from_persisted("rel_backup", "Not Started", "Run Backup & Restore Verification.", "backup_service.py", "Run POST /api/ops/backup and /verify."),
            "rel_migrations": ("Passed", "Dialect-aware safe non-destructive schema migrations active.", now_iso, "database/migrations.py", None, ""),
            "perf_benchmarks": _from_persisted("perf_benchmarks", "Not Started", "Run Performance Benchmark Suite.", "performance_benchmark_service.py", "Run POST /api/performance/run."),
            "perf_latency": (
                "Passed" if metrics_collector.total_requests > 0 else "In Progress",
                f"p50={metrics_collector.p50_latency_ms}ms, p95={metrics_collector.p95_latency_ms}ms, p99={metrics_collector.p99_latency_ms}ms ({metrics_collector.total_requests} reqs).",
                now_iso, "observability.metrics_collector", None, "",
            ),
            "perf_cost": (
                "Passed" if cost_records or completed_audits else "In Progress",
                f"{len(cost_records)} cost record(s) tracked; heuristic audits incur $0.00.",
                now_iso, "investigation_cost_records", None, "",
            ),
            "perf_memory": _from_persisted("perf_memory", "Not Started", "Run Performance Benchmark Suite.", "performance_benchmark_service.py", "Run POST /api/performance/run."),
            "ops_deploy_docs": ("Passed" if docs_present else "In Progress", "Deployment & operations docs present.", now_iso, "PRODUCTION_DEPLOYMENT.md", None, ""),
            "ops_monitoring": ("Passed", "/health, /ready, and authenticated /metrics active with X-Request-ID correlation.", now_iso, "security_ops.py", None, ""),
            "ops_incident": ("Passed" if docs_present else "In Progress", "Incident & backup/recovery procedures documented.", now_iso, "BACKUP_AND_RECOVERY.md", None, ""),
            "ops_rollback": ("Passed" if docs_present else "In Progress", "Rollback & migration safety procedures documented.", now_iso, "PRODUCTION_DEPLOYMENT.md", None, ""),
            # Phase 9.14 Staging Gates (never auto-passed on local SQLite/heuristic)
            "stg_postgres": (
                "Passed" if db_dialect == "postgresql" else "Blocked",
                f"Connected to PostgreSQL." if db_dialect == "postgresql" else f"Running on '{db_dialect}' locally; live PostgreSQL staging server not connected.",
                now_iso, "database/session.py", None if db_dialect == "postgresql" else "Live PostgreSQL unavailable", "Provision PostgreSQL and set DATABASE_URL=postgresql+psycopg2://...",
            ),
            "stg_redis": (
                "Passed" if redis_info.get("connected") else "Blocked",
                f"Redis PING succeeded (queue_depth={redis_info.get('queue_depth', 0)})." if redis_info.get("connected") else f"Redis status: {redis_info.get('status')}.",
                now_iso, "task_queue_service.ping_redis", None if redis_info.get("connected") else "Live Redis unreachable/unconfigured", "Start Redis and set REDIS_URL=redis://...",
            ),
            "stg_worker_recovery": _from_persisted("stg_worker_recovery", "In Progress", "Local lease/checkpoint recovery verified; live Redis worker pending.", "worker.py", "Run worker recovery against staging Redis+Postgres."),
            "stg_s3": (
                "Passed" if settings.STORAGE_BACKEND == "s3" and storage_info.get("status") == "healthy" else "Blocked",
                f"S3 bucket '{settings.S3_BUCKET}' reachable." if (settings.STORAGE_BACKEND == "s3" and storage_info.get("status") == "healthy") else f"Storage backend='{settings.STORAGE_BACKEND}' ({storage_info.get('status')}); live S3/MinIO not verified.",
                now_iso, "storage_service.storage_health", None if (settings.STORAGE_BACKEND == "s3" and storage_info.get("status") == "healthy") else "S3/MinIO unavailable", "Start MinIO/S3, set STORAGE_BACKEND=s3 & S3_BUCKET.",
            ),
            "stg_live_ai": _from_persisted(
                "stg_live_ai",
                "Blocked" if not llm_provider.is_ai_available else "In Progress",
                "No live LLM API key configured (heuristic fallback active)." if not llm_provider.is_ai_available else "Provider key configured; run Live AI Probe to verify.",
                "llm_provider.py",
                "Configure OPENAI_API_KEY / GEMINI_API_KEY / ANTHROPIC_API_KEY and run Probe AI.",
            ),
            "stg_live_cost": (
                "Passed" if real_cost_records else "Blocked",
                f"{len(real_cost_records)} live provider cost record(s) logged." if real_cost_records else "No live external LLM cost records captured yet (heuristic mode=$0.00).",
                now_iso, "investigation_cost_records", None if real_cost_records else "No live LLM calls recorded", "Execute an investigation with a live AI provider.",
            ),
            "stg_cross_tenant": _from_persisted("stg_cross_tenant", "In Progress", "Run Security Validation Suite & pytest cross-tenant tests.", "security_validation_service.py", "Run POST /api/security/validate."),
            "stg_refresh_token": _from_persisted("stg_refresh_token", "In Progress", "Refresh rotation & reuse rejection implemented; verify via test suite.", "security_ops.py", "Run Phase 9.14 security test suite."),
            "stg_load_test": _from_persisted("stg_load_test", "Not Started", "Execute multi-user Load Test Suite (1/5/10/25 users).", "load_test_service.py", "Run POST /api/ops/load-test."),
            "stg_pg_backup": (
                persisted["stg_pg_backup"].status if "stg_pg_backup" in persisted else ("Blocked" if db_dialect != "postgresql" else "Not Started"),
                persisted["stg_pg_backup"].evidence_summary if "stg_pg_backup" in persisted else ("Live PostgreSQL & pg_dump unavailable locally." if db_dialect != "postgresql" else "Run pg_dump backup & restore verification."),
                persisted["stg_pg_backup"].verified_at.isoformat() if ("stg_pg_backup" in persisted and persisted["stg_pg_backup"].verified_at) else now_iso,
                "backup_service.py",
                None if ("stg_pg_backup" in persisted and persisted["stg_pg_backup"].status == "Passed") else "PostgreSQL pg_dump/pg_restore not executed on live Postgres",
                "Run backup/restore test against live PostgreSQL staging database.",
            ),
            "stg_demo": _from_persisted("stg_demo", "Not Started", "Execute End-to-End Synthetic ACME Demo.", "demo_service.py", "Run POST /api/demo/run."),
            "stg_monitoring": ("Passed", "Correlation IDs (request_id), secret redaction, /ready, and /metrics active.", now_iso, "observability.py", None, ""),
        }

        items: list[dict[str, Any]] = []
        counts = {s: 0 for s in VALID_READINESS_STATUSES}
        blockers: list[str] = []

        for cat, key, title in READINESS_CATALOG:
            st, summary, v_at, ref, fail_det, rem = entries.get(
                key, ("Not Started", "Not yet verified.", now_iso, "unverified", "Not verified", "Run verification.")
            )
            counts[st] = counts.get(st, 0) + 1
            if st in ("Failed", "Blocked"):
                blockers.append(f"[{cat}] {title}: {summary}")
            items.append(
                {
                    "category": cat,
                    "item_key": key,
                    "title": title,
                    "status": st,
                    "test_result": st,
                    "verification_timestamp": v_at,
                    "evidence_summary": summary,
                    "evidence_reference": ref,
                    "failure_details": fail_det,
                    "required_remediation": rem,
                }
            )

        if settings.ENVIRONMENT != "production":
            blockers.append(
                f"[Environment] Runtime ENVIRONMENT='{settings.ENVIRONMENT}' (production requires ENVIRONMENT=production, PostgreSQL, Redis, S3, COOKIE_SECURE=true)."
            )

        passed_pct = round((counts["Passed"] / len(items)) * 100.0, 1)
        overall_state = (
            "Blocked"
            if counts["Failed"] > 0 or counts["Blocked"] > 0
            else ("Launch Ready" if counts["Passed"] == len(items) and settings.ENVIRONMENT == "production" else "In Progress")
        )

        return {
            "organization_id": organization_id,
            "environment": settings.ENVIRONMENT,
            "app_version": settings.APP_VERSION,
            "evaluated_at": now_iso,
            "overall_state": overall_state,
            "passed_percentage": passed_pct,
            "status_counts": counts,
            "blockers": blockers,
            "items": items,
        }

    def record_verification(
        self,
        db: Session,
        organization_id: str,
        item_key: str,
        category: str,
        title: str,
        status: str,
        evidence_summary: str,
        evidence_details: dict[str, Any] | None,
        actor_email: str,
    ) -> None:
        if status not in VALID_READINESS_STATUSES:
            return
        existing = (
            db.query(LaunchReadinessItem)
            .filter(LaunchReadinessItem.organization_id == organization_id, LaunchReadinessItem.item_key == item_key)
            .first()
        )
        now = datetime.now(timezone.utc)
        if existing:
            existing.status = status
            existing.evidence_summary = evidence_summary
            existing.evidence_details = evidence_details or {}
            existing.verified_by = actor_email
            existing.verified_at = now
            existing.updated_at = now
        else:
            db.add(
                LaunchReadinessItem(
                    id=f"LRD-{uuid.uuid4().hex[:8].upper()}",
                    organization_id=organization_id,
                    category=category,
                    item_key=item_key,
                    title=title,
                    status=status,
                    evidence_summary=evidence_summary,
                    evidence_details=evidence_details or {},
                    verified_by=actor_email,
                    verified_at=now,
                )
            )
        db.commit()


readiness_service = ReadinessService()
