"""Explicit database schema initialization and safe migration CLI."""
import logging
from app.database.migrations import run_safe_migrations
from app.database.session import Base, engine
import app.models.audit  # noqa: F401
import app.models.domain  # noqa: F401
import app.models.investigation  # noqa: F401
import app.models.maturity  # noqa: F401
import app.models.orchestrator  # noqa: F401
import app.models.phase9  # noqa: F401
import app.models.security  # noqa: F401

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("trustchain.migrate")


def apply_migrations() -> None:
    logger.info("Applying schema creation and safe migrations for dialect=%s", engine.dialect.name)
    Base.metadata.create_all(bind=engine)
    run_safe_migrations(engine)
    logger.info("Database migrations completed safely.")


if __name__ == "__main__":
    apply_migrations()
