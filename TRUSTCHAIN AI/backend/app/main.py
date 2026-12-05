from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from app.api.audits import router as audits_router
from app.api.domain_intel import router as domain_intel_router
from app.api.investigations import router as investigations_router
from app.api.orchestrator import router as orchestrator_router
from app.api.phase8_ops import router as phase8_ops_router
from app.api.phase9_ops import router as phase9_ops_router
from app.api.report_versions import router as report_versions_router
from app.api.security_ops import router as security_ops_router
from app.core.config import settings
from app.core.observability import request_observability_middleware
from app.database.migrations import run_safe_migrations
from app.database.session import Base, engine
import app.models.audit  # noqa: F401
import app.models.domain  # noqa: F401
import app.models.investigation  # noqa: F401
import app.models.maturity  # noqa: F401
import app.models.orchestrator  # noqa: F401
import app.models.phase9  # noqa: F401
import app.models.security  # noqa: F401


@asynccontextmanager
async def lifespan(app: FastAPI):
    from app.services.task_queue_service import task_queue_service

    task_queue_service.startup()
    settings.validate_production_settings()
    if settings.ENVIRONMENT.lower() != "production" and settings.AUTO_MIGRATE:
        Base.metadata.create_all(bind=engine)
        run_safe_migrations(engine)
    yield
    await task_queue_service.shutdown()


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="TrustChain AI — Phase 1 Report Auditing & Evidence Intelligence API",
    docs_url="/docs" if settings.docs_enabled else None,
    redoc_url="/redoc" if settings.docs_enabled else None,
    openapi_url="/openapi.json" if settings.docs_enabled else None,
    lifespan=lifespan,
)


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request: Request, exc: Exception):
    return JSONResponse(status_code=500, content={"detail": "Internal server error."})


app.middleware("http")(request_observability_middleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_origin_regex=settings.CORS_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID", "Content-Disposition"],
)


@app.get("/health")
def health_check():
    return {"status": "ok", "app": settings.APP_NAME, "version": settings.APP_VERSION}


app.include_router(security_ops_router, tags=["security-and-ops"])
app.include_router(domain_intel_router, tags=["domain-intelligence"])
app.include_router(orchestrator_router, tags=["orchestrator"])
app.include_router(phase8_ops_router, tags=["phase8-maturity"])
app.include_router(phase9_ops_router, tags=["phase9-productization"])
app.include_router(audits_router, prefix=settings.API_PREFIX, tags=["audits"])
app.include_router(investigations_router, prefix=settings.API_PREFIX, tags=["investigations"])
app.include_router(report_versions_router, prefix=settings.API_PREFIX, tags=["report-versions"])
