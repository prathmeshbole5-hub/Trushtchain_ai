from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine


def _add_missing_columns(conn, inspector, table_name: str, new_cols: dict[str, str], is_postgres: bool) -> None:
    if not inspector.has_table(table_name):
        return
    existing_cols = {col["name"] for col in inspector.get_columns(table_name)}
    for col_name, col_def in new_cols.items():
        if col_name not in existing_cols:
            mapped_def = col_def
            if is_postgres:
                mapped_def = (
                    mapped_def.replace("JSON", "JSONB")
                    .replace("FLOAT", "DOUBLE PRECISION")
                )
            conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {mapped_def}"))


def _ensure_unique_pair_index(
    conn,
    inspector,
    table_name: str,
    index_name: str,
    cols: tuple[str, str],
) -> None:
    if not inspector.has_table(table_name):
        return
    existing_uqs = [uq.get("column_names", []) for uq in inspector.get_unique_constraints(table_name)]
    existing_idxs = {
        idx.get("name"): idx.get("column_names", [])
        for idx in inspector.get_indexes(table_name)
    }
    if list(cols) in existing_uqs or list(cols) in existing_idxs.values() or index_name in existing_idxs:
        return
    conn.execute(
        text(f"CREATE UNIQUE INDEX IF NOT EXISTS {index_name} ON {table_name} ({cols[0]}, {cols[1]})")
    )


