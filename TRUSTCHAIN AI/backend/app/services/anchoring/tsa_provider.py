import base64
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
from pathlib import Path
import secrets
from typing import Any, Callable, Optional, Sequence
from asn1crypto import algos, cms, core, tsp, x509 as asn1_x509
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.x509 import ocsp as crypto_ocsp
from cryptography.x509.oid import ExtendedKeyUsageOID, ExtensionOID
import httpx

from app.core.config import settings, validate_ca_bundle_file, validate_ca_bundle_pem_bytes
from app.services.anchoring.base import (
    AnchorEvidence,
    ExternalVerifyResult,
    ProviderCapabilities,
    ProviderConfigurationError,
    ProviderSecurityError,
    ProviderTransientError,
    ProviderVerificationError,
)
from app.services.anchoring.ssrf import (
    ResolverFn,
    SafeNetworkPolicy,
    validate_external_provider_url,
)

OID_SHA1 = "1.3.14.3.2.26"
OID_SHA256 = "2.16.840.1.101.3.4.2.1"
OID_SHA384 = "2.16.840.1.101.3.4.2.2"
OID_SHA512 = "2.16.840.1.101.3.4.2.3"
OID_SIGNED_DATA = "1.2.840.113549.1.7.2"
OID_TST_INFO = "1.2.840.113549.1.9.16.1.4"
OID_ATTR_CONTENT_TYPE = "1.2.840.113549.1.9.3"
OID_ATTR_MESSAGE_DIGEST = "1.2.840.113549.1.9.4"
OID_ATTR_SIGNING_CERTIFICATE = "1.2.840.113549.1.9.16.2.12"
OID_ATTR_SIGNING_CERTIFICATE_V2 = "1.2.840.113549.1.9.16.2.47"

HARD_MAX_RESPONSE_BYTES = 262_144  # 256 KiB ceiling for TSA and CRL downloads

_ALLOWED_CMS_DIGESTS: dict[str, tuple[str, hashes.HashAlgorithm]] = {
    OID_SHA256: ("sha256", hashes.SHA256()),
    OID_SHA384: ("sha384", hashes.SHA384()),
    OID_SHA512: ("sha512", hashes.SHA512()),
}

_VALID_REVOCATION_MODES = ("snapshot_or_crl", "strict_live", "trust_store_only")


class _ESSIssuerSerial(core.Sequence):
    _fields = [
        ("issuer", asn1_x509.GeneralNames),
        ("serial_number", core.Integer),
    ]


class _ESSCertID(core.Sequence):
    _fields = [
        ("cert_hash", core.OctetString),
        ("issuer_serial", _ESSIssuerSerial, {"optional": True}),
    ]


class _ESSCertIDSequence(core.SequenceOf):
    _child_spec = _ESSCertID


class _ESSAnySequence(core.SequenceOf):
    _child_spec = core.Any


class _SigningCertificate(core.Sequence):
    _fields = [
        ("certs", _ESSCertIDSequence),
        ("policies", _ESSAnySequence, {"optional": True}),
    ]


class _ESSCertIDv2(core.Sequence):
    _fields = [
        ("hash_algorithm", algos.DigestAlgorithm, {"optional": True}),
        ("cert_hash", core.OctetString),
        ("issuer_serial", _ESSIssuerSerial, {"optional": True}),
    ]


class _ESSCertIDv2Sequence(core.SequenceOf):
    _child_spec = _ESSCertIDv2


class _SigningCertificateV2(core.Sequence):
    _fields = [
        ("certs", _ESSCertIDv2Sequence),
        ("policies", _ESSAnySequence, {"optional": True}),
    ]


def _der_read_tlv(buf: bytes, pos: int) -> tuple[int, bytes, int]:
    if pos + 2 > len(buf):
        raise ProviderVerificationError("Truncated DER element.")
    tag = buf[pos]
    pos += 1
    length_byte = buf[pos]
    pos += 1
    if length_byte & 0x80:
        num_len_bytes = length_byte & 0x7F
        if num_len_bytes == 0 or pos + num_len_bytes > len(buf):
            raise ProviderVerificationError("Invalid DER length encoding.")
        length = int.from_bytes(buf[pos : pos + num_len_bytes], "big")
        pos += num_len_bytes
    else:
        length = length_byte
    if pos + length > len(buf):
        raise ProviderVerificationError("Truncated DER element value.")
    return tag, buf[pos : pos + length], pos + length


def _extract_spki_key_bytes(public_key: Any) -> bytes:
    """Extracts the raw subjectPublicKey BIT STRING value per RFC 6960 Section 4.1.1."""
    spki = public_key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    tag, seq_body, end_pos = _der_read_tlv(spki, 0)
    if tag != 0x30 or end_pos != len(spki):
        raise ProviderVerificationError("Malformed SubjectPublicKeyInfo DER structure.")
    _, _, key_pos = _der_read_tlv(seq_body, 0)
    bit_tag, bit_val, _ = _der_read_tlv(seq_body, key_pos)
    if bit_tag != 0x03 or len(bit_val) < 2 or bit_val[0] != 0:
        raise ProviderVerificationError("Malformed subjectPublicKey BIT STRING.")
    return bit_val[1:]


