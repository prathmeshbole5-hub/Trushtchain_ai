from pathlib import Path
from typing import Optional
from pydantic_settings import BaseSettings


BASE_DIR = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    APP_NAME: str = "TrustChain AI"
    APP_VERSION: str = "0.9.0-phase9"
    API_PREFIX: str = "/api"

    DATABASE_URL: str = f"sqlite:///{(BASE_DIR / 'trustchain.db').as_posix()}"
    DB_POOL_SIZE: int = 20
    DB_MAX_OVERFLOW: int = 30
    UPLOAD_DIR: Path = BASE_DIR / "uploads"
    BACKUP_DIR: Path = BASE_DIR / "backups"
    MAX_FILE_SIZE_MB: int = 25

    # LLM Provider configuration (openai | gemini | anthropic | heuristic)
    LLM_PROVIDER: str = "auto"
    OPENAI_API_KEY: Optional[str] = None
    OPENAI_MODEL: str = "gpt-4o-mini"
    GEMINI_API_KEY: Optional[str] = None
    GEMINI_MODEL: str = "gemini-2.0-flash"
    ANTHROPIC_API_KEY: Optional[str] = None
    ANTHROPIC_MODEL: str = "claude-3-5-sonnet-latest"
    LLM_TIMEOUT_SECONDS: float = 45.0
    LLM_MAX_RETRIES: int = 2

    # Phase 3: Semantic Retrieval, NLI, OCR & External Verification
    EMBEDDING_MODEL: str = "all-MiniLM-L6-v2"
    NLI_MODEL: str = "cross-encoder/nli-deberta-v3-small"
    RETRIEVAL_TOP_K: int = 3
    TFIDF_WEIGHT: float = 0.4
    SEMANTIC_WEIGHT: float = 0.6
    OCR_ENABLED: bool = True
    OCR_MIN_TEXT_CHARS: int = 40
    EXTERNAL_VERIFICATION_TIMEOUT: float = 8.0
    MODEL_VERSION: str = "3.0"
    PROMPT_VERSION: str = "v3.0-phase3"

    # Phase 5 & 9: Security, Auth, Multi-Tenancy, Storage & Worker Config
    ENVIRONMENT: str = "development"  # development | testing | staging | production
    AUTO_MIGRATE: bool = True
    JWT_SECRET_KEY: str = "dev-insecure-change-me-in-production-trustchain-2026"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    COOKIE_SECURE: bool = False
    COOKIE_SAMESITE: str = "lax"
    CSRF_ENABLED: bool = True
    RATE_LIMIT_LOGIN_PER_MIN: int = 10

    STORAGE_BACKEND: str = "local"  # local | s3
    S3_BUCKET: Optional[str] = None
    S3_ENDPOINT_URL: Optional[str] = None
    S3_REGION: str = "us-east-1"
    S3_ACCESS_KEY: Optional[str] = None
    S3_SECRET_KEY: Optional[str] = None
    S3_PRESIGN_EXPIRY_SECONDS: int = 300
    MALWARE_SCAN_ENABLED: bool = False
    DEFAULT_RETENTION_DAYS: int = 365

    REDIS_URL: Optional[str] = None
    TASK_MAX_RETRIES: int = 2
    TASK_TIMEOUT_SECONDS: int = 300
    WORKER_POLL_INTERVAL_SECONDS: float = 2.0
    WORKER_CONCURRENCY: int = 4

    # Phase 9: Optional OAuth connector client credentials (never hardcoded)
    GOOGLE_DRIVE_CLIENT_ID: Optional[str] = None
    ONEDRIVE_CLIENT_ID: Optional[str] = None
    SHAREPOINT_CLIENT_ID: Optional[str] = None
    DROPBOX_CLIENT_ID: Optional[str] = None

    def validate_production_settings(self) -> None:
        env = self.ENVIRONMENT.lower()
        if env not in ("development", "testing", "staging", "production"):
            raise ValueError(f"Unsupported ENVIRONMENT '{self.ENVIRONMENT}'. Expected development, testing, staging, or production.")
        if env in ("production", "staging"):
            if "dev-insecure" in self.JWT_SECRET_KEY or len(self.JWT_SECRET_KEY) < 32:
                raise ValueError(
                    f"{env.capitalize()} startup blocked: JWT_SECRET_KEY must be set to a strong >=32-char secret."
                )
            if env == "production" and self.DATABASE_URL.startswith("sqlite"):
                raise ValueError(
                    "Production startup warning/block: Configure PostgreSQL DATABASE_URL for production."
                )
            if env == "production" and not self.COOKIE_SECURE:
                raise ValueError(
                    "Production startup blocked: COOKIE_SECURE must be true in production."
                )

    CORS_ORIGINS: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
    ]

    model_config = {
        "env_file": str(BASE_DIR / ".env"),
        "env_file_encoding": "utf-8",
        "extra": "ignore",
    }


settings = Settings()
settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
