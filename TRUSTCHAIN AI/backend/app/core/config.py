from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse
from cryptography import x509
from cryptography.x509.oid import ExtensionOID
from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings


def validate_ca_bundle_pem_bytes(
    pem_bytes: bytes,
    *,
    source: str,
    require_ca: bool = True,
    require_active_validity: bool = False,
) -> list[x509.Certificate]:
    """Parses and validates a PEM X.509 CA bundle, enforcing CA constraints and optional active validity."""
    if not pem_bytes or not pem_bytes.strip():
        raise ValueError(f"{source} is empty.")
    try:
        certs = x509.load_pem_x509_certificates(pem_bytes)
    except Exception as exc:
        raise ValueError(f"{source} contains malformed X.509 certificate data.") from exc
    if not certs:
        raise ValueError(f"{source} does not contain any valid X.509 certificates.")

    now = datetime.now(timezone.utc)
    for cert in certs:
        if cert.not_valid_before_utc > cert.not_valid_after_utc:
            raise ValueError(f"{source} contains a certificate with an inverted validity window.")
        if require_ca:
            try:
                bc = cert.extensions.get_extension_for_oid(ExtensionOID.BASIC_CONSTRAINTS).value
            except x509.ExtensionNotFound as exc:
                raise ValueError(f"{source} contains a certificate missing BasicConstraints CA extension.") from exc
            if not bc.ca:
                raise ValueError(f"{source} contains a non-CA certificate (BasicConstraints ca=True required).")
            try:
                ku = cert.extensions.get_extension_for_oid(ExtensionOID.KEY_USAGE).value
                if not ku.key_cert_sign:
                    raise ValueError(f"{source} contains a CA certificate missing KeyUsage keyCertSign.")
            except x509.ExtensionNotFound:
                pass
        if require_active_validity:
            if now < cert.not_valid_before_utc or now > cert.not_valid_after_utc:
                raise ValueError(f"{source} contains an expired or not-yet-valid CA certificate.")
    return certs