def _read_bounded_stream(resp: httpx.Response, max_bytes: int, label: str) -> bytes:
    max_kb = max_bytes // 1024
    content_len = resp.headers.get("content-length")
    if content_len is not None:
        try:
            if int(content_len) > max_bytes:
                raise ProviderSecurityError(
                    f"{label} response Content-Length exceeds {max_bytes} byte ({max_kb} KB) limit."
                )
        except ValueError:
            pass
    chunks: list[bytes] = []
    total = 0
    for chunk in resp.iter_bytes():
        total += len(chunk)
        if total > max_bytes:
            raise ProviderSecurityError(
                f"{label} response stream exceeds {max_bytes} byte ({max_kb} KB) limit."
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _verify_ess_signing_certificate(
    ess_oid: str,
    raw_attr_val_der: bytes,
    leaf_cert: x509.Certificate,
) -> None:
    """
    Validates RFC 2634 SigningCertificate / RFC 5035+5816 SigningCertificateV2
    signed attribute binding against the selected TSA leaf certificate DER.
    """
    try:
        if ess_oid == OID_ATTR_SIGNING_CERTIFICATE:
            parsed = _SigningCertificate.load(raw_attr_val_der)
            is_v2 = False
        elif ess_oid == OID_ATTR_SIGNING_CERTIFICATE_V2:
            parsed = _SigningCertificateV2.load(raw_attr_val_der)
            is_v2 = True
        else:
            raise ProviderVerificationError(f"Unsupported ESS attribute OID '{ess_oid}'.")
        if len(parsed.dump()) != len(raw_attr_val_der):
            raise ProviderVerificationError("Trailing bytes detected inside ESS signing-certificate attribute.")
    except ProviderVerificationError:
        raise
    except Exception as exc:
        raise ProviderVerificationError("Malformed DER ESS signing-certificate attribute.") from exc

    certs = parsed["certs"]
    if certs is None or len(certs) == 0:
        raise ProviderVerificationError("ESS signing-certificate attribute contains no ESSCertID entries.")

    ess_cert_id = certs[0]
    if is_v2:
        raw_alg = ess_cert_id["hash_algorithm"]
        if raw_alg is None or raw_alg.native is None:
            alg_oid = OID_SHA256
        else:
            alg_oid = raw_alg["algorithm"].dotted
        if alg_oid not in _ALLOWED_CMS_DIGESTS:
            raise ProviderVerificationError(f"Unsupported ESSCertIDv2 hash algorithm OID '{alg_oid}'.")
        py_hash_name, _ = _ALLOWED_CMS_DIGESTS[alg_oid]
    else:
        py_hash_name = "sha1"

    leaf_der = leaf_cert.public_bytes(serialization.Encoding.DER)
    expected_cert_hash = getattr(hashlib, py_hash_name)(leaf_der).digest()
    actual_cert_hash = bytes(ess_cert_id["cert_hash"].native)
    if not hmac.compare_digest(actual_cert_hash, expected_cert_hash):
        raise ProviderVerificationError("ESS certHash does not match TSA signer certificate DER.")

    issuer_serial = ess_cert_id["issuer_serial"]
    if issuer_serial is not None and issuer_serial.native is not None:
        if int(issuer_serial["serial_number"].native) != leaf_cert.serial_number:
            raise ProviderVerificationError("ESS issuerSerial.serialNumber does not match TSA signer certificate.")
        expected_issuer_der = leaf_cert.issuer.public_bytes()
        dir_names = [
            gn.chosen.untag().dump()
            for gn in issuer_serial["issuer"]
            if gn.name == "directory_name"
        ]
        if not dir_names or not all(hmac.compare_digest(dn, expected_issuer_der) for dn in dir_names):
            raise ProviderVerificationError("ESS issuerSerial.issuer does not match TSA signer certificate issuer.")


def _to_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _cert_sha256(cert: x509.Certificate) -> str:
    return cert.fingerprint(hashes.SHA256()).hex()


def _load_pem_certificates(pem_bytes: bytes) -> list[x509.Certificate]:
    return x509.load_pem_x509_certificates(pem_bytes)


def _verify_signed_blob_with_cert(
    cert: x509.Certificate,
    signature: bytes,
    data: bytes,
    hash_alg: hashes.HashAlgorithm,
    sig_alg_oid: str,
    sig_params: Any = None,
) -> None:
    pub = cert.public_key()
    if isinstance(pub, rsa.RSAPublicKey):
        if sig_alg_oid == "1.2.840.113549.1.1.10":  # rsassa_pss
            mgf_hash = hash_alg
            salt_len = padding.PSS.AUTO
            try:
                if sig_params is not None and sig_params.native:
                    slt = sig_params["salt_length"].native
                    if isinstance(slt, int):
                        salt_len = slt
            except Exception:
                pass
            pub.verify(signature, data, padding.PSS(mgf=padding.MGF1(mgf_hash), salt_length=salt_len), hash_alg)
        elif sig_alg_oid in (
            "1.2.840.113549.1.1.1",  # rsaEncryption
            "1.2.840.113549.1.1.11",  # sha256WithRSAEncryption
            "1.2.840.113549.1.1.12",  # sha384WithRSAEncryption
            "1.2.840.113549.1.1.13",  # sha512WithRSAEncryption
        ):
            pub.verify(signature, data, padding.PKCS1v15(), hash_alg)
        else:
            raise ProviderVerificationError(f"Unsupported or weak RSA signature algorithm OID '{sig_alg_oid}'.")
    elif isinstance(pub, ec.EllipticCurvePublicKey):
        if sig_alg_oid in (
            "1.2.840.10045.2.1",  # ecPublicKey
            "1.2.840.10045.4.3.2",  # ecdsa-with-SHA256
            "1.2.840.10045.4.3.3",  # ecdsa-with-SHA384
            "1.2.840.10045.4.3.4",  # ecdsa-with-SHA512
        ):
            pub.verify(signature, data, ec.ECDSA(hash_alg))
        else:
            raise ProviderVerificationError(f"Unsupported or weak ECDSA signature algorithm OID '{sig_alg_oid}'.")
    else:
        raise ProviderVerificationError(f"Unsupported TSA signer public key type '{type(pub).__name__}'.")


def _verify_cert_signature_by_issuer(cert: x509.Certificate, issuer: x509.Certificate) -> None:
    hash_alg = cert.signature_hash_algorithm
    if hash_alg is None or isinstance(hash_alg, (hashes.MD5, hashes.SHA1)):
        raise ProviderVerificationError("Certificate uses unsupported or weak signature hash algorithm.")
    pub = issuer.public_key()
    try:
        if isinstance(pub, rsa.RSAPublicKey):
            if isinstance(cert.signature_algorithm_parameters, padding.PSS):
                pub.verify(
                    cert.signature,
                    cert.tbs_certificate_bytes,
                    cert.signature_algorithm_parameters,
                    hash_alg,
                )
            else:
                pub.verify(cert.signature, cert.tbs_certificate_bytes, padding.PKCS1v15(), hash_alg)
        elif isinstance(pub, ec.EllipticCurvePublicKey):
            pub.verify(cert.signature, cert.tbs_certificate_bytes, ec.ECDSA(hash_alg))
        else:
            raise ProviderVerificationError(f"Unsupported issuer public key type '{type(pub).__name__}'.")
    except InvalidSignature as exc:
        raise ProviderVerificationError("Certificate chain signature verification failed.") from exc


@dataclass(frozen=True)
class RevocationResult:
    """Explicit outcome of TSA certificate revocation validation."""

    satisfied: bool
    status: str  # verified_not_revoked | revoked | unavailable
    checked: bool
    method: Optional[str] = None
    snapshot_b64: Optional[str] = None
    this_update: Optional[str] = None
    next_update: Optional[str] = None
    revocation_time: Optional[str] = None
    issuer_fingerprint: Optional[str] = None
    reason: str = ""

    def to_evidence_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "status": self.status,
            "checked": self.checked,
            "method": self.method,
            "this_update": self.this_update,
            "next_update": self.next_update,
            "issuer_fingerprint": self.issuer_fingerprint,
            "reason": self.reason,
        }
        if self.snapshot_b64 is not None:
            out["snapshot_b64"] = self.snapshot_b64
        if self.revocation_time is not None:
            out["revocation_time"] = self.revocation_time
        return out


