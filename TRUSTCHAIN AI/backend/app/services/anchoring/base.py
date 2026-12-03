from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Optional, Protocol, runtime_checkable

ProviderType = Literal["trusted_timestamp", "immutable_storage", "transparency_log"]
VALID_PROVIDER_TYPES: tuple[ProviderType, ...] = (
    "trusted_timestamp",
    "immutable_storage",
    "transparency_log",
)


class AnchoringError(Exception):
    """Base error for external checkpoint anchoring providers."""


class ProviderConfigurationError(AnchoringError):
    """Raised when provider configuration is missing, invalid, or unsafe."""


class ProviderSecurityError(AnchoringError):
    """Raised when SSRF, endpoint, trust, or credential-isolation checks fail."""


class ProviderTransientError(AnchoringError):
    """Raised on retryable network/timeout/availability errors."""


class ProviderVerificationError(AnchoringError):
    """Raised when external proof structure or authenticity fails validation."""


@dataclass(frozen=True)
class ProviderCapabilities:
    """Declares what cryptographic/storage guarantees a provider genuinely supplies."""

    provider_name: str
    provider_type: ProviderType
    supports_trusted_timestamp: bool = False
    supports_immutable_storage: bool = False
    supports_transparency_log: bool = False
    supports_offline_verification: bool = False
    production_grade: bool = False
    notes: str = ""

    def __post_init__(self) -> None:
        if not self.provider_name or not self.provider_name.strip():
            raise ValueError("provider_name must be non-empty.")
        if self.provider_type not in VALID_PROVIDER_TYPES:
            raise ValueError(f"Unsupported provider_type '{self.provider_type}'.")


@dataclass(frozen=True)
class AnchorEvidence:
    """Normalized non-secret receipt produced by an external anchor submission."""

    provider_name: str
    provider_type: ProviderType
    manifest_hash: str
    anchor_uri: Optional[str] = None
    anchored_at: Optional[datetime] = None
    proof_payload: dict[str, Any] = field(default_factory=dict)
    production_grade: bool = False

    def __post_init__(self) -> None:
        if not self.provider_name or not self.provider_name.strip():
            raise ValueError("provider_name must be non-empty.")
        if self.provider_type not in VALID_PROVIDER_TYPES:
            raise ValueError(f"Unsupported provider_type '{self.provider_type}'.")
        if len(self.manifest_hash) != 64:
            raise ValueError("manifest_hash must be a 64-character SHA-256 hex digest.")
        int(self.manifest_hash, 16)


@dataclass(frozen=True)
class ExternalVerifyResult:
    """Normalized outcome of verifying an external checkpoint proof."""

    verified: bool
    provider_name: str
    provider_type: ProviderType
    production_grade: bool = False
    trusted_timestamp_verified: bool = False
    immutable_storage_verified: bool = False
    offline_verifiable: bool = False
    reason: Optional[str] = None
    verified_at: Optional[datetime] = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.provider_name or not self.provider_name.strip():
            raise ValueError("provider_name must be non-empty.")
        if self.provider_type not in VALID_PROVIDER_TYPES:
            raise ValueError(f"Unsupported provider_type '{self.provider_type}'.")
        if not self.verified and (self.trusted_timestamp_verified or self.immutable_storage_verified):
            raise ValueError("Capability flags cannot be True when verified is False.")


@runtime_checkable
class ExternalAnchorProvider(Protocol):
    """Vendor-neutral interface for external checkpoint anchoring providers."""

    provider_name: str
    provider_type: ProviderType

    def is_configured(self) -> bool:
        ...

    def capability_check(self) -> ProviderCapabilities:
        ...

    def anchor(
        self,
        *,
        scope_type: str,
        scope_id: str,
        checkpoint_seq: int,
        event_count: int,
        head_hash: str,
        manifest_hash: str,
        manifest: dict[str, Any],
        prior_proof: Optional[dict[str, Any]] = None,
    ) -> AnchorEvidence:
        ...

    def verify(
        self,
        *,
        scope_type: str,
        scope_id: str,
        manifest_hash: str,
        anchor_uri: Optional[str],
        anchor_proof: Optional[dict[str, Any]],
    ) -> ExternalVerifyResult:
        ...
