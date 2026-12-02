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

    checkpoint_cols = {
        "scope_type": "VARCHAR(32) DEFAULT 'audit' NOT NULL",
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

        if inspector.has_table("investigations") and not inspector.has_table("investigation_events"):
            from app.models.investigation import InvestigationEvent

            InvestigationEvent.__table__.create(bind=conn, checkfirst=True)

        if inspector.has_table("organizations") and not inspector.has_table("organization_events"):
            from app.models.security import OrganizationEvent

            OrganizationEvent.__table__.create(bind=conn, checkfirst=True)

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