class RevocationVerifier:
    """
    Validates TSA certificate revocation via DER CRL or OCSP snapshots, or live
    CRL Distribution Points when HTTP fetching is permitted. Never treats missing
    revocation evidence as verified.
    """

    def __init__(
        self,
        *,
        revocation_mode: str = "snapshot_or_crl",
        environment: str = "production",
        network_policy: Optional[SafeNetworkPolicy] = None,
        allow_http_in_non_prod: bool = False,
        allow_private_in_test: bool = False,
        dns_resolver: Optional[ResolverFn] = None,
        http_client_factory: Optional[Callable[[], httpx.Client]] = None,
    ) -> None:
        if revocation_mode not in _VALID_REVOCATION_MODES:
            raise ProviderConfigurationError(f"Unsupported revocation_mode '{revocation_mode}'.")
        self.revocation_mode = revocation_mode
        self.environment = environment
        self.network_policy = network_policy or SafeNetworkPolicy()
        self.allow_http_in_non_prod = allow_http_in_non_prod
        self.allow_private_in_test = allow_private_in_test
        self.dns_resolver = dns_resolver
        self.http_client_factory = http_client_factory

    def _validate_crl_bytes(
        self,
        crl_der: bytes,
        leaf_cert: x509.Certificate,
        issuer_cert: x509.Certificate,
        check_time: datetime,
        method: str,
    ) -> RevocationResult:
        try:
            crl_obj = x509.load_der_x509_crl(crl_der)
        except Exception as exc:
            raise ProviderVerificationError("Malformed DER CRL payload.") from exc

        if crl_obj.issuer != issuer_cert.subject:
            raise ProviderVerificationError("CRL issuer does not match TSA certificate issuer.")

        try:
            ku = issuer_cert.extensions.get_extension_for_oid(ExtensionOID.KEY_USAGE).value
            if not ku.crl_sign:
                raise ProviderVerificationError("Issuer certificate KeyUsage does not permit cRLSign.")
        except x509.ExtensionNotFound:
            pass

        if not crl_obj.is_signature_valid(issuer_cert.public_key()):
            raise ProviderVerificationError("CRL cryptographic signature verification failed.")

        last_upd = _to_utc(crl_obj.last_update_utc)
        next_upd = _to_utc(crl_obj.next_update_utc) if crl_obj.next_update_utc else None
        if check_time < last_upd:
            raise ProviderVerificationError("CRL thisUpdate is later than evaluation time.")
        if next_upd is None or check_time > next_upd:
            raise ProviderVerificationError("CRL has expired or lacks nextUpdate freshness bound.")

        revoked_entry = crl_obj.get_revoked_certificate_by_serial_number(leaf_cert.serial_number)
        if revoked_entry is not None:
            rev_dt = _to_utc(revoked_entry.revocation_date_utc)
            return RevocationResult(
                satisfied=False,
                status="revoked",
                checked=True,
                method=method,
                snapshot_b64=base64.b64encode(crl_der).decode("ascii"),
                this_update=last_upd.isoformat(),
                next_update=next_upd.isoformat(),
                revocation_time=rev_dt.isoformat(),
                issuer_fingerprint=_cert_sha256(issuer_cert),
                reason=f"TSA certificate serial {leaf_cert.serial_number} is revoked in CRL.",
            )

        return RevocationResult(
            satisfied=True,
            status="verified_not_revoked",
            checked=True,
            method=method,
            snapshot_b64=base64.b64encode(crl_der).decode("ascii"),
            this_update=last_upd.isoformat(),
            next_update=next_upd.isoformat(),
            issuer_fingerprint=_cert_sha256(issuer_cert),
            reason="CRL signature, issuer, freshness, and certificate serial verified.",
        )

    def _validate_ocsp_bytes(
        self,
        ocsp_der: bytes,
        leaf_cert: x509.Certificate,
        issuer_cert: x509.Certificate,
        check_time: datetime,
    ) -> RevocationResult:
        try:
            ocsp_resp = crypto_ocsp.load_der_ocsp_response(ocsp_der)
        except Exception as exc:
            raise ProviderVerificationError("Malformed DER OCSP response payload.") from exc

        if ocsp_resp.response_status != crypto_ocsp.OCSPResponseStatus.SUCCESSFUL:
            raise ProviderVerificationError(f"OCSP response failed with status {ocsp_resp.response_status.name}.")

        if ocsp_resp.serial_number != leaf_cert.serial_number:
            raise ProviderVerificationError("OCSP serialNumber does not match TSA leaf certificate.")

        hash_alg = ocsp_resp.hash_algorithm
        if not isinstance(hash_alg, (hashes.SHA1, hashes.SHA256, hashes.SHA384, hashes.SHA512)):
            raise ProviderVerificationError("OCSP response uses unsupported CertID hash algorithm.")

        h_name = hashes.Hash(hash_alg)
        h_name.update(issuer_cert.subject.public_bytes())
        if not hmac.compare_digest(ocsp_resp.issuer_name_hash, h_name.finalize()):
            raise ProviderVerificationError("OCSP issuerNameHash does not match TSA issuer certificate.")

        h_key = hashes.Hash(hash_alg)
        h_key.update(_extract_spki_key_bytes(issuer_cert.public_key()))
        if not hmac.compare_digest(ocsp_resp.issuer_key_hash, h_key.finalize()):
            raise ProviderVerificationError("OCSP issuerKeyHash does not match TSA issuer certificate.")

        # Resolve responder certificate unambiguously by responderId + embedded certs
        responder_cert: Optional[x509.Certificate] = None
        embedded_certs = list(ocsp_resp.certificates or [])

        def _matches_responder_id(cert_obj: x509.Certificate) -> bool:
            if ocsp_resp.responder_name is not None:
                return cert_obj.subject == ocsp_resp.responder_name
            if ocsp_resp.responder_key_hash is not None:
                hk = hashes.Hash(hashes.SHA1())
                hk.update(_extract_spki_key_bytes(cert_obj.public_key()))
                return hmac.compare_digest(ocsp_resp.responder_key_hash, hk.finalize())
            return False

        matching_embedded = [c for c in embedded_certs if _matches_responder_id(c)]
        if len(matching_embedded) > 1:
            unique_fps = {_cert_sha256(c) for c in matching_embedded}
            if len(unique_fps) > 1:
                raise ProviderVerificationError("Ambiguous multiple embedded OCSP responder certificates matched.")

        if matching_embedded:
            cand = matching_embedded[0]
            if _cert_sha256(cand) == _cert_sha256(issuer_cert):
                responder_cert = issuer_cert
            else:
                if cand.issuer != issuer_cert.subject:
                    raise ProviderVerificationError("Delegated OCSP responder certificate issuer mismatch.")
                _verify_cert_signature_by_issuer(cand, issuer_cert)
                if check_time < _to_utc(cand.not_valid_before_utc) or check_time > _to_utc(cand.not_valid_after_utc):
                    raise ProviderVerificationError("Delegated OCSP responder certificate is expired or not yet valid.")
                try:
                    bc = cand.extensions.get_extension_for_oid(ExtensionOID.BASIC_CONSTRAINTS).value
                    if bc.ca:
                        raise ProviderVerificationError("Delegated OCSP responder certificate must have BasicConstraints ca=False.")
                except x509.ExtensionNotFound as exc:
                    raise ProviderVerificationError("Delegated OCSP responder certificate missing BasicConstraints.") from exc
                try:
                    eku = cand.extensions.get_extension_for_oid(ExtensionOID.EXTENDED_KEY_USAGE).value
                except x509.ExtensionNotFound as exc:
                    raise ProviderVerificationError("Delegated OCSP responder certificate missing ExtendedKeyUsage.") from exc
                if ExtendedKeyUsageOID.OCSP_SIGNING not in eku:
                    raise ProviderVerificationError("Delegated OCSP responder certificate lacks id-kp-OCSPSigning EKU.")
                responder_cert = cand
        elif embedded_certs:
            if _matches_responder_id(issuer_cert):
                responder_cert = issuer_cert
            else:
                raise ProviderVerificationError("OCSP responder certificate could not be matched cleanly.")
        else:
            if not _matches_responder_id(issuer_cert):
                raise ProviderVerificationError("OCSP responder identity does not match TSA issuer certificate.")
            responder_cert = issuer_cert

        sig_alg_hash = ocsp_resp.signature_hash_algorithm
        if sig_alg_hash is None or isinstance(sig_alg_hash, (hashes.MD5, hashes.SHA1)):
            raise ProviderVerificationError("OCSP response uses weak/unsupported signature algorithm.")
        pub = responder_cert.public_key()
        try:
            if isinstance(pub, rsa.RSAPublicKey):
                pub.verify(ocsp_resp.signature, ocsp_resp.tbs_response_bytes, padding.PKCS1v15(), sig_alg_hash)
            elif isinstance(pub, ec.EllipticCurvePublicKey):
                pub.verify(ocsp_resp.signature, ocsp_resp.tbs_response_bytes, ec.ECDSA(sig_alg_hash))
            else:
                raise ProviderVerificationError("Unsupported OCSP responder key type.")
        except InvalidSignature as exc:
            raise ProviderVerificationError("OCSP signature verification failed.") from exc

        this_upd = _to_utc(ocsp_resp.this_update_utc) if ocsp_resp.this_update_utc else None
        next_upd = _to_utc(ocsp_resp.next_update_utc) if ocsp_resp.next_update_utc else None
        if this_upd is None or next_upd is None or check_time < this_upd or check_time > next_upd:
            raise ProviderVerificationError("OCSP response freshness window is invalid or expired.")

        if ocsp_resp.certificate_status == crypto_ocsp.OCSPCertStatus.REVOKED:
            rev_dt = _to_utc(ocsp_resp.revocation_time_utc) if ocsp_resp.revocation_time_utc else None
            return RevocationResult(
                satisfied=False,
                status="revoked",
                checked=True,
                method="ocsp_snapshot",
                snapshot_b64=base64.b64encode(ocsp_der).decode("ascii"),
                this_update=this_upd.isoformat(),
                next_update=next_upd.isoformat(),
                revocation_time=rev_dt.isoformat() if rev_dt else None,
                issuer_fingerprint=_cert_sha256(issuer_cert),
                reason="TSA certificate is marked REVOKED in OCSP response.",
            )

        if ocsp_resp.certificate_status != crypto_ocsp.OCSPCertStatus.GOOD:
            return RevocationResult(
                satisfied=False,
                status="unavailable",
                checked=False,
                method="ocsp_snapshot",
                reason="OCSP responder returned UNKNOWN status.",
            )

        return RevocationResult(
            satisfied=True,
            status="verified_not_revoked",
            checked=True,
            method="ocsp_snapshot",
            snapshot_b64=base64.b64encode(ocsp_der).decode("ascii"),
            this_update=this_upd.isoformat(),
            next_update=next_upd.isoformat(),
            issuer_fingerprint=_cert_sha256(issuer_cert),
            reason="OCSP signature, issuer, freshness, and GOOD status verified.",
        )

    def _fetch_crl_from_cdp(self, leaf_cert: x509.Certificate) -> Optional[bytes]:
        if self.http_client_factory is None:
            return None
        try:
            cdp_ext = leaf_cert.extensions.get_extension_for_oid(ExtensionOID.CRL_DISTRIBUTION_POINTS).value
        except x509.ExtensionNotFound:
            return None

        urls: list[str] = []
        for dp in cdp_ext:
            if dp.full_name:
                for gn in dp.full_name:
                    if isinstance(gn, x509.UniformResourceIdentifier):
                        urls.append(gn.value)

        max_crl_bytes = min(int(self.network_policy.max_response_bytes), HARD_MAX_RESPONSE_BYTES)
        for url in urls:
            safe_url = validate_external_provider_url(
                url,
                environment=self.environment,
                allow_http_in_non_prod=self.allow_http_in_non_prod,
                allow_private_in_test=self.allow_private_in_test,
                resolver=self.dns_resolver,
            )
            client = self.http_client_factory()
            try:
                with client.stream("GET", safe_url, follow_redirects=False) as resp:
                    if 300 <= resp.status_code < 400 or resp.is_redirect:
                        raise ProviderSecurityError("CRL HTTP redirects are prohibited.")
                    if resp.status_code in (429, 500, 502, 503, 504):
                        raise ProviderTransientError(f"CRL endpoint returned transient HTTP {resp.status_code}.")
                    if resp.status_code != 200:
                        raise ProviderVerificationError(f"CRL endpoint rejected request with HTTP {resp.status_code}.")
                    data = _read_bounded_stream(resp, max_crl_bytes, "CRL")
                    if not data:
                        raise ProviderVerificationError("CRL endpoint returned empty response body.")
                    return data
            except (ProviderSecurityError, ProviderTransientError, ProviderVerificationError):
                raise
            except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPError) as exc:
                raise ProviderTransientError(f"CRL fetch failed ({type(exc).__name__}).") from exc
            finally:
                client.close()
        return None

    def check_revocation(
        self,
        *,
        leaf_cert: x509.Certificate,
        issuer_cert: x509.Certificate,
        evaluation_time: datetime,
        persisted_evidence: Optional[dict[str, Any]] = None,
        allow_live_fetch: bool = False,
    ) -> RevocationResult:
        eval_utc = _to_utc(evaluation_time)

        if persisted_evidence and persisted_evidence.get("snapshot_b64"):
            raw = base64.b64decode(persisted_evidence["snapshot_b64"])
            method = str(persisted_evidence.get("method") or "crl_snapshot")
            if "ocsp" in method:
                return self._validate_ocsp_bytes(raw, leaf_cert, issuer_cert, eval_utc)
            return self._validate_crl_bytes(raw, leaf_cert, issuer_cert, eval_utc, method=method)

        if allow_live_fetch or self.revocation_mode == "strict_live":
            crl_bytes = self._fetch_crl_from_cdp(leaf_cert)
            if crl_bytes is not None:
                return self._validate_crl_bytes(
                    crl_bytes,
                    leaf_cert,
                    issuer_cert,
                    eval_utc,
                    method="crl_snapshot" if self.revocation_mode == "snapshot_or_crl" else "crl_live",
                )

        if self.revocation_mode == "trust_store_only":
            return RevocationResult(
                satisfied=True,
                status="unavailable",
                checked=False,
                method=None,
                reason="Revocation evidence unavailable (explicit trust_store_only policy; revocation NOT verified).",
            )

        return RevocationResult(
            satisfied=False,
            status="unavailable",
            checked=False,
            method=None,
            reason=f"Revocation evidence unavailable under '{self.revocation_mode}' policy.",
        )


