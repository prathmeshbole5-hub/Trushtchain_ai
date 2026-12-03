from dataclasses import dataclass
import ipaddress
import socket
from typing import Callable, Iterable, Optional
from urllib.parse import urlparse

from app.services.anchoring.base import ProviderSecurityError

ResolverFn = Callable[[str, int], Iterable[str]]


@dataclass(frozen=True)
class SafeNetworkPolicy:
    """Strict outbound network policy enforced on external anchoring requests."""

    connect_timeout_seconds: float = 3.0
    read_timeout_seconds: float = 8.0
    max_response_bytes: int = 262_144  # 256 KiB ceiling for provider responses
    follow_redirects: bool = False
    require_https: bool = True

    def __post_init__(self) -> None:
        if self.connect_timeout_seconds <= 0 or self.read_timeout_seconds <= 0:
            raise ValueError("Network timeouts must be positive.")
        if self.max_response_bytes <= 0:
            raise ValueError("max_response_bytes must be positive.")
        if self.follow_redirects:
            raise ValueError("Automatic HTTP redirects are prohibited for external anchoring.")


def default_dns_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    ips: list[str] = []
    for _, _, _, _, sockaddr in infos:
        if sockaddr and len(sockaddr) >= 1:
            ips.append(str(sockaddr[0]))
    return ips


def _unwrap_ip(raw_ip: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    ip = ipaddress.ip_address(raw_ip.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def is_disallowed_ip(raw_ip: str) -> Optional[str]:
    """
    Returns a rejection reason if raw_ip targets loopback, private, link-local,
    multicast, reserved, unspecified, or non-global address space; else None.
    """
    try:
        ip = _unwrap_ip(raw_ip)
    except ValueError:
        return f"invalid IP address '{raw_ip}'"

    if ip.is_loopback:
        return "loopback address is prohibited"
    if ip.is_link_local:
        return "link-local address is prohibited"
    if ip.is_multicast:
        return "multicast address is prohibited"
    if ip.is_unspecified:
        return "unspecified address is prohibited"
    if ip.is_private:
        return "private address is prohibited"
    if ip.is_reserved:
        return "reserved address is prohibited"
    if isinstance(ip, ipaddress.IPv6Address) and ip.is_site_local:
        return "site-local address is prohibited"
    if not ip.is_global:
        return "non-global address is prohibited"
    return None


def reject_caller_supplied_endpoint(caller_url: Optional[str]) -> None:
    """Rejects any API-payload or caller-supplied external provider endpoint."""
    if caller_url is not None and str(caller_url).strip():
        raise ProviderSecurityError(
            "Caller-supplied external provider endpoints are strictly prohibited."
        )


def validate_external_provider_url(
    url: str,
    *,
    environment: str = "production",
    allow_http_in_non_prod: bool = False,
    allow_private_in_test: bool = False,
    resolver: Optional[ResolverFn] = None,
) -> str:
    """
    Validates a server-configured external anchoring provider URL against SSRF,
    insecure schemes, embedded URL credentials, and unsafe DNS resolutions.
    """
    raw = (url or "").strip()
    if not raw:
        raise ProviderSecurityError("External provider URL must not be empty.")
    if any(ch.isspace() for ch in raw):
        raise ProviderSecurityError("External provider URL must not contain whitespace.")

    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    env = (environment or "").strip().lower()
    is_prod = env == "production"

    if scheme == "https":
        pass
    elif scheme == "http":
        if is_prod or not allow_http_in_non_prod:
            raise ProviderSecurityError(
                f"HTTPS is required for external provider URLs (scheme '{scheme}' rejected)."
            )
    else:
        raise ProviderSecurityError(
            f"Unsupported external provider URL scheme '{scheme}'. Only HTTPS is allowed."
        )

    if parsed.username is not None or parsed.password is not None:
        raise ProviderSecurityError("Embedded credentials in external provider URLs are prohibited.")

    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ProviderSecurityError("External provider URL must include a valid hostname.")
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local") or host.endswith(".internal"):
        if is_prod or not allow_private_in_test:
            raise ProviderSecurityError(f"Local/internal hostname '{host}' is prohibited.")

    port = parsed.port or (443 if scheme == "https" else 80)

    # Check literal IP host immediately without DNS
    try:
        _unwrap_ip(host)
        literal_ip = True
    except ValueError:
        literal_ip = False

    if literal_ip:
        reason = is_disallowed_ip(host)
        if reason and (is_prod or not allow_private_in_test):
            raise ProviderSecurityError(f"External provider IP '{host}' rejected: {reason}.")
        return raw

    resolve = resolver or default_dns_resolver
    try:
        resolved_ips = list(resolve(host, port))
    except OSError as exc:
        raise ProviderSecurityError(
            f"DNS resolution failed for external provider host '{host}' ({type(exc).__name__})."
        ) from exc

    if not resolved_ips:
        raise ProviderSecurityError(f"DNS resolution returned no addresses for host '{host}'.")

    for ip_str in resolved_ips:
        reason = is_disallowed_ip(ip_str)
        if reason and (is_prod or not allow_private_in_test):
            raise ProviderSecurityError(
                f"External provider host '{host}' resolved to disallowed IP '{ip_str}': {reason}."
            )

    return raw