def validate_ca_bundle_file(
    bundle_path: str,
    *,
    field_name: str,
    require_active_validity: bool = True,
) -> list[x509.Certificate]:
    """Loads and validates a CA bundle file as real X.509 CA certificates."""
    p = Path(bundle_path)
    try:
        if not p.is_file():
            raise ValueError(f"{field_name} '{bundle_path}' is missing or unreadable.")
        raw = p.read_bytes()
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"{field_name} '{bundle_path}' is missing or unreadable.") from exc
    if not raw or not raw.strip():
        raise ValueError(f"{field_name} '{bundle_path}' is empty.")
    return validate_ca_bundle_pem_bytes(
        raw,
        source=f"{field_name} '{bundle_path}'",
        require_ca=True,
        require_active_validity=require_active_validity,
    )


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
    EXPOSE_API_DOCS: Optional[bool] = None

    STORAGE_BACKEND: str = "local"  # local | s3 (alias: STORAGE_PROVIDER=local|s3|supabase_s3|r2)
    STORAGE_PROVIDER: Optional[str] = None
    S3_BUCKET: Optional[str] = None
    S3_BUCKET_NAME: Optional[str] = None
    S3_ENDPOINT_URL: Optional[str] = None
    S3_REGION: str = "us-east-1"
    S3_ACCESS_KEY: Optional[str] = None
    S3_ACCESS_KEY_ID: Optional[str] = None
    S3_SECRET_KEY: Optional[str] = None
    S3_SECRET_ACCESS_KEY: Optional[str] = None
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

    # Phase 10 (Checkpoint Foundation): Anchoring mode, key separation, and lease bounds
    ANCHOR_MODE: str = "disabled"  # disabled | rfc3161_only | worm_only | hybrid
    CHECKPOINT_SIGNING_KEY: Optional[str] = None
    CHECKPOINT_SIGNING_KEY_ID: str = "checkpoint-hmac-v2"
    CHECKPOINT_VERIFICATION_KEYS_JSON: Optional[str] = None
    CHECKPOINT_REQUIRE_SEPARATE_KEY: bool = False
    CHECKPOINT_CLAIM_LEASE_SECONDS: int = 60
    ANCHOR_PROOF_MAX_EVENTS: int = 2000
    ANCHOR_PROOF_MAX_BYTES: int = 5_242_880

    # Phase 2 (External Anchoring): RFC 3161 TSA, S3 Object Lock WORM, and Retry Policy
    ANCHOR_TSA_ENABLED: bool = False
    ANCHOR_TSA_URL: Optional[str] = None
    ANCHOR_TSA_CA_BUNDLE_PATH: Optional[str] = None
    ANCHOR_TSA_ARCHIVED_CA_BUNDLE_PATH: Optional[str] = None
    ANCHOR_TSA_POLICY_OID: Optional[str] = None
    ANCHOR_TSA_REVOCATION_MODE: str = "snapshot_or_crl"  # snapshot_or_crl | strict_live | trust_store_only
    ANCHOR_TSA_ALLOW_TRUST_STORE_ONLY_IN_PROD: bool = False
    ANCHOR_TSA_TIMEOUT_SECONDS: float = 8.0
    ANCHOR_TSA_MAX_CLOCK_SKEW_SECONDS: int = 300

    ANCHOR_WORM_ENABLED: bool = False
    ANCHOR_S3_PROVIDER_MODE: str = "disabled"  # disabled | minio_locked_test | aws_s3_worm
    ANCHOR_S3_BUCKET: Optional[str] = None
    ANCHOR_S3_ENDPOINT_URL: Optional[str] = None
    ANCHOR_S3_REGION: str = "us-east-1"
    ANCHOR_S3_ACCESS_KEY: Optional[str] = None
    ANCHOR_S3_SECRET_KEY: Optional[str] = None
    ANCHOR_S3_RETENTION_DAYS: int = 365
    ANCHOR_S3_CONNECT_TIMEOUT_SECONDS: float = 3.0
    ANCHOR_S3_READ_TIMEOUT_SECONDS: float = 10.0

    ANCHOR_MAX_ATTEMPTS: int = 3
    ANCHOR_RETRY_BACKOFF_SECONDS: int = 30

    def validate_production_settings(self) -> None:
        env = self.ENVIRONMENT.lower()
        if env not in ("development", "testing", "staging", "production"):
            raise ValueError(f"Unsupported ENVIRONMENT '{self.ENVIRONMENT}'. Expected development, testing, staging, or production.")
        if self.ANCHOR_MODE not in ("disabled", "rfc3161_only", "worm_only", "hybrid"):
            raise ValueError(
                f"Unsupported ANCHOR_MODE '{self.ANCHOR_MODE}'. Expected disabled, rfc3161_only, worm_only, or hybrid."
            )
        if self.ANCHOR_TSA_REVOCATION_MODE not in ("snapshot_or_crl", "strict_live", "trust_store_only"):
            raise ValueError(
                f"Unsupported ANCHOR_TSA_REVOCATION_MODE '{self.ANCHOR_TSA_REVOCATION_MODE}'."
            )
        if self.ANCHOR_S3_PROVIDER_MODE not in ("disabled", "minio_locked_test", "aws_s3_worm"):
            raise ValueError(
                f"Unsupported ANCHOR_S3_PROVIDER_MODE '{self.ANCHOR_S3_PROVIDER_MODE}'."
            )
        if self.ANCHOR_TSA_TIMEOUT_SECONDS <= 0:
            raise ValueError("ANCHOR_TSA_TIMEOUT_SECONDS must be positive.")
        if self.ANCHOR_TSA_MAX_CLOCK_SKEW_SECONDS < 0:
            raise ValueError("ANCHOR_TSA_MAX_CLOCK_SKEW_SECONDS must be >= 0.")
        if self.ANCHOR_S3_RETENTION_DAYS < 1:
            raise ValueError("ANCHOR_S3_RETENTION_DAYS must be >= 1.")
        if self.ANCHOR_S3_CONNECT_TIMEOUT_SECONDS <= 0 or self.ANCHOR_S3_READ_TIMEOUT_SECONDS <= 0:
            raise ValueError("ANCHOR_S3_CONNECT_TIMEOUT_SECONDS and ANCHOR_S3_READ_TIMEOUT_SECONDS must be positive.")
        if self.CHECKPOINT_CLAIM_LEASE_SECONDS < 5:
            raise ValueError("CHECKPOINT_CLAIM_LEASE_SECONDS must be >= 5.")
        if self.ANCHOR_MAX_ATTEMPTS < 1 or self.ANCHOR_RETRY_BACKOFF_SECONDS < 1:
            raise ValueError("ANCHOR_MAX_ATTEMPTS and ANCHOR_RETRY_BACKOFF_SECONDS must be >= 1.")

        if self.ANCHOR_MODE != "disabled":
            tsa_budget = self.ANCHOR_TSA_TIMEOUT_SECONDS if self.ANCHOR_MODE in ("rfc3161_only", "hybrid") else 0.0
            worm_budget = (
                (self.ANCHOR_S3_CONNECT_TIMEOUT_SECONDS + self.ANCHOR_S3_READ_TIMEOUT_SECONDS) * 2.0
                if self.ANCHOR_MODE in ("worm_only", "hybrid")
                else 0.0
            )
            required_lease = int(tsa_budget + worm_budget + 10)
            if self.CHECKPOINT_CLAIM_LEASE_SECONDS < required_lease:
                raise ValueError(
                    f"CHECKPOINT_CLAIM_LEASE_SECONDS ({self.CHECKPOINT_CLAIM_LEASE_SECONDS}s) is too short for "
                    f"ANCHOR_MODE='{self.ANCHOR_MODE}'; requires at least {required_lease}s (provider timeouts + 10s safety margin)."
                )

        stripped_cp_key = (self.CHECKPOINT_SIGNING_KEY or "").strip()
        if self.CHECKPOINT_SIGNING_KEY is not None and self.CHECKPOINT_SIGNING_KEY != "" and not stripped_cp_key:
            raise ValueError(
                "CHECKPOINT_SIGNING_KEY cannot be whitespace-only; leave it unset for fallback or set >=32 non-whitespace chars."
            )
        if stripped_cp_key and stripped_cp_key == self.JWT_SECRET_KEY.strip():
            raise ValueError(
                "CHECKPOINT_SIGNING_KEY must be distinct from JWT_SECRET_KEY."
            )
        if stripped_cp_key and self.CHECKPOINT_SIGNING_KEY_ID in ("legacy-jwt-hmac", "jwt-hmac-fallback"):
            raise ValueError(
                f"Reserved CHECKPOINT_SIGNING_KEY_ID '{self.CHECKPOINT_SIGNING_KEY_ID}' cannot be used with CHECKPOINT_SIGNING_KEY."
            )

        # Credential isolation: never reuse signing, auth, or document-storage secrets as external S3 WORM credentials
        doc_s3_ak = (self.S3_ACCESS_KEY or "").strip()
        doc_s3_sk = (self.S3_SECRET_KEY or "").strip()
        for cred_name, cred_val in (
            ("ANCHOR_S3_ACCESS_KEY", self.ANCHOR_S3_ACCESS_KEY),
            ("ANCHOR_S3_SECRET_KEY", self.ANCHOR_S3_SECRET_KEY),
        ):
            cleaned_cred = (cred_val or "").strip()
            if cleaned_cred and (
                cleaned_cred == self.JWT_SECRET_KEY
                or (stripped_cp_key and cleaned_cred == stripped_cp_key)
                or (doc_s3_ak and cleaned_cred == doc_s3_ak)
                or (doc_s3_sk and cleaned_cred == doc_s3_sk)
            ):
                raise ValueError(
                    f"{cred_name} must be isolated and must never reuse JWT, checkpoint signing, or document storage secrets."
                )

        if env == "production" and self.ANCHOR_S3_PROVIDER_MODE == "minio_locked_test":
            raise ValueError(
                "Production startup blocked: ANCHOR_S3_PROVIDER_MODE='minio_locked_test' is not permitted in production."
            )

        if self.ANCHOR_MODE in ("rfc3161_only", "hybrid"):
            tsa_url = (self.ANCHOR_TSA_URL or "").strip()
            if not self.ANCHOR_TSA_ENABLED or not tsa_url:
                raise ValueError(
                    f"ANCHOR_MODE='{self.ANCHOR_MODE}' requires ANCHOR_TSA_ENABLED=true and ANCHOR_TSA_URL."
                )
            parsed_tsa = urlparse(tsa_url)
            if parsed_tsa.scheme.lower() not in ("https", "http") or not parsed_tsa.hostname:
                raise ValueError("ANCHOR_TSA_URL must be a valid HTTP(S) URL with hostname.")
            ca_path_str = (self.ANCHOR_TSA_CA_BUNDLE_PATH or "").strip()
            archived_ca_path_str = (self.ANCHOR_TSA_ARCHIVED_CA_BUNDLE_PATH or "").strip()
            if env == "production":
                if parsed_tsa.scheme.lower() != "https":
                    raise ValueError("Production startup blocked: ANCHOR_TSA_URL must use HTTPS.")
                if not ca_path_str:
                    raise ValueError(
                        "Production startup blocked: ANCHOR_TSA_CA_BUNDLE_PATH is required for RFC 3161 anchoring."
                    )
                try:
                    validate_ca_bundle_file(
                        ca_path_str,
                        field_name="ANCHOR_TSA_CA_BUNDLE_PATH",
                        require_active_validity=True,
                    )
                except ValueError as exc:
                    raise ValueError(f"Production startup blocked: {exc}") from exc
                if (
                    self.ANCHOR_TSA_REVOCATION_MODE == "trust_store_only"
                    and not self.ANCHOR_TSA_ALLOW_TRUST_STORE_ONLY_IN_PROD
                ):
                    raise ValueError(
                        "Production startup blocked: ANCHOR_TSA_REVOCATION_MODE='trust_store_only' is rejected in production "
                        "without explicit ANCHOR_TSA_ALLOW_TRUST_STORE_ONLY_IN_PROD=true policy exception."
                    )
            elif ca_path_str:
                validate_ca_bundle_file(
                    ca_path_str,
                    field_name="ANCHOR_TSA_CA_BUNDLE_PATH",
                    require_active_validity=True,
                )
            if archived_ca_path_str:
                validate_ca_bundle_file(
                    archived_ca_path_str,
                    field_name="ANCHOR_TSA_ARCHIVED_CA_BUNDLE_PATH",
                    require_active_validity=False,
                )

        elif env == "production":
            # Validate explicitly configured certificate bundles in production even if ANCHOR_MODE is disabled.
            ca_path_str = (self.ANCHOR_TSA_CA_BUNDLE_PATH or "").strip()
            archived_ca_path_str = (self.ANCHOR_TSA_ARCHIVED_CA_BUNDLE_PATH or "").strip()
            if ca_path_str:
                validate_ca_bundle_file(
                    ca_path_str,
                    field_name="ANCHOR_TSA_CA_BUNDLE_PATH",
                    require_active_validity=True,
                )
            if archived_ca_path_str:
                validate_ca_bundle_file(
                    archived_ca_path_str,
                    field_name="ANCHOR_TSA_ARCHIVED_CA_BUNDLE_PATH",
                    require_active_validity=False,
                )

        if self.ANCHOR_MODE in ("worm_only", "hybrid"):
            if (
                not self.ANCHOR_WORM_ENABLED
                or self.ANCHOR_S3_PROVIDER_MODE == "disabled"
                or not (self.ANCHOR_S3_BUCKET or "").strip()
            ):
                raise ValueError(
                    f"ANCHOR_MODE='{self.ANCHOR_MODE}' requires ANCHOR_WORM_ENABLED=true, "
                    "non-disabled ANCHOR_S3_PROVIDER_MODE, and ANCHOR_S3_BUCKET."
                )
            if env == "production":
                if self.ANCHOR_S3_PROVIDER_MODE != "aws_s3_worm":
                    raise ValueError(
                        "Production startup blocked: ANCHOR_S3_PROVIDER_MODE must be 'aws_s3_worm' when WORM anchoring is enabled."
                    )
                if not (self.ANCHOR_S3_ACCESS_KEY or "").strip() or not (self.ANCHOR_S3_SECRET_KEY or "").strip():
                    raise ValueError(
                        "Production startup blocked: dedicated ANCHOR_S3_ACCESS_KEY and ANCHOR_S3_SECRET_KEY are required for WORM anchoring."
                    )
            if self.ANCHOR_S3_ENDPOINT_URL:
                parsed_s3 = urlparse(self.ANCHOR_S3_ENDPOINT_URL.strip())
                if parsed_s3.scheme.lower() not in ("https", "http") or not parsed_s3.hostname:
                    raise ValueError("ANCHOR_S3_ENDPOINT_URL must be a valid HTTP(S) URL with hostname.")
                if env == "production" and parsed_s3.scheme.lower() != "https":
                    raise ValueError("Production startup blocked: ANCHOR_S3_ENDPOINT_URL must use HTTPS.")

        if env in ("production", "staging"):
            if "dev-insecure" in self.JWT_SECRET_KEY or len(self.JWT_SECRET_KEY) < 32:
                raise ValueError(
                    f"{env.capitalize()} startup blocked: JWT_SECRET_KEY must be set to a strong >=32-char secret."
                )
            if self.CHECKPOINT_REQUIRE_SEPARATE_KEY and len(stripped_cp_key) < 32:
                raise ValueError(
                    f"{env.capitalize()} startup blocked: CHECKPOINT_REQUIRE_SEPARATE_KEY=true requires CHECKPOINT_SIGNING_KEY (>=32 non-whitespace chars)."
                )
            if self.CHECKPOINT_SIGNING_KEY is not None and self.CHECKPOINT_SIGNING_KEY != "" and len(stripped_cp_key) < 32:
                raise ValueError(
                    f"{env.capitalize()} startup blocked: CHECKPOINT_SIGNING_KEY must be >=32 non-whitespace chars when configured."
                )
            if env == "production" and self.DATABASE_URL.startswith("sqlite"):
                raise ValueError(
                    "Production startup warning/block: Configure PostgreSQL DATABASE_URL for production."
                )
            if env == "production" and "sslmode=disable" in self.DATABASE_URL.lower():
                raise ValueError(
                    "Production startup blocked: DATABASE_URL cannot use sslmode=disable in production."
                )
            if env == "production" and "*" in self.CORS_ORIGINS:
                raise ValueError(
                    "Production startup blocked: wildcard '*' is not permitted in CORS_ORIGINS when credentials are enabled."
                )
            if env == "production" and not self.COOKIE_SECURE:
                raise ValueError(
                    "Production startup blocked: COOKIE_SECURE must be true in production."
                )

        if self.COOKIE_SAMESITE.lower() not in ("lax", "strict", "none"):
            raise ValueError("COOKIE_SAMESITE must be 'lax', 'strict', or 'none'.")
        if self.COOKIE_SAMESITE.lower() == "none" and not self.COOKIE_SECURE:
            raise ValueError("COOKIE_SAMESITE='none' requires COOKIE_SECURE=true.")

        supported_storage = ("local", "s3", "supabase_s3", "r2")
        backend_val = (self.STORAGE_BACKEND or "local").strip().lower()
        provider_val = (self.STORAGE_PROVIDER or backend_val).strip().lower()
        if backend_val not in supported_storage:
            raise ValueError(
                f"Unsupported STORAGE_BACKEND '{self.STORAGE_BACKEND}'. Expected one of {supported_storage}."
            )
        if provider_val not in supported_storage:
            raise ValueError(
                f"Unsupported STORAGE_PROVIDER '{self.STORAGE_PROVIDER}'. Expected one of {supported_storage}."
            )

        is_s3 = backend_val in ("s3", "supabase_s3", "r2")
        endpoint = (self.S3_ENDPOINT_URL or "").strip()
        if endpoint and is_s3:
            if "<" in endpoint or ">" in endpoint:
                if env in ("production", "staging"):
                    raise ValueError(
                        f"{env.capitalize()} startup blocked: S3_ENDPOINT_URL still contains an unreplaced placeholder."
                    )
            else:
                parsed_ep = urlparse(endpoint)
                if parsed_ep.scheme.lower() not in ("http", "https") or not parsed_ep.hostname:
                    raise ValueError("S3_ENDPOINT_URL must be a valid HTTP(S) URL with hostname.")
                if env == "production" and parsed_ep.scheme.lower() != "https":
                    raise ValueError("Production startup blocked: S3_ENDPOINT_URL must use HTTPS.")

        if env == "production" and is_s3 and provider_val == "supabase_s3":
            bucket_val = (self.S3_BUCKET or self.S3_BUCKET_NAME or "").strip()
            ak_val = (self.S3_ACCESS_KEY or self.S3_ACCESS_KEY_ID or "").strip()
            sk_val = (self.S3_SECRET_KEY or self.S3_SECRET_ACCESS_KEY or "").strip()
            if not bucket_val:
                raise ValueError("Production startup blocked: S3_BUCKET / S3_BUCKET_NAME is required for supabase_s3.")
            if not endpoint or "<" in endpoint or ">" in endpoint:
                raise ValueError("Production startup blocked: valid HTTPS S3_ENDPOINT_URL is required for supabase_s3.")
            if not (self.S3_REGION or "").strip():
                raise ValueError("Production startup blocked: S3_REGION is required for supabase_s3.")
            if not ak_val or not sk_val:
                raise ValueError(
                    "Production startup blocked: S3_ACCESS_KEY_ID / S3_SECRET_ACCESS_KEY credentials are required for supabase_s3."
                )

    @model_validator(mode="after")
    def _resolve_storage_aliases(self) -> "Settings":
        env_backend = os.environ.get("STORAGE_BACKEND")
        env_provider = os.environ.get("STORAGE_PROVIDER")
        explicit_backend = "STORAGE_BACKEND" in self.model_fields_set and (
            env_backend is not None or "STORAGE_PROVIDER" not in self.model_fields_set
        )

        if env_backend and not env_provider and (self.STORAGE_BACKEND or "").strip().lower() == "local":
            self.STORAGE_BACKEND = "local"
            self.STORAGE_PROVIDER = "local"
        elif self.STORAGE_PROVIDER and (not explicit_backend or env_provider is not None):
            norm_prov = self.STORAGE_PROVIDER.strip().lower()
            self.STORAGE_PROVIDER = norm_prov
            if not (env_backend and not env_provider):
                self.STORAGE_BACKEND = "s3" if norm_prov in ("s3", "supabase_s3", "r2") else norm_prov
        else:
            norm_back = (self.STORAGE_BACKEND or "local").strip().lower()
            if norm_back in ("supabase_s3", "r2"):
                self.STORAGE_PROVIDER = self.STORAGE_PROVIDER or norm_back
                self.STORAGE_BACKEND = "s3"
            else:
                self.STORAGE_BACKEND = norm_back
                if not self.STORAGE_PROVIDER:
                    self.STORAGE_PROVIDER = norm_back

        if not (self.S3_BUCKET or "").strip() and (self.S3_BUCKET_NAME or "").strip():
            self.S3_BUCKET = self.S3_BUCKET_NAME.strip()
        if not (self.S3_ACCESS_KEY or "").strip() and (self.S3_ACCESS_KEY_ID or "").strip():
            self.S3_ACCESS_KEY = self.S3_ACCESS_KEY_ID.strip()
        if not (self.S3_SECRET_KEY or "").strip() and (self.S3_SECRET_ACCESS_KEY or "").strip():
            self.S3_SECRET_KEY = self.S3_SECRET_ACCESS_KEY.strip()
        return self

    CORS_ORIGINS: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
    ]
    CORS_ORIGIN_REGEX: Optional[str] = None

    @property
    def docs_enabled(self) -> bool:
        if self.EXPOSE_API_DOCS is not None:
            return bool(self.EXPOSE_API_DOCS)
        return self.ENVIRONMENT.lower() != "production"

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def _normalize_postgres_url(cls, value: Any) -> Any:
        if isinstance(value, str):
            trimmed = value.strip()
            if trimmed.startswith("postgres://"):
                return "postgresql+psycopg2://" + trimmed[len("postgres://"):]
        return value

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: Any) -> Any:
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith("["):
                parsed = json.loads(raw)
                return [str(item).strip().rstrip("/") for item in parsed if str(item).strip()]
            return [item.strip().rstrip("/") for item in raw.split(",") if item.strip()]
        return value

    model_config = {
        "env_file": str(BASE_DIR / ".env"),
        "env_file_encoding": "utf-8",
        "extra": "ignore",
    }


settings = Settings()
settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