class RFC3161TSAProvider:
    """
    Production-grade RFC 3161 Trusted Timestamp Authority client and independent
    cryptographic verifier implementing ExternalAnchorProvider.
    """

    provider_name = "rfc3161_tsa"
    provider_type = "trusted_timestamp"

    def __init__(
        self,
        *,
        tsa_url: Optional[str] = None,
        trusted_ca_pems: Optional[Sequence[bytes]] = None,
        archived_ca_pems: Optional[Sequence[bytes]] = None,
        ca_bundle_path: Optional[str] = None,
        archived_ca_bundle_path: Optional[str] = None,
        policy_oid: Optional[str] = None,
        revocation_mode: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
        max_clock_skew_seconds: Optional[int] = None,
        environment: Optional[str] = None,
        is_test_ca: bool = False,
        allow_http_in_non_prod: bool = False,
        allow_private_in_test: bool = False,
        dns_resolver: Optional[ResolverFn] = None,
        http_client_factory: Optional[Callable[[], httpx.Client]] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
    ) -> None:
        self.environment = (environment or settings.ENVIRONMENT).strip().lower()
        self.tsa_url = (tsa_url if tsa_url is not None else settings.ANCHOR_TSA_URL or "").strip()
        self.ca_bundle_path = ca_bundle_path if ca_bundle_path is not None else settings.ANCHOR_TSA_CA_BUNDLE_PATH
        self.archived_ca_bundle_path = (
            archived_ca_bundle_path
            if archived_ca_bundle_path is not None
            else settings.ANCHOR_TSA_ARCHIVED_CA_BUNDLE_PATH
        )
        self._explicit_trusted_ca_pems = list(trusted_ca_pems or [])
        self._explicit_archived_ca_pems = list(archived_ca_pems or [])
        self.policy_oid = (policy_oid if policy_oid is not None else settings.ANCHOR_TSA_POLICY_OID) or None
        self.revocation_mode = revocation_mode or settings.ANCHOR_TSA_REVOCATION_MODE
        self.timeout_seconds = float(timeout_seconds or settings.ANCHOR_TSA_TIMEOUT_SECONDS)
        self.max_clock_skew_seconds = int(
            max_clock_skew_seconds if max_clock_skew_seconds is not None else settings.ANCHOR_TSA_MAX_CLOCK_SKEW_SECONDS
        )
        self.is_test_ca = is_test_ca
        self.allow_http_in_non_prod = allow_http_in_non_prod
        self.allow_private_in_test = allow_private_in_test
        self.dns_resolver = dns_resolver
        self._http_client_factory = http_client_factory
        self._username = username
        self._password = password
        self.network_policy = SafeNetworkPolicy(
            connect_timeout_seconds=min(3.0, self.timeout_seconds),
            read_timeout_seconds=self.timeout_seconds,
            max_response_bytes=262_144,
            follow_redirects=False,
            require_https=(self.environment == "production" or not self.allow_http_in_non_prod),
        )

    def _build_http_client(self) -> httpx.Client:
        if self._http_client_factory is not None:
            return self._http_client_factory()
        timeout = httpx.Timeout(
            connect=self.network_policy.connect_timeout_seconds,
            read=self.network_policy.read_timeout_seconds,
            write=self.network_policy.connect_timeout_seconds,
            pool=self.network_policy.connect_timeout_seconds,
        )
        auth = httpx.BasicAuth(self._username, self._password) if (self._username and self._password) else None
        return httpx.Client(timeout=timeout, follow_redirects=False, auth=auth)

    def _load_trusted_roots(self, include_archived: bool = True) -> list[x509.Certificate]:
        roots: list[x509.Certificate] = []
        active_check = not include_archived and not self.is_test_ca
        try:
            for pem in self._explicit_trusted_ca_pems:
                roots.extend(
                    validate_ca_bundle_pem_bytes(
                        pem,
                        source="trusted_ca_pems",
                        require_ca=True,
                        require_active_validity=active_check,
                    )
                )
            if self.ca_bundle_path and str(self.ca_bundle_path).strip():
                roots.extend(
                    validate_ca_bundle_file(
                        str(self.ca_bundle_path).strip(),
                        field_name="ANCHOR_TSA_CA_BUNDLE_PATH",
                        require_active_validity=active_check,
                    )
                )
            if include_archived:
                for pem in self._explicit_archived_ca_pems:
                    roots.extend(
                        validate_ca_bundle_pem_bytes(
                            pem,
                            source="archived_ca_pems",
                            require_ca=True,
                            require_active_validity=False,
                        )
                    )
                if self.archived_ca_bundle_path and str(self.archived_ca_bundle_path).strip():
                    roots.extend(
                        validate_ca_bundle_file(
                            str(self.archived_ca_bundle_path).strip(),
                            field_name="ANCHOR_TSA_ARCHIVED_CA_BUNDLE_PATH",
                            require_active_validity=False,
                        )
                    )
        except ValueError as exc:
            raise ProviderConfigurationError(str(exc)) from exc
        return roots

    def is_configured(self) -> bool:
        try:
            return bool(self.tsa_url and self._load_trusted_roots(include_archived=True))
        except ProviderConfigurationError:
            return False

    def capability_check(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider_name=self.provider_name,
            provider_type="trusted_timestamp",
            supports_trusted_timestamp=True,
            supports_immutable_storage=False,
            supports_transparency_log=False,
            supports_offline_verification=True,
            production_grade=(not self.is_test_ca and self.is_configured()),
            notes="RFC 3161 TSA timestamping; test CA bundles are never classified as production-grade.",
        )

    @staticmethod
    def build_timestamp_request(manifest_hash: str, policy_oid: Optional[str] = None) -> tuple[bytes, int]:
        if len(manifest_hash) != 64:
            raise ProviderConfigurationError("manifest_hash must be a 64-character SHA-256 hex digest.")
        try:
            digest_bytes = bytes.fromhex(manifest_hash)
        except ValueError as exc:
            raise ProviderConfigurationError("manifest_hash must be valid hexadecimal.") from exc

        nonce = (1 << 63) | secrets.randbits(63)
        req_dict: dict[str, Any] = {
            "version": 1,
            "message_imprint": tsp.MessageImprint(
                {
                    "hash_algorithm": algos.DigestAlgorithm({"algorithm": "sha256"}),
                    "hashed_message": digest_bytes,
                }
            ),
            "nonce": nonce,
            "cert_req": True,
        }
        if policy_oid:
            req_dict["req_policy"] = tsp.ObjectIdentifier(policy_oid)
        tsq_der = tsp.TimeStampReq(req_dict).dump()
        return tsq_der, nonce

    def _read_bounded_response(self, resp: httpx.Response) -> bytes:
        max_bytes = min(int(self.network_policy.max_response_bytes), HARD_MAX_RESPONSE_BYTES)
        return _read_bounded_stream(resp, max_bytes, "TSA")

    def _verify_token_internals(
        self,
        *,
        token_der: bytes,
        manifest_hash: str,
        expected_nonce: Optional[int],
        verify_live_clock_skew: bool,
        persisted_revocation: Optional[dict[str, Any]] = None,
        extra_chain_pem: Optional[str] = None,
        allow_live_revocation_fetch: bool = False,
    ) -> dict[str, Any]:
        # 1. Strict CMS ContentInfo & SignedData structural validation
        try:
            content_info = cms.ContentInfo.load(token_der)
            if len(content_info.dump()) != len(token_der):
                raise ProviderVerificationError("Trailing bytes detected after DER TimeStampToken.")
        except ProviderVerificationError:
            raise
        except Exception as exc:
            raise ProviderVerificationError("Malformed DER CMS TimeStampToken.") from exc

        if content_info["content_type"].dotted != OID_SIGNED_DATA:
            raise ProviderVerificationError("TimeStampToken ContentInfo is not SignedData.")

        signed_data = content_info["content"]
        encap = signed_data["encap_content_info"]
        if encap["content_type"].dotted != OID_TST_INFO or encap["content"].contents is None:
            raise ProviderVerificationError("SignedData encapsulated content is not TSTInfo.")
        tst_info_der = bytes(encap["content"].contents)

        signer_infos = signed_data["signer_infos"]
        if len(signer_infos) != 1:
            raise ProviderVerificationError(f"Expected exactly 1 CMS SignerInfo, found {len(signer_infos)}.")
        signer_info = signer_infos[0]

        # 2. CMS signed attributes MUST exist, have no duplicates, and bind contentType + messageDigest
        signed_attrs = signer_info["signed_attrs"]
        if signed_attrs is None or len(signed_attrs) == 0:
            raise ProviderVerificationError("CMS SignerInfo missing required signedAttrs.")

        digest_oid = signer_info["digest_algorithm"]["algorithm"].dotted
        if digest_oid not in _ALLOWED_CMS_DIGESTS:
            raise ProviderVerificationError(f"Disallowed CMS digest algorithm OID '{digest_oid}'.")
        py_digest_name, crypto_hash_alg = _ALLOWED_CMS_DIGESTS[digest_oid]

        seen_attr_oids: set[str] = set()
        attr_content_type: Optional[str] = None
        attr_message_digest: Optional[bytes] = None
        ess_v1_raw: Optional[bytes] = None
        ess_v2_raw: Optional[bytes] = None
        for attr in signed_attrs:
            oid = attr["type"].dotted
            if oid in seen_attr_oids:
                raise ProviderVerificationError(f"Ambiguous duplicate CMS signed attribute '{oid}'.")
            seen_attr_oids.add(oid)
            vals = attr["values"]
            if len(vals) != 1:
                raise ProviderVerificationError(f"CMS signed attribute '{oid}' must have exactly 1 value.")
            try:
                if oid == OID_ATTR_CONTENT_TYPE:
                    attr_content_type = vals[0].dotted
                elif oid == OID_ATTR_MESSAGE_DIGEST:
                    attr_message_digest = bytes(vals[0].native)
                elif oid == OID_ATTR_SIGNING_CERTIFICATE:
                    ess_v1_raw = vals[0].dump()
                elif oid == OID_ATTR_SIGNING_CERTIFICATE_V2:
                    ess_v2_raw = vals[0].dump()
            except Exception as exc:
                raise ProviderVerificationError(f"Malformed DER CMS signed attribute '{oid}'.") from exc

        if attr_content_type != OID_TST_INFO:
            raise ProviderVerificationError("CMS contentType attribute does not equal id-ct-TSTInfo.")
        expected_msg_digest = getattr(hashlib, py_digest_name)(tst_info_der).digest()
        if attr_message_digest is None or not hmac.compare_digest(attr_message_digest, expected_msg_digest):
            raise ProviderVerificationError("CMS messageDigest attribute does not match encapsulated TSTInfo.")

        if ess_v1_raw is not None and ess_v2_raw is not None:
            raise ProviderVerificationError(
                "CMS signedAttrs must not contain both signingCertificate and signingCertificateV2."
            )
        if ess_v1_raw is None and ess_v2_raw is None:
            raise ProviderVerificationError(
                "CMS signedAttrs missing required ESS signingCertificate or signingCertificateV2 attribute."
            )

        # 3. Extract embedded + persisted certificates and uniquely resolve TSA signer cert
        all_certs: list[x509.Certificate] = []
        seen_fps: set[str] = set()
        if signed_data["certificates"] is not None:
            for c_choice in signed_data["certificates"]:
                if c_choice.name == "certificate":
                    cert_obj = x509.load_der_x509_certificate(c_choice.chosen.dump())
                    fp = _cert_sha256(cert_obj)
                    if fp not in seen_fps:
                        seen_fps.add(fp)
                        all_certs.append(cert_obj)
        if extra_chain_pem:
            for cert_obj in _load_pem_certificates(extra_chain_pem.encode("utf-8")):
                fp = _cert_sha256(cert_obj)
                if fp not in seen_fps:
                    seen_fps.add(fp)
                    all_certs.append(cert_obj)

        leaf_cert = self._match_signer_certificate(signer_info["sid"], all_certs)

        # 4. Validate mandatory ESS signing-certificate binding and TSA leaf extensions
        if ess_v2_raw is not None:
            _verify_ess_signing_certificate(OID_ATTR_SIGNING_CERTIFICATE_V2, ess_v2_raw, leaf_cert)
        else:
            assert ess_v1_raw is not None
            _verify_ess_signing_certificate(OID_ATTR_SIGNING_CERTIFICATE, ess_v1_raw, leaf_cert)

        self._validate_tsa_leaf_extensions(leaf_cert)

        # 5. Cryptographically verify CMS signature over canonical DER SET OF signedAttrs BEFORE trusting TSTInfo
        raw_attrs_der = signed_attrs.dump()
        if not raw_attrs_der or raw_attrs_der[0] != 0xA0:
            raise ProviderVerificationError("Malformed CMS signedAttrs DER tag.")
        canonical_set_der = b"\x31" + raw_attrs_der[1:]
        sig_bytes = bytes(signer_info["signature"].native)
        sig_alg_oid = signer_info["signature_algorithm"]["algorithm"].dotted
        sig_params = signer_info["signature_algorithm"]["parameters"]
        try:
            _verify_signed_blob_with_cert(
                leaf_cert,
                sig_bytes,
                canonical_set_der,
                crypto_hash_alg,
                sig_alg_oid,
                sig_params=sig_params,
            )
        except InvalidSignature as exc:
            raise ProviderVerificationError("CMS TimeStampToken signature verification failed.") from exc

        # 6. NOW parse and verify TSTInfo fields strictly
        try:
            tst_info = tsp.TSTInfo.load(tst_info_der)
            if len(tst_info.dump()) != len(tst_info_der):
                raise ProviderVerificationError("Trailing bytes detected inside DER TSTInfo.")
        except ProviderVerificationError:
            raise
        except Exception as exc:
            raise ProviderVerificationError("Malformed DER TSTInfo payload.") from exc

        if tst_info["version"].native not in ("v1", 1):
            raise ProviderVerificationError(f"Unsupported TSTInfo version '{tst_info['version'].native}'.")

        raw_gen_time = tst_info["gen_time"].native
        if not isinstance(raw_gen_time, datetime):
            raise ProviderVerificationError("TSTInfo genTime is missing or invalid.")
        gen_time = _to_utc(raw_gen_time)

        now_utc = datetime.now(timezone.utc)
        if gen_time > now_utc + timedelta(seconds=self.max_clock_skew_seconds):
            raise ProviderVerificationError("TSTInfo genTime is unreasonably in the future.")
        if verify_live_clock_skew and abs((now_utc - gen_time).total_seconds()) > self.max_clock_skew_seconds:
            raise ProviderVerificationError("TSTInfo genTime exceeds configured clock-skew tolerance.")

        imprint = tst_info["message_imprint"]
        imprint_alg_oid = imprint["hash_algorithm"]["algorithm"].dotted
        if imprint_alg_oid != OID_SHA256:
            raise ProviderVerificationError(f"TSTInfo messageImprint must use SHA-256, got '{imprint_alg_oid}'.")
        expected_imprint = bytes.fromhex(manifest_hash)
        if not hmac.compare_digest(bytes(imprint["hashed_message"].native), expected_imprint):
            raise ProviderVerificationError("TSTInfo messageImprint does not match checkpoint manifest_hash.")

        token_nonce_raw = tst_info["nonce"].native
        if token_nonce_raw is None:
            raise ProviderVerificationError("TSTInfo nonce is missing.")
        token_nonce = int(token_nonce_raw)
        if expected_nonce is not None and token_nonce != int(expected_nonce):
            raise ProviderVerificationError("TSTInfo nonce mismatch (possible replay).")

        token_policy_oid = tst_info["policy"].dotted
        if self.policy_oid and token_policy_oid != self.policy_oid:
            raise ProviderVerificationError(
                f"TSTInfo policy OID '{token_policy_oid}' does not match expected '{self.policy_oid}'."
            )

        serial_number = str(tst_info["serial_number"].native)

        # 7. Validate X.509 chain up to trusted roots & certificate validity at genTime
        trusted_roots = self._load_trusted_roots(include_archived=not verify_live_clock_skew)
        if not trusted_roots:
            raise ProviderConfigurationError("No trusted TSA root CA certificates configured.")

        verified_chain = self._verify_chain_at_time(leaf_cert, all_certs, trusted_roots, gen_time)
        issuer_cert = verified_chain[1] if len(verified_chain) >= 2 else verified_chain[0]

        # 8. Separate revocation check (never silently treat missing revocation as verified)
        rev_verifier = RevocationVerifier(
            revocation_mode=self.revocation_mode,
            environment=self.environment,
            network_policy=self.network_policy,
            allow_http_in_non_prod=self.allow_http_in_non_prod,
            allow_private_in_test=self.allow_private_in_test,
            dns_resolver=self.dns_resolver,
            http_client_factory=self._build_http_client if allow_live_revocation_fetch else None,
        )
        rev_res = rev_verifier.check_revocation(
            leaf_cert=leaf_cert,
            issuer_cert=issuer_cert,
            evaluation_time=gen_time,
            persisted_evidence=persisted_revocation,
            allow_live_fetch=allow_live_revocation_fetch,
        )
        if not rev_res.satisfied:
            raise ProviderVerificationError(rev_res.reason)

        chain_pem = b"".join(c.public_bytes(serialization.Encoding.PEM) for c in verified_chain).decode("ascii")
        return {
            "gen_time": gen_time,
            "policy_oid": token_policy_oid,
            "serial_number": serial_number,
            "nonce": token_nonce,
            "cert_chain_fingerprints": [_cert_sha256(c) for c in verified_chain],
            "tsa_cert_chain_pem": chain_pem,
            "trusted_root_sha256": _cert_sha256(verified_chain[-1]),
            "revocation": rev_res,
        }

    @staticmethod
    def _match_signer_certificate(sid: cms.SignerIdentifier, certs: list[x509.Certificate]) -> x509.Certificate:
        matches: list[x509.Certificate] = []
        if sid.name == "issuer_and_serial_number":
            iasn = sid.chosen
            expected_serial = int(iasn["serial_number"].native)
            expected_issuer_der = iasn["issuer"].dump()
            for cert in certs:
                if cert.serial_number == expected_serial and cert.issuer.public_bytes() == expected_issuer_der:
                    matches.append(cert)
        elif sid.name == "subject_key_identifier":
            expected_ski = bytes(sid.chosen.native)
            for cert in certs:
                try:
                    ski_ext = cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_KEY_IDENTIFIER).value
                    if hmac.compare_digest(ski_ext.digest, expected_ski):
                        matches.append(cert)
                except x509.ExtensionNotFound:
                    continue
        else:
            raise ProviderVerificationError(f"Unsupported CMS SignerIdentifier '{sid.name}'.")

        if len(matches) != 1:
            raise ProviderVerificationError(
                f"Expected exactly 1 matching TSA signer certificate, found {len(matches)}."
            )
        return matches[0]

    @staticmethod
    def _validate_tsa_leaf_extensions(leaf_cert: x509.Certificate) -> None:
        try:
            bc = leaf_cert.extensions.get_extension_for_oid(ExtensionOID.BASIC_CONSTRAINTS).value
            if bc.ca:
                raise ProviderVerificationError("TSA signer certificate must not be a CA certificate.")
        except x509.ExtensionNotFound:
            pass

        try:
            ku = leaf_cert.extensions.get_extension_for_oid(ExtensionOID.KEY_USAGE).value
        except x509.ExtensionNotFound as exc:
            raise ProviderVerificationError("TSA signer certificate is missing KeyUsage extension.") from exc
        if not ku.digital_signature:
            raise ProviderVerificationError("TSA signer certificate KeyUsage does not permit digitalSignature.")

        try:
            eku_ext = leaf_cert.extensions.get_extension_for_oid(ExtensionOID.EXTENDED_KEY_USAGE)
        except x509.ExtensionNotFound as exc:
            raise ProviderVerificationError("TSA signer certificate is missing ExtendedKeyUsage.") from exc
        if not eku_ext.critical:
            raise ProviderVerificationError("TSA signer certificate ExtendedKeyUsage must be marked critical (RFC 3161).")
        if ExtendedKeyUsageOID.TIME_STAMPING not in eku_ext.value:
            raise ProviderVerificationError("TSA signer certificate lacks id-kp-timeStamping EKU.")

    @staticmethod
    def _verify_chain_at_time(
        leaf_cert: x509.Certificate,
        pool_certs: list[x509.Certificate],
        trusted_roots: list[x509.Certificate],
        eval_time: datetime,
    ) -> list[x509.Certificate]:
        root_fps = {_cert_sha256(r): r for r in trusted_roots}
        candidates = { _cert_sha256(c): c for c in (list(pool_certs) + list(trusted_roots)) }

        def _check_validity(c: x509.Certificate) -> None:
            if eval_time < _to_utc(c.not_valid_before_utc) or eval_time > _to_utc(c.not_valid_after_utc):
                raise ProviderVerificationError(
                    f"Certificate '{c.subject.rfc4514_string()}' is not valid at genTime {eval_time.isoformat()}."
                )

        def _check_ca_constraints(ca_cert: x509.Certificate, sub_ca_depth: int) -> None:
            try:
                bc = ca_cert.extensions.get_extension_for_oid(ExtensionOID.BASIC_CONSTRAINTS).value
                if not bc.ca:
                    raise ProviderVerificationError("Issuer certificate is not a CA.")
                if bc.path_length is not None and sub_ca_depth > bc.path_length:
                    raise ProviderVerificationError("Certificate chain exceeds CA pathLenConstraint.")
            except x509.ExtensionNotFound as exc:
                raise ProviderVerificationError("CA certificate is missing BasicConstraints.") from exc
            try:
                ku = ca_cert.extensions.get_extension_for_oid(ExtensionOID.KEY_USAGE).value
                if not ku.key_cert_sign:
                    raise ProviderVerificationError("CA certificate KeyUsage lacks keyCertSign.")
            except x509.ExtensionNotFound:
                pass

        _check_validity(leaf_cert)
        chain: list[x509.Certificate] = [leaf_cert]
        visited: set[str] = {_cert_sha256(leaf_cert)}

        curr = leaf_cert
        for depth in range(6):
            curr_fp = _cert_sha256(curr)
            if curr_fp in root_fps and len(chain) >= 2:
                return chain

            # Prefer matching trusted root directly as issuer
            next_issuer: Optional[x509.Certificate] = None
            for root in trusted_roots:
                if root.subject == curr.issuer:
                    try:
                        _verify_cert_signature_by_issuer(curr, root)
                        _check_validity(root)
                        _check_ca_constraints(root, depth)
                        next_issuer = root
                        break
                    except ProviderVerificationError:
                        continue
            if next_issuer is not None:
                chain.append(next_issuer)
                return chain

            # Otherwise look for intermediate CA in pool
            for cand_fp, cand in candidates.items():
                if cand_fp in visited:
                    continue
                if cand.subject == curr.issuer:
                    try:
                        _verify_cert_signature_by_issuer(curr, cand)
                        _check_validity(cand)
                        _check_ca_constraints(cand, depth)
                        next_issuer = cand
                        break
                    except ProviderVerificationError:
                        continue
            if next_issuer is None:
                raise ProviderVerificationError(
                    f"Unable to build trusted X.509 chain for '{leaf_cert.subject.rfc4514_string()}'."
                )
            visited.add(_cert_sha256(next_issuer))
            chain.append(next_issuer)
            curr = next_issuer

        raise ProviderVerificationError("TSA certificate chain exceeded maximum depth.")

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
        if not self.tsa_url:
            raise ProviderConfigurationError("ANCHOR_TSA_URL is not configured.")
        if not self._load_trusted_roots(include_archived=False):
            raise ProviderConfigurationError("Trusted TSA CA bundle is not configured.")

        safe_url = validate_external_provider_url(
            self.tsa_url,
            environment=self.environment,
            allow_http_in_non_prod=self.allow_http_in_non_prod,
            allow_private_in_test=self.allow_private_in_test,
            resolver=self.dns_resolver,
        )

        tsq_der, req_nonce = self.build_timestamp_request(manifest_hash, policy_oid=self.policy_oid)
        headers = {
            "Content-Type": "application/timestamp-query",
            "Accept": "application/timestamp-reply",
        }

        client = self._build_http_client()
        try:
            with client.stream("POST", safe_url, content=tsq_der, headers=headers) as resp:
                if 300 <= resp.status_code < 400 or resp.is_redirect:
                    raise ProviderSecurityError("TSA HTTP redirects are prohibited.")
                if resp.status_code in (429, 500, 502, 503, 504):
                    raise ProviderTransientError(f"TSA endpoint returned transient HTTP {resp.status_code}.")
                if resp.status_code != 200:
                    raise ProviderVerificationError(f"TSA endpoint rejected request with HTTP {resp.status_code}.")
                ctype = (resp.headers.get("content-type") or "").lower()
                if ctype and "timestamp-reply" not in ctype and "octet-stream" not in ctype:
                    raise ProviderVerificationError(f"Unexpected TSA Content-Type '{ctype}'.")
                raw_resp = self._read_bounded_response(resp)
        except (ProviderSecurityError, ProviderTransientError, ProviderVerificationError):
            raise
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise ProviderTransientError(f"TSA network failure ({type(exc).__name__}).") from exc
        finally:
            client.close()

        try:
            ts_resp = tsp.TimeStampResp.load(raw_resp)
            if len(ts_resp.dump()) != len(raw_resp):
                raise ProviderVerificationError("Trailing bytes detected in DER TimeStampResp.")
        except ProviderVerificationError:
            raise
        except Exception as exc:
            raise ProviderVerificationError("Malformed DER TimeStampResp from TSA.") from exc

        pki_status = ts_resp["status"]["status"].native
        if pki_status not in ("granted", "granted_with_mods", 0, 1):
            raise ProviderVerificationError(f"TSA rejected timestamp request (PKIStatus={pki_status}).")

        ts_token = ts_resp["time_stamp_token"]
        if ts_token is None or ts_token.contents is None:
            raise ProviderVerificationError("TSA TimeStampResp missing timeStampToken.")
        token_der = ts_token.dump()

        verified_meta = self._verify_token_internals(
            token_der=token_der,
            manifest_hash=manifest_hash,
            expected_nonce=req_nonce,
            verify_live_clock_skew=True,
            persisted_revocation=None,
            allow_live_revocation_fetch=True,
        )

        rev: RevocationResult = verified_meta["revocation"]
        proof_rfc3161: dict[str, Any] = {
            "tsp_token_b64": base64.b64encode(token_der).decode("ascii"),
            "gen_time": verified_meta["gen_time"].isoformat(),
            "policy_oid": verified_meta["policy_oid"],
            "serial_number": verified_meta["serial_number"],
            "nonce": verified_meta["nonce"],
            "cert_chain_fingerprints": verified_meta["cert_chain_fingerprints"],
            "tsa_cert_chain_pem": verified_meta["tsa_cert_chain_pem"],
            "trusted_root_sha256": verified_meta["trusted_root_sha256"],
            "revocation_evidence": rev.to_evidence_dict(),
        }

        return AnchorEvidence(
            provider_name=self.provider_name,
            provider_type="trusted_timestamp",
            manifest_hash=manifest_hash,
            anchor_uri=safe_url,
            anchored_at=verified_meta["gen_time"],
            proof_payload={"rfc3161": proof_rfc3161},
            production_grade=(not self.is_test_ca),
        )

    def verify(
        self,
        *,
        scope_type: str,
        scope_id: str,
        manifest_hash: str,
        anchor_uri: Optional[str],
        anchor_proof: Optional[dict[str, Any]],
    ) -> ExternalVerifyResult:
        if not isinstance(anchor_proof, dict) or not isinstance(anchor_proof.get("rfc3161"), dict):
            return ExternalVerifyResult(
                verified=False,
                provider_name=self.provider_name,
                provider_type="trusted_timestamp",
                production_grade=False,
                reason="Missing rfc3161 timestamp proof payload.",
            )

        rproof = anchor_proof["rfc3161"]
        token_b64 = rproof.get("tsp_token_b64")
        if not isinstance(token_b64, str) or not token_b64:
            return ExternalVerifyResult(
                verified=False,
                provider_name=self.provider_name,
                provider_type="trusted_timestamp",
                production_grade=False,
                reason="Missing tsp_token_b64 in rfc3161 proof payload.",
            )

        try:
            token_der = base64.b64decode(token_b64, validate=True)
        except Exception:
            return ExternalVerifyResult(
                verified=False,
                provider_name=self.provider_name,
                provider_type="trusted_timestamp",
                production_grade=False,
                reason="Invalid base64 encoding in tsp_token_b64.",
            )

        expected_nonce = rproof.get("nonce")
        persisted_rev = rproof.get("revocation_evidence")
        extra_pem = rproof.get("tsa_cert_chain_pem")

        try:
            verified_meta = self._verify_token_internals(
                token_der=token_der,
                manifest_hash=manifest_hash,
                expected_nonce=int(expected_nonce) if expected_nonce is not None else None,
                verify_live_clock_skew=False,
                persisted_revocation=persisted_rev if isinstance(persisted_rev, dict) else None,
                extra_chain_pem=extra_pem if isinstance(extra_pem, str) else None,
                allow_live_revocation_fetch=False,
            )
        except (ProviderVerificationError, ProviderConfigurationError, ProviderSecurityError) as exc:
            return ExternalVerifyResult(
                verified=False,
                provider_name=self.provider_name,
                provider_type="trusted_timestamp",
                production_grade=False,
                offline_verifiable=True,
                reason=str(exc),
            )

        rev: RevocationResult = verified_meta["revocation"]
        return ExternalVerifyResult(
            verified=True,
            provider_name=self.provider_name,
            provider_type="trusted_timestamp",
            production_grade=(not self.is_test_ca),
            trusted_timestamp_verified=True,
            immutable_storage_verified=False,
            offline_verifiable=True,
            verified_at=verified_meta["gen_time"],
            reason="RFC 3161 CMS signature, messageImprint, certificate chain, and revocation evidence verified.",
            metadata={
                "gen_time": verified_meta["gen_time"].isoformat(),
                "policy_oid": verified_meta["policy_oid"],
                "serial_number": verified_meta["serial_number"],
                "cert_chain_fingerprints": verified_meta["cert_chain_fingerprints"],
                "revocation_checked": rev.checked,
                "revocation_status": rev.status,
                "revocation_method": rev.method,
            },
        )