def run_safe_migrations(engine: Engine) -> None:
    """
    Safely adds Phase 2, 3, 5, 8, and 9 columns to existing SQLite or PostgreSQL
    tables without deleting or overwriting existing records, and ensures ORG-DEFAULT exists.
    """
    dialect_name = engine.dialect.name
    is_postgres = dialect_name == "postgresql"
    if dialect_name not in ("sqlite", "postgresql"):
        return

    inspector = inspect(engine)

    audit_cols = {
        "organization_id": "VARCHAR(36) DEFAULT 'ORG-DEFAULT' NOT NULL",
        "document_hash": "VARCHAR(64)",
        "model_provider": "VARCHAR(64)",
        "model_name": "VARCHAR(128)",
        "model_version": "VARCHAR(64) DEFAULT '3.0' NOT NULL",
        "prompt_version": "VARCHAR(64) DEFAULT 'v3.0-phase3' NOT NULL",
        "embedding_model": "VARCHAR(128)",
        "nli_model": "VARCHAR(128)",
        "retrieval_config": "JSON",
        "extraction_quality": "JSON",
    }

    evidence_cols = {
        "tfidf_score": "FLOAT",
        "semantic_score": "FLOAT",
        "hybrid_score": "FLOAT",
        "retrieval_method": "VARCHAR(64)",
        "nli_label": "VARCHAR(32)",
        "nli_entailment_score": "FLOAT",
        "nli_contradiction_score": "FLOAT",
        "nli_neutral_score": "FLOAT",
        "nli_model_name": "VARCHAR(128)",
    }

    eval_cols = {
        "model_provider": "VARCHAR(64)",
        "embedding_model": "VARCHAR(128)",
        "nli_model": "VARCHAR(128)",
        "retrieval_config": "JSON",
        "brier_score": "FLOAT",
        "expected_calibration_error": "FLOAT",
    }

    event_cols = {
        "sequence_number": "INTEGER",
        "payload_hash": "VARCHAR(64)",
        "previous_hash": "VARCHAR(64)",
        "current_hash": "VARCHAR(64)",
    }

    inv_cols = {
        "organization_id": "VARCHAR(36) DEFAULT 'ORG-DEFAULT' NOT NULL",
    }

    user_cols = {
        "onboarding_completed": "BOOLEAN DEFAULT FALSE NOT NULL",
        "onboarding_skipped": "BOOLEAN DEFAULT FALSE NOT NULL",
        "onboarding_step": "INTEGER DEFAULT 0 NOT NULL",
        "onboarding_completed_at": "TIMESTAMP",
    }

    ds_cols = {
        "description": "TEXT",
        "document_references": "JSON",
        "document_hashes": "JSON",
        "source_licensing": "VARCHAR(256)",
        "annotation_status": "VARCHAR(32) DEFAULT 'Pending' NOT NULL",
        "reviewer_identity": "VARCHAR(256)",
        "split": "VARCHAR(32) DEFAULT 'validation' NOT NULL",
        "changelog": "JSON",
    }

    sample_cols = {
        "domain": "VARCHAR(64) DEFAULT 'general' NOT NULL",
        "source_document": "VARCHAR(512)",
        "page_number": "INTEGER",
        "evidence_passage": "TEXT",
        "severity": "VARCHAR(32) DEFAULT 'Medium' NOT NULL",
        "citation_expected": "VARCHAR(512)",
    }

    annotation_cols = {
        "status": "VARCHAR(32) DEFAULT 'Annotated' NOT NULL",
        "claim_correct": "BOOLEAN",
        "extraction_incorrect": "BOOLEAN DEFAULT FALSE NOT NULL",
        "unsupported_claim": "BOOLEAN DEFAULT FALSE NOT NULL",
        "missing_evidence": "BOOLEAN DEFAULT FALSE NOT NULL",
        "citation_correct": "BOOLEAN",
        "severity": "VARCHAR(32) DEFAULT 'Medium' NOT NULL",
        "reviewer_notes": "TEXT",
        "approved_by": "VARCHAR(256)",
        "approved_at": "TIMESTAMP",
        "supersedes_annotation_id": "VARCHAR(64)",
    }

    run_detail_cols = {
        "app_version": "VARCHAR(64)",
        "model_provider": "VARCHAR(64)",
        "model_identifier": "VARCHAR(128)",
        "model_version": "VARCHAR(64)",
        "prompt_version": "VARCHAR(64)",
        "retrieval_config": "JSON",
        "dataset_version": "VARCHAR(32)",
        "domain": "VARCHAR(64)",
        "execution_config": "JSON",
    }

    ts_tz_type = "TIMESTAMPTZ" if is_postgres else "TIMESTAMP"
    checkpoint_cols = {
        "scope_type": "VARCHAR(32) DEFAULT 'audit' NOT NULL",
        "checkpoint_seq": "INTEGER",
        "prev_checkpoint_hash": "VARCHAR(64)",
        "manifest_hash": "VARCHAR(64)",
        "signing_key_id": "VARCHAR(64)",
        "anchor_provider": "VARCHAR(32) DEFAULT 'local' NOT NULL",
        "anchor_status": "VARCHAR(32) DEFAULT 'local_only' NOT NULL",
        "anchor_uri": "VARCHAR(512)",
        "anchor_proof": "JSON",
        "anchored_at": ts_tz_type,
        "claim_token": "VARCHAR(64)",
        "claim_expires_at": ts_tz_type,
        "next_retry_at": ts_tz_type,
        "attempt_count": "INTEGER DEFAULT 0 NOT NULL",
        "last_error": "TEXT",
    }

    with engine.begin() as conn:
        _add_missing_columns(conn, inspector, "audits", audit_cols, is_postgres)
        _add_missing_columns(conn, inspector, "evidence", evidence_cols, is_postgres)
        _add_missing_columns(conn, inspector, "model_evaluations", eval_cols, is_postgres)
        _add_missing_columns(conn, inspector, "audit_events", event_cols, is_postgres)
        _add_missing_columns(conn, inspector, "investigations", inv_cols, is_postgres)
        _add_missing_columns(conn, inspector, "users", user_cols, is_postgres)
        _add_missing_columns(conn, inspector, "evaluation_dataset_versions", ds_cols, is_postgres)
        _add_missing_columns(conn, inspector, "evaluation_samples", sample_cols, is_postgres)
        _add_missing_columns(conn, inspector, "evaluation_annotations", annotation_cols, is_postgres)
        _add_missing_columns(conn, inspector, "evaluation_run_details", run_detail_cols, is_postgres)
        _add_missing_columns(conn, inspector, "integrity_checkpoints", checkpoint_cols, is_postgres)

        if inspector.has_table("integrity_checkpoints"):
            conn.execute(
                text(
                    "UPDATE integrity_checkpoints "
                    "SET signing_key_id = 'legacy-jwt-hmac' "
                    "WHERE signing_key_id IS NULL AND manifest_hash IS NULL"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_integrity_checkpoints_scope_type "
                    "ON integrity_checkpoints (scope_type)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_integrity_checkpoints_scope_lookup "
                    "ON integrity_checkpoints (scope_type, scope_id)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_integrity_checkpoints_scope_seq_lookup "
                    "ON integrity_checkpoints (scope_type, scope_id, checkpoint_seq)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_integrity_checkpoints_anchor_status "
                    "ON integrity_checkpoints (anchor_status, claim_expires_at)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_integrity_checkpoints_retry_schedule "
                    "ON integrity_checkpoints (anchor_status, next_retry_at, created_at) "
                    "WHERE manifest_hash IS NOT NULL"
                )
            )
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_integrity_checkpoints_scope_seq "
                    "ON integrity_checkpoints (scope_type, scope_id, checkpoint_seq) "
                    "WHERE checkpoint_seq IS NOT NULL"
                )
            )
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_integrity_checkpoints_scope_head "
                    "ON integrity_checkpoints (scope_type, scope_id, event_count, head_hash) "
                    "WHERE manifest_hash IS NOT NULL"
                )
            )

        if inspector.has_table("investigations") and not inspector.has_table("investigation_events"):
            from app.models.investigation import InvestigationEvent

            InvestigationEvent.__table__.create(bind=conn, checkfirst=True)

        if not inspector.has_table("generated_report_versions"):
            from app.models.investigation import GeneratedReportVersion

            GeneratedReportVersion.__table__.create(bind=conn, checkfirst=True)

        if inspector.has_table("generated_report_versions"):
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_generated_report_versions_org_created "
                    "ON generated_report_versions (organization_id, created_at)"
                )
            )

        if inspector.has_table("organizations") and not inspector.has_table("organization_events"):
            from app.models.security import OrganizationEvent

            OrganizationEvent.__table__.create(bind=conn, checkfirst=True)

        if inspector.has_table("agent_worker_leases"):
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_worker_leases_active_task "
                    "ON agent_worker_leases (task_id) "
                    "WHERE status = 'active'"
                )
            )

        if inspector.has_table("audit_events"):
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_audit_events_sequence_number "
                    "ON audit_events (sequence_number)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_audit_events_timestamp "
                    "ON audit_events (timestamp)"
                )
            )

        _ensure_unique_pair_index(
            conn, inspector, "audit_events", "uq_audit_events_audit_seq", ("audit_id", "sequence_number")
        )
        _ensure_unique_pair_index(
            conn,
            inspector,
            "investigation_events",
            "uq_investigation_events_inv_seq",
            ("investigation_id", "sequence_number"),
        )
        _ensure_unique_pair_index(
            conn,
            inspector,
            "organization_events",
            "uq_org_events_org_seq",
            ("organization_id", "sequence_number"),
        )

        # Performance indexes for remote PostgreSQL filtered & grouped queries
        perf_indexes = [
            ("audits", "ix_audits_org_upload_ts", "(organization_id, upload_timestamp)"),
            ("claims", "ix_claims_audit_code", "(audit_id, claim_code)"),
            ("evidence", "ix_evidence_audit_claim", "(audit_id, claim_id)"),
            ("audit_issues", "ix_audit_issues_audit_code", "(audit_id, issue_code)"),
            ("missing_information", "ix_missing_info_audit_code", "(audit_id, gap_code)"),
            ("audit_stages", "ix_audit_stages_audit_order", "(audit_id, stage_order)"),
            ("investigation_documents", "ix_inv_docs_inv_audit", "(investigation_id, audit_id)"),
            ("organization_memberships", "ix_org_memberships_user_org", "(user_id, organization_id)"),
        ]
        for tbl, idx_name, cols_sql in perf_indexes:
            if inspector.has_table(tbl):
                conn.execute(text(f"CREATE INDEX IF NOT EXISTS {idx_name} ON {tbl} {cols_sql}"))

        if inspector.has_table("organizations"):
            org_exists = conn.execute(
                text("SELECT id FROM organizations WHERE id = 'ORG-DEFAULT'")
            ).fetchone()
            if not org_exists:
                conn.execute(
                    text(
                        "INSERT INTO organizations (id, name, slug, retention_days, settings_json, created_at) "
                        "VALUES ('ORG-DEFAULT', 'Default Workspace Organization', 'default-org', 365, '{}', CURRENT_TIMESTAMP)"
                    )
                )
