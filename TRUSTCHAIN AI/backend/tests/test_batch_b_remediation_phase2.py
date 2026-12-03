"""
Batch B Security Remediation Regression Tests (Phase 2).

Covers independent security audit findings:
  - H2: OCSP CertID issuer binding (issuer_name_hash / issuer_key_hash) and
        delegated OCSP responder certificate validation (BasicConstraints ca=False,
        id-kp-OCSPSigning EKU, validity window, unambiguous responderId selection).
  - H3: CRL Distribution Point bounded streaming (262,144 byte cap), explicit
        stream & HTTP client cleanup, SSRF & redirect protection, and transient vs
        verification error classification.
  - H4: Mandatory RFC 3161 / RFC 5816 ESS signingCertificate / signingCertificateV2
        signed-attribute validation (XOR presence, certHash, optional issuerSerial,
        digest policy, RSA & ECDSA signature binding).
  - L2: WORM 412 conflict recovery and independent verify() enforcing
        signing_key_id matching and malformed key ID rejection.
"""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from typing import Any, Callable, Optional

from asn1crypto import algos, cms, core, tsp, x509 as asn1_x509
from botocore.exceptions import ClientError
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.x509 import ocsp as crypto_ocsp
from cryptography.x509.oid import ExtendedKeyUsageOID, ExtensionOID, NameOID
import httpx
import pytest

from app.services.anchoring import (
    AWSS3WormProvider,
    ProviderSecurityError,
    ProviderTransientError,
    ProviderVerificationError,
    RFC3161TSAProvider,
    build_canonical_manifest,
)
from app.services.anchoring.tsa_provider import (
    HARD_MAX_RESPONSE_BYTES,
    OID_ATTR_SIGNING_CERTIFICATE,
    OID_ATTR_SIGNING_CERTIFICATE_V2,
    OID_SHA256,
    _ESSCertID,
    _ESSCertIDSequence,
    _ESSCertIDv2,
    _ESSCertIDv2Sequence,
    _ESSIssuerSerial,
    _SigningCertificate,
    _SigningCertificateV2,
    _read_bounded_stream,
)

OID_TSA_POLICY_DEFAULT = "1.3.6.1.4.1.99999.1.1"
OID_TSA_URL = "https://tsa.example.org/tsr"
OID_CRL_URL = "https://crl.example.org/tsa.crl"
_PUBLIC_DNS = lambda host, port: ["93.184.216.34"]

_TEST_AK = "AKIAIOSFODNN7WORMEXAMPLE"
_TEST_SK = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYWORMEXAMPLEKEY"
_TEST_BUCKET = "trustchain-worm-audit-bucket"


# ---------------------------------------------------------------------------
# Shared PKI / CMS / OCSP / CRL / S3 helpers
# ---------------------------------------------------------------------------


def _generate_pki(
    *,
    ca_cn: str = "TrustChain BatchB Root CA",
    tsa_cn: str = "TrustChain BatchB TSA",
    crl_url: Optional[str] = OID_CRL_URL,
    tsa_use_ec: bool = False,
):
    now = datetime.now(timezone.utc)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, ca_cn)])
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=30))
        .not_valid_after(now + timedelta(days=365))
        .add_extension(x509.BasicConstraints(ca=True, path_length=1), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .sign(ca_key, hashes.SHA256())
    )

    tsa_key = (
        ec.generate_private_key(ec.SECP256R1())
        if tsa_use_ec
        else rsa.generate_private_key(public_exponent=65537, key_size=2048)
    )
    tsa_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, tsa_cn)])
    builder = (
        x509.CertificateBuilder()
        .subject_name(tsa_name)
        .issuer_name(ca_name)
        .public_key(tsa_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=10))
        .not_valid_after(now + timedelta(days=180))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.TIME_STAMPING]),
            critical=True,
        )
    )
    if crl_url:
        dp = x509.DistributionPoint(
            full_name=[x509.UniformResourceIdentifier(crl_url)],
            relative_name=None,
            reasons=None,
            crl_issuer=None,
        )
        builder = builder.add_extension(x509.CRLDistributionPoints([dp]), critical=False)
    tsa_cert = builder.sign(ca_key, hashes.SHA256())
    return ca_key, ca_cert, tsa_key, tsa_cert


def _build_valid_crl(ca_key, ca_cert: x509.Certificate, *, revoked_serial: Optional[int] = None) -> bytes:
    now = datetime.now(timezone.utc)
    builder = (
        x509.CertificateRevocationListBuilder()
        .issuer_name(ca_cert.subject)
        .last_update(now - timedelta(hours=1))
        .next_update(now + timedelta(days=7))
    )
    if revoked_serial is not None:
        builder = builder.add_revoked_certificate(
            x509.RevokedCertificateBuilder()
            .serial_number(revoked_serial)
            .revocation_date(now - timedelta(minutes=30))
            .build()
        )
    return builder.sign(ca_key, hashes.SHA256()).public_bytes(serialization.Encoding.DER)


def _build_delegated_ocsp_responder(
    ca_key,
    ca_cert: x509.Certificate,
    *,
    cn: str = "TrustChain Delegated OCSP Responder",
    is_ca: bool = False,
    include_bc: bool = True,
    include_eku: bool = True,
    eku_oids: Optional[list[x509.ObjectIdentifier]] = None,
    not_before: Optional[datetime] = None,
    not_after: Optional[datetime] = None,
):
    now = datetime.now(timezone.utc)
    resp_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    resp_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    builder = (
        x509.CertificateBuilder()
        .subject_name(resp_name)
        .issuer_name(ca_cert.subject)
        .public_key(resp_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(not_before or (now - timedelta(days=10)))
        .not_valid_after(not_after or (now + timedelta(days=90)))
    )
    if include_bc:
        builder = builder.add_extension(
            x509.BasicConstraints(ca=is_ca, path_length=0 if is_ca else None),
            critical=True,
        )
    if include_eku:
        builder = builder.add_extension(
            x509.ExtendedKeyUsage(eku_oids if eku_oids is not None else [ExtendedKeyUsageOID.OCSP_SIGNING]),
            critical=False,
        )
    resp_cert = builder.sign(ca_key, hashes.SHA256())
    return resp_key, resp_cert


def _build_ocsp_der(
    *,
    cert: x509.Certificate,
    cert_id_issuer: x509.Certificate,
    responder_cert: x509.Certificate,
    responder_key,
    cert_status: crypto_ocsp.OCSPCertStatus = crypto_ocsp.OCSPCertStatus.GOOD,
    cert_id_hash_alg: hashes.HashAlgorithm = hashes.SHA256(),
    encoding: crypto_ocsp.OCSPResponderEncoding = crypto_ocsp.OCSPResponderEncoding.HASH,
    embed_certs: Optional[list[x509.Certificate]] = None,
    corrupt_sig: bool = False,
) -> bytes:
    now = datetime.now(timezone.utc)
    rev_time = now - timedelta(hours=1) if cert_status == crypto_ocsp.OCSPCertStatus.REVOKED else None
    rev_reason = x509.ReasonFlags.key_compromise if cert_status == crypto_ocsp.OCSPCertStatus.REVOKED else None
    builder = crypto_ocsp.OCSPResponseBuilder().add_response(
        cert=cert,
        issuer=cert_id_issuer,
        algorithm=cert_id_hash_alg,
        cert_status=cert_status,
        this_update=now - timedelta(minutes=10),
        next_update=now + timedelta(days=2),
        revocation_time=rev_time,
        revocation_reason=rev_reason,
    )
    builder = builder.responder_id(encoding=encoding, responder_cert=responder_cert)
    if embed_certs is not None:
        builder = builder.certificates(embed_certs)
    resp = builder.sign(responder_key, hashes.SHA256())
    der = resp.public_bytes(serialization.Encoding.DER)
    if not corrupt_sig:
        return der

    # Flip one bit in ASN.1 BasicOCSPResponse signature BIT STRING (last few bytes).
    mutated = bytearray(der)
    mutated[-8] ^= 0xFF
    return bytes(mutated)


def _ess_v2_der_for_cert(
    cert: x509.Certificate,
    *,
    hash_oid: Optional[str] = None,
    include_issuer_serial: bool = True,
    override_cert_hash: Optional[bytes] = None,
    override_serial: Optional[int] = None,
    override_issuer_cert: Optional[x509.Certificate] = None,
) -> bytes:
    cert_der = cert.public_bytes(serialization.Encoding.DER)
    if override_cert_hash is not None:
        cert_hash = override_cert_hash
    elif hash_oid == "2.16.840.1.101.3.4.2.2":  # sha384
        cert_hash = hashlib.sha384(cert_der).digest()
    elif hash_oid == "2.16.840.1.101.3.4.2.3":  # sha512
        cert_hash = hashlib.sha512(cert_der).digest()
    elif hash_oid == "1.3.14.3.2.26":  # sha1
        cert_hash = hashlib.sha1(cert_der).digest()
    else:
        cert_hash = hashlib.sha256(cert_der).digest()

    entry: dict[str, Any] = {"cert_hash": cert_hash}
    if hash_oid is not None:
        entry["hash_algorithm"] = algos.DigestAlgorithm({"algorithm": hash_oid})
    if include_issuer_serial:
        iss_cert = override_issuer_cert or cert
        asn1_iss = asn1_x509.Certificate.load(iss_cert.public_bytes(serialization.Encoding.DER))
        entry["issuer_serial"] = _ESSIssuerSerial(
            {
                "issuer": [asn1_x509.GeneralName({"directory_name": asn1_iss.issuer})],
                "serial_number": override_serial if override_serial is not None else cert.serial_number,
            }
        )
    return _SigningCertificateV2({"certs": _ESSCertIDv2Sequence([_ESSCertIDv2(entry)])}).dump()


def _ess_v1_der_for_cert(
    cert: x509.Certificate,
    *,
    include_issuer_serial: bool = True,
    override_cert_hash: Optional[bytes] = None,
) -> bytes:
    cert_der = cert.public_bytes(serialization.Encoding.DER)
    cert_hash = override_cert_hash if override_cert_hash is not None else hashlib.sha1(cert_der).digest()
    entry: dict[str, Any] = {"cert_hash": cert_hash}
    if include_issuer_serial:
        asn1_cert = asn1_x509.Certificate.load(cert_der)
        entry["issuer_serial"] = _ESSIssuerSerial(
            {
                "issuer": [asn1_x509.GeneralName({"directory_name": asn1_cert.issuer})],
                "serial_number": cert.serial_number,
            }
        )
    return _SigningCertificate({"certs": _ESSCertIDSequence([_ESSCertID(entry)])}).dump()


class _RawSetOfAny(core.SetOf):
    _child_spec = core.Any


class _RawCMSAttribute(core.Sequence):
    _fields = [
        ("type", core.ObjectIdentifier),
        ("values", _RawSetOfAny),
    ]


def _build_token_and_tsr(
    *,
    manifest_hash: str,
    nonce: int,
    tsa_key,
    tsa_cert: x509.Certificate,
    ca_cert: x509.Certificate,
    ess_attrs: Optional[list[tuple[str, list[bytes]]]] = None,
    default_ess_v2: bool = True,
    use_ecdsa: bool = False,
    corrupt_cms_sig: bool = False,
) -> tuple[bytes, bytes]:
    """Builds (tsr_der, token_der) cleanly for both anchor() and verify()."""
    gen_time = datetime.now(timezone.utc)
    tst_info = tsp.TSTInfo(
        {
            "version": 1,
            "policy": tsp.ObjectIdentifier(OID_TSA_POLICY_DEFAULT),
            "message_imprint": tsp.MessageImprint(
                {
                    "hash_algorithm": algos.DigestAlgorithm({"algorithm": "sha256"}),
                    "hashed_message": bytes.fromhex(manifest_hash),
                }
            ),
            "serial_number": 123456789,
            "gen_time": gen_time,
            "nonce": nonce,
        }
    )
    msg_digest = hashlib.sha256(tst_info.dump()).digest()

    attr_objs = [
        cms.CMSAttribute({"type": "content_type", "values": [cms.ContentType("1.2.840.113549.1.9.16.1.4")]}),
        cms.CMSAttribute({"type": "message_digest", "values": [cms.OctetString(msg_digest)]}),
    ]
    if ess_attrs is not None:
        for oid, val_ders in ess_attrs:
            attr_objs.append(
                cms.CMSAttribute.load(
                    _RawCMSAttribute(
                        {
                            "type": oid,
                            "values": [core.Any.load(v) for v in val_ders],
                        }
                    ).dump()
                )
            )
    elif default_ess_v2:
        attr_objs.append(
            cms.CMSAttribute.load(
                _RawCMSAttribute(
                    {
                        "type": OID_ATTR_SIGNING_CERTIFICATE_V2,
                        "values": [core.Any.load(_ess_v2_der_for_cert(tsa_cert))],
                    }
                ).dump()
            )
        )

    signed_attrs = cms.CMSAttributes(attr_objs)
    raw_attrs_der = signed_attrs.dump()
    if use_ecdsa:
        sig_bytes = tsa_key.sign(raw_attrs_der, ec.ECDSA(hashes.SHA256()))
        sig_alg = algos.SignedDigestAlgorithm({"algorithm": "sha256_ecdsa"})
    else:
        sig_bytes = tsa_key.sign(raw_attrs_der, padding.PKCS1v15(), hashes.SHA256())
        sig_alg = algos.SignedDigestAlgorithm({"algorithm": "sha256_rsa"})

    if corrupt_cms_sig:
        sig_bytes = bytes([sig_bytes[0] ^ 0xFF]) + sig_bytes[1:]

    asn1_tsa = asn1_x509.Certificate.load(tsa_cert.public_bytes(serialization.Encoding.DER))
    asn1_ca = asn1_x509.Certificate.load(ca_cert.public_bytes(serialization.Encoding.DER))
    signer_info = cms.SignerInfo(
        {
            "version": 1,
            "sid": cms.SignerIdentifier(
                {
                    "issuer_and_serial_number": cms.IssuerAndSerialNumber(
                        {"issuer": asn1_tsa.issuer, "serial_number": tsa_cert.serial_number}
                    )
                }
            ),
            "digest_algorithm": algos.DigestAlgorithm({"algorithm": "sha256"}),
            "signed_attrs": signed_attrs,
            "signature_algorithm": sig_alg,
            "signature": sig_bytes,
        }
    )
    signed_data = cms.SignedData(
        {
            "version": 3,
            "digest_algorithms": [algos.DigestAlgorithm({"algorithm": "sha256"})],
            "encap_content_info": cms.EncapsulatedContentInfo(
                {"content_type": "1.2.840.113549.1.9.16.1.4", "content": tst_info}
            ),
            "certificates": [
                cms.CertificateChoices({"certificate": asn1_tsa}),
                cms.CertificateChoices({"certificate": asn1_ca}),
            ],
            "signer_infos": [signer_info],
        }
    )
    token_info = cms.ContentInfo({"content_type": "signed_data", "content": signed_data})
    ts_resp = tsp.TimeStampResp({"status": {"status": "granted"}, "time_stamp_token": token_info})
    return ts_resp.dump(), token_info.dump()


def _verify_token_with_ocsp(
    ca_cert: x509.Certificate,
    tsa_cert: x509.Certificate,
    token_der: bytes,
    ocsp_der: bytes,
    manifest_hash: str,
    nonce: int,
):
    provider = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[ca_cert.public_bytes(serialization.Encoding.PEM)],
        revocation_mode="snapshot_or_crl",
        is_test_ca=True,
        dns_resolver=_PUBLIC_DNS,
    )
    return provider.verify(
        scope_type="organization",
        scope_id="ORG-BATCHB",
        manifest_hash=manifest_hash,
        anchor_uri=OID_TSA_URL,
        anchor_proof={
            "rfc3161": {
                "tsp_token_b64": base64.b64encode(token_der).decode("ascii"),
                "nonce": nonce,
                "revocation_evidence": {
                    "method": "ocsp_snapshot",
                    "snapshot_b64": base64.b64encode(ocsp_der).decode("ascii"),
                },
            }
        },
    )


def _verify_token_with_crl(
    ca_cert: x509.Certificate,
    crl_der: bytes,
    token_der: bytes,
    manifest_hash: str,
    nonce: int,
):
    provider = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[ca_cert.public_bytes(serialization.Encoding.PEM)],
        revocation_mode="snapshot_or_crl",
        is_test_ca=True,
        dns_resolver=_PUBLIC_DNS,
    )
    return provider.verify(
        scope_type="organization",
        scope_id="ORG-BATCHB",
        manifest_hash=manifest_hash,
        anchor_uri=OID_TSA_URL,
        anchor_proof={
            "rfc3161": {
                "tsp_token_b64": base64.b64encode(token_der).decode("ascii"),
                "nonce": nonce,
                "revocation_evidence": {
                    "method": "crl_snapshot",
                    "snapshot_b64": base64.b64encode(crl_der).decode("ascii"),
                },
            }
        },
    )


# ===========================================================================
# H2 — OCSP Issuer Binding & Delegated Responder Validation (11 cases)
# ===========================================================================


@pytest.mark.parametrize(
    "encoding",
    [crypto_ocsp.OCSPResponderEncoding.HASH, crypto_ocsp.OCSPResponderEncoding.NAME],
)
def test_h2_01_valid_good_delegated_ocsp_verified(encoding):
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    resp_key, resp_cert = _build_delegated_ocsp_responder(ca_key, ca_cert)
    mhash = hashlib.sha256(b"h2-good").hexdigest()
    nonce = 1001
    _, token_der = _build_token_and_tsr(
        manifest_hash=mhash, nonce=nonce, tsa_key=tsa_key, tsa_cert=tsa_cert, ca_cert=ca_cert
    )
    ocsp_der = _build_ocsp_der(
        cert=tsa_cert,
        cert_id_issuer=ca_cert,
        responder_cert=resp_cert,
        responder_key=resp_key,
        cert_status=crypto_ocsp.OCSPCertStatus.GOOD,
        encoding=encoding,
        embed_certs=[resp_cert],
    )
    res = _verify_token_with_ocsp(ca_cert, tsa_cert, token_der, ocsp_der, mhash, nonce)
    assert res.verified is True
    assert res.metadata["revocation_status"] == "verified_not_revoked"
    assert res.metadata["revocation_method"] == "ocsp_snapshot"


def test_h2_02_revoked_ocsp_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    resp_key, resp_cert = _build_delegated_ocsp_responder(ca_key, ca_cert)
    mhash = hashlib.sha256(b"h2-revoked").hexdigest()
    _, token_der = _build_token_and_tsr(
        manifest_hash=mhash, nonce=1002, tsa_key=tsa_key, tsa_cert=tsa_cert, ca_cert=ca_cert
    )
    ocsp_der = _build_ocsp_der(
        cert=tsa_cert,
        cert_id_issuer=ca_cert,
        responder_cert=resp_cert,
        responder_key=resp_key,
        cert_status=crypto_ocsp.OCSPCertStatus.REVOKED,
        embed_certs=[resp_cert],
    )
    res = _verify_token_with_ocsp(ca_cert, tsa_cert, token_der, ocsp_der, mhash, 1002)
    assert res.verified is False
    assert "REVOKED" in res.reason


def test_h2_03_unknown_ocsp_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    resp_key, resp_cert = _build_delegated_ocsp_responder(ca_key, ca_cert)
    mhash = hashlib.sha256(b"h2-unknown").hexdigest()
    _, token_der = _build_token_and_tsr(
        manifest_hash=mhash, nonce=1003, tsa_key=tsa_key, tsa_cert=tsa_cert, ca_cert=ca_cert
    )
    ocsp_der = _build_ocsp_der(
        cert=tsa_cert,
        cert_id_issuer=ca_cert,
        responder_cert=resp_cert,
        responder_key=resp_key,
        cert_status=crypto_ocsp.OCSPCertStatus.UNKNOWN,
        embed_certs=[resp_cert],
    )
    res = _verify_token_with_ocsp(ca_cert, tsa_cert, token_der, ocsp_der, mhash, 1003)
    assert res.verified is False
    assert "UNKNOWN" in res.reason


def test_h2_04_wrong_issuer_name_hash_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    now = datetime.now(timezone.utc)
    # Same CA key, different subject DN + leaf clone with that wrong issuer DN
    # so cryptography's OCSPResponseBuilder computes mismatched issuerNameHash
    # while keeping identical issuerKeyHash and TSA serialNumber.
    wrong_dn_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Different Issuer DN")])
    wrong_dn_issuer = (
        x509.CertificateBuilder()
        .subject_name(wrong_dn_name)
        .issuer_name(wrong_dn_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=5))
        .not_valid_after(now + timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=True, path_length=1), critical=True)
        .sign(ca_key, hashes.SHA256())
    )
    wrong_issuer_leaf = (
        x509.CertificateBuilder()
        .subject_name(tsa_cert.subject)
        .issuer_name(wrong_dn_name)
        .public_key(tsa_cert.public_key())
        .serial_number(tsa_cert.serial_number)
        .not_valid_before(now - timedelta(days=5))
        .not_valid_after(now + timedelta(days=30))
        .sign(ca_key, hashes.SHA256())
    )
    mhash = hashlib.sha256(b"h2-namehash").hexdigest()
    _, token_der = _build_token_and_tsr(
        manifest_hash=mhash, nonce=1004, tsa_key=tsa_key, tsa_cert=tsa_cert, ca_cert=ca_cert
    )
    ocsp_der = _build_ocsp_der(
        cert=wrong_issuer_leaf,
        cert_id_issuer=wrong_dn_issuer,
        responder_cert=ca_cert,
        responder_key=ca_key,
        cert_status=crypto_ocsp.OCSPCertStatus.GOOD,
    )
    res = _verify_token_with_ocsp(ca_cert, tsa_cert, token_der, ocsp_der, mhash, 1004)
    assert res.verified is False
    assert "issuerNameHash" in res.reason


def test_h2_05_wrong_issuer_key_hash_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(timezone.utc)
    # Identical subject DN to ca_cert, DIFFERENT public key -> issuer_key_hash mismatch.
    wrong_key_issuer = (
        x509.CertificateBuilder()
        .subject_name(ca_cert.subject)
        .issuer_name(ca_cert.subject)
        .public_key(other_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=5))
        .not_valid_after(now + timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=True, path_length=1), critical=True)
        .sign(other_key, hashes.SHA256())
    )
    mhash = hashlib.sha256(b"h2-keyhash").hexdigest()
    _, token_der = _build_token_and_tsr(
        manifest_hash=mhash, nonce=1005, tsa_key=tsa_key, tsa_cert=tsa_cert, ca_cert=ca_cert
    )
    ocsp_der = _build_ocsp_der(
        cert=tsa_cert,
        cert_id_issuer=wrong_key_issuer,
        responder_cert=ca_cert,
        responder_key=ca_key,
        cert_status=crypto_ocsp.OCSPCertStatus.GOOD,
    )
    res = _verify_token_with_ocsp(ca_cert, tsa_cert, token_der, ocsp_der, mhash, 1005)
    assert res.verified is False
    assert "issuerKeyHash" in res.reason


def test_h2_06_expired_delegated_responder_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    now = datetime.now(timezone.utc)
    resp_key, resp_cert = _build_delegated_ocsp_responder(
        ca_key,
        ca_cert,
        not_before=now - timedelta(days=60),
        not_after=now - timedelta(minutes=5),
    )
    mhash = hashlib.sha256(b"h2-expired-resp").hexdigest()
    _, token_der = _build_token_and_tsr(
        manifest_hash=mhash, nonce=1006, tsa_key=tsa_key, tsa_cert=tsa_cert, ca_cert=ca_cert
    )
    ocsp_der = _build_ocsp_der(
        cert=tsa_cert,
        cert_id_issuer=ca_cert,
        responder_cert=resp_cert,
        responder_key=resp_key,
        embed_certs=[resp_cert],
    )
    res = _verify_token_with_ocsp(ca_cert, tsa_cert, token_der, ocsp_der, mhash, 1006)
    assert res.verified is False
    assert "expired or not yet valid" in res.reason


def test_h2_07_not_yet_valid_delegated_responder_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    now = datetime.now(timezone.utc)
    resp_key, resp_cert = _build_delegated_ocsp_responder(
        ca_key,
        ca_cert,
        not_before=now + timedelta(days=2),
        not_after=now + timedelta(days=30),
    )
    mhash = hashlib.sha256(b"h2-future-resp").hexdigest()
    _, token_der = _build_token_and_tsr(
        manifest_hash=mhash, nonce=1007, tsa_key=tsa_key, tsa_cert=tsa_cert, ca_cert=ca_cert
    )
    ocsp_der = _build_ocsp_der(
        cert=tsa_cert,
        cert_id_issuer=ca_cert,
        responder_cert=resp_cert,
        responder_key=resp_key,
        embed_certs=[resp_cert],
    )
    res = _verify_token_with_ocsp(ca_cert, tsa_cert, token_der, ocsp_der, mhash, 1007)
    assert res.verified is False
    assert "expired or not yet valid" in res.reason


def test_h2_08_delegated_responder_ca_true_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    resp_key, resp_cert = _build_delegated_ocsp_responder(ca_key, ca_cert, is_ca=True)
    mhash = hashlib.sha256(b"h2-ca-true").hexdigest()
    _, token_der = _build_token_and_tsr(
        manifest_hash=mhash, nonce=1008, tsa_key=tsa_key, tsa_cert=tsa_cert, ca_cert=ca_cert
    )
    ocsp_der = _build_ocsp_der(
        cert=tsa_cert,
        cert_id_issuer=ca_cert,
        responder_cert=resp_cert,
        responder_key=resp_key,
        embed_certs=[resp_cert],
    )
    res = _verify_token_with_ocsp(ca_cert, tsa_cert, token_der, ocsp_der, mhash, 1008)
    assert res.verified is False
    assert "ca=False" in res.reason


@pytest.mark.parametrize(
    "include_eku,eku_oids,expected_msg",
    [
        (False, None, "ExtendedKeyUsage"),
        (True, [ExtendedKeyUsageOID.TIME_STAMPING], "OCSPSigning"),
    ],
)
def test_h2_09_delegated_responder_missing_or_wrong_eku_rejected(include_eku, eku_oids, expected_msg):
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    resp_key, resp_cert = _build_delegated_ocsp_responder(
        ca_key,
        ca_cert,
        include_eku=include_eku,
        eku_oids=eku_oids,
    )
    mhash = hashlib.sha256(b"h2-eku").hexdigest()
    _, token_der = _build_token_and_tsr(
        manifest_hash=mhash, nonce=1009, tsa_key=tsa_key, tsa_cert=tsa_cert, ca_cert=ca_cert
    )
    ocsp_der = _build_ocsp_der(
        cert=tsa_cert,
        cert_id_issuer=ca_cert,
        responder_cert=resp_cert,
        responder_key=resp_key,
        embed_certs=[resp_cert],
    )
    res = _verify_token_with_ocsp(ca_cert, tsa_cert, token_der, ocsp_der, mhash, 1009)
    assert res.verified is False
    assert expected_msg in res.reason


def test_h2_10_incorrect_ocsp_responder_signature_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    resp_key, resp_cert = _build_delegated_ocsp_responder(ca_key, ca_cert)
    mhash = hashlib.sha256(b"h2-badsig").hexdigest()
    _, token_der = _build_token_and_tsr(
        manifest_hash=mhash, nonce=1010, tsa_key=tsa_key, tsa_cert=tsa_cert, ca_cert=ca_cert
    )
    ocsp_der = _build_ocsp_der(
        cert=tsa_cert,
        cert_id_issuer=ca_cert,
        responder_cert=resp_cert,
        responder_key=resp_key,
        embed_certs=[resp_cert],
        corrupt_sig=True,
    )
    res = _verify_token_with_ocsp(ca_cert, tsa_cert, token_der, ocsp_der, mhash, 1010)
    assert res.verified is False
    assert "signature verification failed" in res.reason


def test_h2_11_malformed_and_ambiguous_ocsp_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    mhash = hashlib.sha256(b"h2-malformed").hexdigest()
    _, token_der = _build_token_and_tsr(
        manifest_hash=mhash, nonce=1011, tsa_key=tsa_key, tsa_cert=tsa_cert, ca_cert=ca_cert
    )
    res = _verify_token_with_ocsp(ca_cert, tsa_cert, token_der, b"NOT_OCSP_DER", mhash, 1011)
    assert res.verified is False
    assert "Malformed DER OCSP" in res.reason

    # Ambiguous multiple distinct embedded responder certs sharing the same subject DN
    resp_key_1, resp_cert_1 = _build_delegated_ocsp_responder(ca_key, ca_cert, cn="Shared Responder Name")
    _, resp_cert_2 = _build_delegated_ocsp_responder(ca_key, ca_cert, cn="Shared Responder Name")
    ocsp_ambig = _build_ocsp_der(
        cert=tsa_cert,
        cert_id_issuer=ca_cert,
        responder_cert=resp_cert_1,
        responder_key=resp_key_1,
        encoding=crypto_ocsp.OCSPResponderEncoding.NAME,
        embed_certs=[resp_cert_1, resp_cert_2],
    )
    res_ambig = _verify_token_with_ocsp(ca_cert, tsa_cert, token_der, ocsp_ambig, mhash, 1011)
    assert res_ambig.verified is False
    assert "Ambiguous" in res_ambig.reason


# ===========================================================================
# H3 — CRL Distribution Point Bounded Streaming & Error Classification (10 cases)
# ===========================================================================


class _TrackingStream(httpx.SyncByteStream):
    def __init__(self, chunks: list[bytes], tracker: dict[str, Any]):
        self._chunks = chunks
        self._tracker = tracker

    def __iter__(self):
        for chunk in self._chunks:
            self._tracker["chunks_yielded"] += 1
            yield chunk

    def close(self) -> None:
        self._tracker["stream_closed"] = True


class _TrackingClient(httpx.Client):
    def __init__(self, tracker: dict[str, Any], **kwargs: Any):
        self._tracker = tracker
        super().__init__(**kwargs)

    def close(self) -> None:
        self._tracker["client_closed"] = True
        super().close()


def _make_crl_anchor_provider(
    *,
    ca_key,
    ca_cert,
    tsa_key,
    tsa_cert,
    crl_response_fn: Callable[[httpx.Request, dict[str, Any]], httpx.Response],
    dns_resolver=_PUBLIC_DNS,
):
    stream_trackers: list[dict[str, Any]] = []
    client_boxes: list[dict[str, Any]] = []

    def _transport_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/tsr":
            ts_req = tsp.TimeStampReq.load(request.content)
            mhash = bytes(ts_req["message_imprint"]["hashed_message"].native).hex()
            nonce = int(ts_req["nonce"].native)
            tsr_der, _ = _build_token_and_tsr(
                manifest_hash=mhash,
                nonce=nonce,
                tsa_key=tsa_key,
                tsa_cert=tsa_cert,
                ca_cert=ca_cert,
            )
            return httpx.Response(200, content=tsr_der, headers={"Content-Type": "application/timestamp-reply"})

        tracker = {"url": str(request.url), "chunks_yielded": 0, "stream_closed": False}
        stream_trackers.append(tracker)
        return crl_response_fn(request, tracker)

    transport = httpx.MockTransport(_transport_handler)

    def _client_factory():
        client_box: dict[str, Any] = {"client_closed": False}
        client_boxes.append(client_box)
        return _TrackingClient(client_box, transport=transport, follow_redirects=False)

    provider = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[ca_cert.public_bytes(serialization.Encoding.PEM)],
        revocation_mode="strict_live",
        is_test_ca=True,
        dns_resolver=dns_resolver,
        http_client_factory=_client_factory,
    )
    return provider, {"streams": stream_trackers, "clients": client_boxes}


def _anchor_once(provider: RFC3161TSAProvider, label: str):
    ts = datetime.now(timezone.utc).replace(microsecond=0)
    head_hash = hashlib.sha256(f"head:{label}".encode()).hexdigest()
    manifest, _, mhash = build_canonical_manifest(
        scope_type="organization",
        scope_id="ORG-H3",
        checkpoint_seq=1,
        prev_checkpoint_hash="0" * 64,
        event_count=5,
        head_hash=head_hash,
        created_at=ts,
    )
    return provider.anchor(
        scope_type="organization",
        scope_id="ORG-H3",
        manifest_hash=mhash,
        checkpoint_seq=1,
        event_count=5,
        head_hash=head_hash,
        manifest=manifest,
    )


def test_h3_01_crl_content_length_exceeding_limit_rejected_before_streaming():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()

    def _crl_fn(req, tracker):
        return httpx.Response(
            200,
            headers={"Content-Length": str(HARD_MAX_RESPONSE_BYTES + 1)},
            stream=_TrackingStream([b"A" * 64, b"B" * 64], tracker),
        )

    provider, trackers = _make_crl_anchor_provider(
        ca_key=ca_key, ca_cert=ca_cert, tsa_key=tsa_key, tsa_cert=tsa_cert, crl_response_fn=_crl_fn
    )
    with pytest.raises(ProviderSecurityError, match="Content-Length exceeds"):
        _anchor_once(provider, "cl-too-big")

    assert trackers["streams"][0]["chunks_yielded"] == 0
    assert trackers["streams"][0]["stream_closed"] is True
    assert trackers["clients"][-1]["client_closed"] is True


def test_h3_02_crl_chunked_stream_exceeding_limit_aborts_and_closes():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()

    def _crl_fn(req, tracker):
        # 5 chunks x 64 KiB = 320 KiB > 256 KiB; stops on chunk 5.
        chunks = [b"X" * 65536 for _ in range(10)]
        return httpx.Response(200, stream=_TrackingStream(chunks, tracker))

    provider, trackers = _make_crl_anchor_provider(
        ca_key=ca_key, ca_cert=ca_cert, tsa_key=tsa_key, tsa_cert=tsa_cert, crl_response_fn=_crl_fn
    )
    with pytest.raises(ProviderSecurityError, match="stream exceeds"):
        _anchor_once(provider, "chunked-too-big")

    assert trackers["streams"][0]["chunks_yielded"] == 5
    assert trackers["streams"][0]["stream_closed"] is True
    assert trackers["clients"][-1]["client_closed"] is True


def test_h3_03_crl_exact_262144_cap_boundary_and_valid_crl_succeed():
    # Direct exact boundary check on _read_bounded_stream (262,144 vs 262,145)
    exact_resp = httpx.Response(200, content=b"Z" * HARD_MAX_RESPONSE_BYTES)
    assert len(_read_bounded_stream(exact_resp, HARD_MAX_RESPONSE_BYTES, "CRL")) == HARD_MAX_RESPONSE_BYTES

    over_resp = httpx.Response(200, content=b"Z" * (HARD_MAX_RESPONSE_BYTES + 1))
    with pytest.raises(ProviderSecurityError, match="exceeds"):
        _read_bounded_stream(over_resp, HARD_MAX_RESPONSE_BYTES, "CRL")

    # End-to-end anchor() with valid CRL within cap also closes stream & client
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    valid_crl = _build_valid_crl(ca_key, ca_cert)
    assert len(valid_crl) < HARD_MAX_RESPONSE_BYTES

    def _crl_fn(req, tracker):
        return httpx.Response(
            200,
            headers={"Content-Length": str(len(valid_crl))},
            stream=_TrackingStream([valid_crl[:100], valid_crl[100:]], tracker),
        )

    provider, trackers = _make_crl_anchor_provider(
        ca_key=ca_key, ca_cert=ca_cert, tsa_key=tsa_key, tsa_cert=tsa_cert, crl_response_fn=_crl_fn
    )
    evidence = _anchor_once(provider, "valid-crl-stream")
    assert evidence.proof_payload["rfc3161"]["revocation_evidence"]["status"] == "verified_not_revoked"
    assert trackers["streams"][0]["stream_closed"] is True
    assert trackers["clients"][-1]["client_closed"] is True


def test_h3_04_crl_http_429_transient_error():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    provider, trackers = _make_crl_anchor_provider(
        ca_key=ca_key,
        ca_cert=ca_cert,
        tsa_key=tsa_key,
        tsa_cert=tsa_cert,
        crl_response_fn=lambda req, trk: httpx.Response(429, stream=_TrackingStream([b"rate limit"], trk)),
    )
    with pytest.raises(ProviderTransientError, match="429"):
        _anchor_once(provider, "crl-429")
    assert trackers["streams"][0]["stream_closed"] is True
    assert trackers["clients"][-1]["client_closed"] is True


def test_h3_05_crl_http_503_transient_error():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    provider, trackers = _make_crl_anchor_provider(
        ca_key=ca_key,
        ca_cert=ca_cert,
        tsa_key=tsa_key,
        tsa_cert=tsa_cert,
        crl_response_fn=lambda req, trk: httpx.Response(503, stream=_TrackingStream([b"unavailable"], trk)),
    )
    with pytest.raises(ProviderTransientError, match="503"):
        _anchor_once(provider, "crl-503")
    assert trackers["streams"][0]["stream_closed"] is True
    assert trackers["clients"][-1]["client_closed"] is True


def test_h3_06_crl_timeout_transient_error():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()

    def _timeout_fn(req, tracker):
        raise httpx.ConnectTimeout("timed out connecting to CRL DP", request=req)

    provider, trackers = _make_crl_anchor_provider(
        ca_key=ca_key,
        ca_cert=ca_cert,
        tsa_key=tsa_key,
        tsa_cert=tsa_cert,
        crl_response_fn=_timeout_fn,
    )
    with pytest.raises(ProviderTransientError, match="ConnectTimeout"):
        _anchor_once(provider, "crl-timeout")
    assert trackers["clients"][-1]["client_closed"] is True


def test_h3_07_crl_http_redirect_security_error():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    provider, trackers = _make_crl_anchor_provider(
        ca_key=ca_key,
        ca_cert=ca_cert,
        tsa_key=tsa_key,
        tsa_cert=tsa_cert,
        crl_response_fn=lambda req, trk: httpx.Response(
            302,
            headers={"Location": "http://169.254.169.254/latest/meta-data/"},
            stream=_TrackingStream([b""], trk),
        ),
    )
    with pytest.raises(ProviderSecurityError, match="redirect"):
        _anchor_once(provider, "crl-redirect")
    assert trackers["streams"][0]["stream_closed"] is True
    assert trackers["clients"][-1]["client_closed"] is True


def test_h3_08_crl_malformed_bytes_verification_error():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    provider, trackers = _make_crl_anchor_provider(
        ca_key=ca_key,
        ca_cert=ca_cert,
        tsa_key=tsa_key,
        tsa_cert=tsa_cert,
        crl_response_fn=lambda req, trk: httpx.Response(200, stream=_TrackingStream([b"BAD_CRL_DER"], trk)),
    )
    with pytest.raises(ProviderVerificationError, match="Malformed DER CRL"):
        _anchor_once(provider, "crl-malformed")
    assert trackers["streams"][0]["stream_closed"] is True
    assert trackers["clients"][-1]["client_closed"] is True


def test_h3_09_crl_http_404_rejected_as_verification_error():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    provider, trackers = _make_crl_anchor_provider(
        ca_key=ca_key,
        ca_cert=ca_cert,
        tsa_key=tsa_key,
        tsa_cert=tsa_cert,
        crl_response_fn=lambda req, trk: httpx.Response(404, stream=_TrackingStream([b"not found"], trk)),
    )
    with pytest.raises(ProviderVerificationError, match="404"):
        _anchor_once(provider, "crl-404")
    assert trackers["streams"][0]["stream_closed"] is True
    assert trackers["clients"][-1]["client_closed"] is True


def test_h3_10_crl_ssrf_private_ip_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki(crl_url="https://internal-crl.example.org/tsa.crl")

    def _dns_fn(host: str, port: int):
        if host == "tsa.example.org":
            return ["93.184.216.34"]
        return ["10.0.0.12"]

    called_urls: list[str] = []

    def _crl_fn(req, tracker):
        called_urls.append(str(req.url))
        return httpx.Response(200, content=_build_valid_crl(ca_key, ca_cert))

    provider, _ = _make_crl_anchor_provider(
        ca_key=ca_key,
        ca_cert=ca_cert,
        tsa_key=tsa_key,
        tsa_cert=tsa_cert,
        crl_response_fn=_crl_fn,
        dns_resolver=_dns_fn,
    )
    with pytest.raises(ProviderSecurityError):
        _anchor_once(provider, "crl-ssrf")
    assert called_urls == []


# ===========================================================================
# H4 — Mandatory RFC 3161 / 5816 ESS Signing-Certificate Binding (11 cases)
# ===========================================================================


@pytest.mark.parametrize("include_issuer_serial", [True, False])
def test_h4_01_valid_ess_v1_sha1_verified(include_issuer_serial):
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    crl_der = _build_valid_crl(ca_key, ca_cert)
    mhash = hashlib.sha256(b"h4-v1").hexdigest()
    nonce = 2001
    ess_v1 = _ess_v1_der_for_cert(tsa_cert, include_issuer_serial=include_issuer_serial)
    _, token_der = _build_token_and_tsr(
        manifest_hash=mhash,
        nonce=nonce,
        tsa_key=tsa_key,
        tsa_cert=tsa_cert,
        ca_cert=ca_cert,
        ess_attrs=[(OID_ATTR_SIGNING_CERTIFICATE, [ess_v1])],
    )
    res = _verify_token_with_crl(ca_cert, crl_der, token_der, mhash, nonce)
    assert res.verified is True


def test_h4_02_valid_ess_v2_omitted_hash_defaults_sha256():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    crl_der = _build_valid_crl(ca_key, ca_cert)
    mhash = hashlib.sha256(b"h4-v2-default").hexdigest()
    ess_v2 = _ess_v2_der_for_cert(tsa_cert, hash_oid=None, include_issuer_serial=True)
    _, token_der = _build_token_and_tsr(
        manifest_hash=mhash,
        nonce=2002,
        tsa_key=tsa_key,
        tsa_cert=tsa_cert,
        ca_cert=ca_cert,
        ess_attrs=[(OID_ATTR_SIGNING_CERTIFICATE_V2, [ess_v2])],
    )
    res = _verify_token_with_crl(ca_cert, crl_der, token_der, mhash, 2002)
    assert res.verified is True


@pytest.mark.parametrize("hash_oid", [OID_SHA256, "2.16.840.1.101.3.4.2.2"])
def test_h4_03_valid_ess_v2_explicit_sha256_and_sha384(hash_oid):
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    crl_der = _build_valid_crl(ca_key, ca_cert)
    mhash = hashlib.sha256(b"h4-v2-explicit").hexdigest()
    ess_v2 = _ess_v2_der_for_cert(tsa_cert, hash_oid=hash_oid, include_issuer_serial=False)
    _, token_der = _build_token_and_tsr(
        manifest_hash=mhash,
        nonce=2003,
        tsa_key=tsa_key,
        tsa_cert=tsa_cert,
        ca_cert=ca_cert,
        ess_attrs=[(OID_ATTR_SIGNING_CERTIFICATE_V2, [ess_v2])],
    )
    res = _verify_token_with_crl(ca_cert, crl_der, token_der, mhash, 2003)
    assert res.verified is True


def test_h4_04_wrong_cert_hash_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    crl_der = _build_valid_crl(ca_key, ca_cert)
    mhash = hashlib.sha256(b"h4-wrong-certhash").hexdigest()
    wrong_hash = hashlib.sha256(b"wrong-certificate-bytes").digest()
    ess_v2 = _ess_v2_der_for_cert(tsa_cert, override_cert_hash=wrong_hash)
    _, token_der = _build_token_and_tsr(
        manifest_hash=mhash,
        nonce=2004,
        tsa_key=tsa_key,
        tsa_cert=tsa_cert,
        ca_cert=ca_cert,
        ess_attrs=[(OID_ATTR_SIGNING_CERTIFICATE_V2, [ess_v2])],
    )
    res = _verify_token_with_crl(ca_cert, crl_der, token_der, mhash, 2004)
    assert res.verified is False
    assert "certHash" in res.reason


def test_h4_05_wrong_issuer_serial_number_and_dn_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    crl_der = _build_valid_crl(ca_key, ca_cert)
    mhash = hashlib.sha256(b"h4-wrong-serial").hexdigest()

    ess_bad_serial = _ess_v2_der_for_cert(tsa_cert, override_serial=tsa_cert.serial_number + 1)
    _, tok_bad_serial = _build_token_and_tsr(
        manifest_hash=mhash,
        nonce=2005,
        tsa_key=tsa_key,
        tsa_cert=tsa_cert,
        ca_cert=ca_cert,
        ess_attrs=[(OID_ATTR_SIGNING_CERTIFICATE_V2, [ess_bad_serial])],
    )
    res1 = _verify_token_with_crl(ca_cert, crl_der, tok_bad_serial, mhash, 2005)
    assert res1.verified is False
    assert "serialNumber" in res1.reason

    _, other_ca, _, _ = _generate_pki(ca_cn="Mismatched CA DN")
    ess_bad_issuer = _ess_v2_der_for_cert(tsa_cert, override_issuer_cert=other_ca)
    _, tok_bad_issuer = _build_token_and_tsr(
        manifest_hash=mhash,
        nonce=2005,
        tsa_key=tsa_key,
        tsa_cert=tsa_cert,
        ca_cert=ca_cert,
        ess_attrs=[(OID_ATTR_SIGNING_CERTIFICATE_V2, [ess_bad_issuer])],
    )
    res2 = _verify_token_with_crl(ca_cert, crl_der, tok_bad_issuer, mhash, 2005)
    assert res2.verified is False
    assert "issuerSerial.issuer" in res2.reason


@pytest.mark.parametrize("weak_oid", ["1.3.14.3.2.26", "1.2.840.113549.2.5"])
def test_h4_06_unsupported_ess_v2_hash_algorithm_rejected(weak_oid):
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    crl_der = _build_valid_crl(ca_key, ca_cert)
    mhash = hashlib.sha256(b"h4-weak-alg").hexdigest()
    ess_weak = _ess_v2_der_for_cert(tsa_cert, hash_oid=weak_oid)
    _, token_der = _build_token_and_tsr(
        manifest_hash=mhash,
        nonce=2006,
        tsa_key=tsa_key,
        tsa_cert=tsa_cert,
        ca_cert=ca_cert,
        ess_attrs=[(OID_ATTR_SIGNING_CERTIFICATE_V2, [ess_weak])],
    )
    res = _verify_token_with_crl(ca_cert, crl_der, token_der, mhash, 2006)
    assert res.verified is False
    assert "Unsupported ESSCertIDv2 hash algorithm" in res.reason


def test_h4_07_missing_ess_attribute_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    crl_der = _build_valid_crl(ca_key, ca_cert)
    mhash = hashlib.sha256(b"h4-missing").hexdigest()
    _, token_der = _build_token_and_tsr(
        manifest_hash=mhash,
        nonce=2007,
        tsa_key=tsa_key,
        tsa_cert=tsa_cert,
        ca_cert=ca_cert,
        ess_attrs=[],
    )
    res = _verify_token_with_crl(ca_cert, crl_der, token_der, mhash, 2007)
    assert res.verified is False
    assert "missing required ESS" in res.reason


def test_h4_08_duplicate_ess_attribute_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    crl_der = _build_valid_crl(ca_key, ca_cert)
    mhash = hashlib.sha256(b"h4-dup").hexdigest()
    ess_v2 = _ess_v2_der_for_cert(tsa_cert)
    _, token_der_two_attrs = _build_token_and_tsr(
        manifest_hash=mhash,
        nonce=2008,
        tsa_key=tsa_key,
        tsa_cert=tsa_cert,
        ca_cert=ca_cert,
        ess_attrs=[
            (OID_ATTR_SIGNING_CERTIFICATE_V2, [ess_v2]),
            (OID_ATTR_SIGNING_CERTIFICATE_V2, [ess_v2]),
        ],
    )
    res1 = _verify_token_with_crl(ca_cert, crl_der, token_der_two_attrs, mhash, 2008)
    assert res1.verified is False
    assert "duplicate" in res1.reason.lower()

    _, token_der_two_vals = _build_token_and_tsr(
        manifest_hash=mhash,
        nonce=2008,
        tsa_key=tsa_key,
        tsa_cert=tsa_cert,
        ca_cert=ca_cert,
        ess_attrs=[(OID_ATTR_SIGNING_CERTIFICATE_V2, [ess_v2, ess_v2])],
    )
    res2 = _verify_token_with_crl(ca_cert, crl_der, token_der_two_vals, mhash, 2008)
    assert res2.verified is False
    assert "exactly 1 value" in res2.reason


def test_h4_09_both_ess_v1_and_v2_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    crl_der = _build_valid_crl(ca_key, ca_cert)
    mhash = hashlib.sha256(b"h4-both").hexdigest()
    ess_v1 = _ess_v1_der_for_cert(tsa_cert)
    ess_v2 = _ess_v2_der_for_cert(tsa_cert)
    _, token_der = _build_token_and_tsr(
        manifest_hash=mhash,
        nonce=2009,
        tsa_key=tsa_key,
        tsa_cert=tsa_cert,
        ca_cert=ca_cert,
        ess_attrs=[
            (OID_ATTR_SIGNING_CERTIFICATE, [ess_v1]),
            (OID_ATTR_SIGNING_CERTIFICATE_V2, [ess_v2]),
        ],
    )
    res = _verify_token_with_crl(ca_cert, crl_der, token_der, mhash, 2009)
    assert res.verified is False
    assert "both signingCertificate and signingCertificateV2" in res.reason


def test_h4_10_malformed_ess_der_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki()
    crl_der = _build_valid_crl(ca_key, ca_cert)
    mhash = hashlib.sha256(b"h4-malformed").hexdigest()
    malformed_val = core.OctetString(b"not-a-signing-cert-sequence").dump()
    _, token_der = _build_token_and_tsr(
        manifest_hash=mhash,
        nonce=2010,
        tsa_key=tsa_key,
        tsa_cert=tsa_cert,
        ca_cert=ca_cert,
        ess_attrs=[(OID_ATTR_SIGNING_CERTIFICATE_V2, [malformed_val])],
    )
    res = _verify_token_with_crl(ca_cert, crl_der, token_der, mhash, 2010)
    assert res.verified is False
    assert "malformed" in res.reason.lower()


def test_h4_11_valid_ecdsa_signer_with_ess_v2_verified():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_pki(tsa_use_ec=True)
    crl_der = _build_valid_crl(ca_key, ca_cert)
    mhash = hashlib.sha256(b"h4-ecdsa").hexdigest()
    ess_v2 = _ess_v2_der_for_cert(tsa_cert)
    _, token_der = _build_token_and_tsr(
        manifest_hash=mhash,
        nonce=2011,
        tsa_key=tsa_key,
        tsa_cert=tsa_cert,
        ca_cert=ca_cert,
        ess_attrs=[(OID_ATTR_SIGNING_CERTIFICATE_V2, [ess_v2])],
        use_ecdsa=True,
    )
    res = _verify_token_with_crl(ca_cert, crl_der, token_der, mhash, 2011)
    assert res.verified is True

    # Ensure tampered CMS signature still fails on ECDSA after ESS passes.
    _, bad_sig_tok = _build_token_and_tsr(
        manifest_hash=mhash,
        nonce=2011,
        tsa_key=tsa_key,
        tsa_cert=tsa_cert,
        ca_cert=ca_cert,
        ess_attrs=[(OID_ATTR_SIGNING_CERTIFICATE_V2, [ess_v2])],
        use_ecdsa=True,
        corrupt_cms_sig=True,
    )
    res_bad = _verify_token_with_crl(ca_cert, crl_der, bad_sig_tok, mhash, 2011)
    assert res_bad.verified is False
    assert "signature verification failed" in res_bad.reason


# ===========================================================================
# L2 — WORM Recovery & Verify signing_key_id Enforcement (5 cases)
# ===========================================================================


class _FakeS3Client:
    def __init__(self) -> None:
        self.objects: dict[str, dict[str, Any]] = {}
        self.put_attempts = 0

    def get_object_lock_configuration(self, *, Bucket: str) -> dict[str, Any]:
        return {"ObjectLockConfiguration": {"ObjectLockEnabled": "Enabled"}}

    def head_object(self, *, Bucket: str, Key: str, **kwargs: Any) -> dict[str, Any]:
        obj = self.objects.get(Key)
        if obj is None:
            raise ClientError({"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject")
        return {"ContentLength": len(obj["body"]), "ETag": obj["etag"], "VersionId": obj["version_id"]}

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, **kwargs: Any) -> dict[str, Any]:
        self.put_attempts += 1
        if kwargs.get("IfNoneMatch") == "*" and Key in self.objects:
            raise ClientError(
                {
                    "Error": {"Code": "PreconditionFailed", "Message": "Precondition failed"},
                    "ResponseMetadata": {"HTTPStatusCode": 412},
                },
                "PutObject",
            )
        body = bytes(Body)
        self.objects[Key] = {
            "body": body,
            "etag": f'"{hashlib.md5(body).hexdigest()}"',
            "version_id": f"v-{self.put_attempts}",
            "mode": kwargs.get("ObjectLockMode"),
            "retain_until": kwargs.get("ObjectLockRetainUntilDate"),
        }
        return {"ETag": self.objects[Key]["etag"], "VersionId": self.objects[Key]["version_id"]}

    def get_object(self, *, Bucket: str, Key: str, **kwargs: Any) -> dict[str, Any]:
        obj = self.objects[Key]
        return {
            "Body": io.BytesIO(obj["body"]),
            "ContentLength": len(obj["body"]),
            "ETag": obj["etag"],
            "VersionId": obj["version_id"],
        }

    def get_object_retention(self, *, Bucket: str, Key: str, **kwargs: Any) -> dict[str, Any]:
        obj = self.objects[Key]
        return {"Retention": {"Mode": obj["mode"], "RetainUntilDate": obj["retain_until"]}}


def _worm_provider(s3_client: _FakeS3Client) -> AWSS3WormProvider:
    return AWSS3WormProvider(
        bucket=_TEST_BUCKET,
        region="us-east-1",
        access_key=_TEST_AK,
        secret_key=_TEST_SK,
        retention_days=365,
        environment="production",
        dns_resolver=_PUBLIC_DNS,
        s3_client=s3_client,
    )


def _sample_manifest():
    ts = datetime.now(timezone.utc).replace(microsecond=0)
    head_hash = "b" * 64
    manifest, _, manifest_hash = build_canonical_manifest(
        scope_type="organization",
        scope_id="ORG-L2",
        checkpoint_seq=1,
        prev_checkpoint_hash="0" * 64,
        event_count=5,
        head_hash=head_hash,
        created_at=ts,
    )
    return manifest, manifest_hash, head_hash


def test_l2_01_412_recovery_matching_signing_key_id_succeeds():
    s3 = _FakeS3Client()
    provider = _worm_provider(s3)
    manifest, manifest_hash, head_hash = _sample_manifest()

    first = provider.anchor(
        scope_type="organization",
        scope_id="ORG-L2",
        manifest_hash=manifest_hash,
        checkpoint_seq=1,
        checkpoint_id="cp-l2-01",
        event_count=5,
        head_hash=head_hash,
        manifest=manifest,
        signing_key_id="hmac-key-2026-01",
    )
    existing_key = next(iter(s3.objects))
    orig_body = s3.objects[existing_key]["body"]

    # Second attempt triggers 412 PreconditionFailed -> recovers cleanly with matching signing_key_id.
    recovered = provider.anchor(
        scope_type="organization",
        scope_id="ORG-L2",
        manifest_hash=manifest_hash,
        checkpoint_seq=1,
        checkpoint_id="cp-l2-01",
        event_count=5,
        head_hash=head_hash,
        manifest=manifest,
        signing_key_id="hmac-key-2026-01",
    )
    assert recovered.anchor_uri == first.anchor_uri
    assert recovered.proof_payload["worm"]["signing_key_id"] == "hmac-key-2026-01"
    assert s3.put_attempts == 2
    assert s3.objects[existing_key]["body"] == orig_body


def test_l2_02_412_recovery_mismatched_signing_key_id_rejected_without_overwrite():
    s3 = _FakeS3Client()
    provider = _worm_provider(s3)
    manifest, manifest_hash, head_hash = _sample_manifest()

    provider.anchor(
        scope_type="organization",
        scope_id="ORG-L2",
        manifest_hash=manifest_hash,
        checkpoint_seq=1,
        checkpoint_id="cp-l2-02",
        event_count=5,
        head_hash=head_hash,
        manifest=manifest,
        signing_key_id="hmac-key-original",
    )
    existing_key = next(iter(s3.objects))
    orig_body = s3.objects[existing_key]["body"]

    with pytest.raises(ProviderVerificationError, match="signing_key_id mismatch"):
        provider.anchor(
            scope_type="organization",
            scope_id="ORG-L2",
            manifest_hash=manifest_hash,
            checkpoint_seq=1,
            checkpoint_id="cp-l2-02",
            event_count=5,
            head_hash=head_hash,
            manifest=manifest,
            signing_key_id="hmac-key-different",
        )
    # Existing S3 object remains untouched (never overwritten).
    assert s3.objects[existing_key]["body"] == orig_body
    assert json.loads(s3.objects[existing_key]["body"])["signing_key_id"] == "hmac-key-original"


def test_l2_03_412_recovery_missing_signing_key_id_in_existing_object_rejected():
    s3 = _FakeS3Client()
    provider = _worm_provider(s3)
    manifest, manifest_hash, head_hash = _sample_manifest()

    provider.anchor(
        scope_type="organization",
        scope_id="ORG-L2",
        manifest_hash=manifest_hash,
        checkpoint_seq=1,
        checkpoint_id="cp-l2-03",
        event_count=5,
        head_hash=head_hash,
        manifest=manifest,
        signing_key_id=None,
    )

    with pytest.raises(ProviderVerificationError, match="signing_key_id mismatch"):
        provider.anchor(
            scope_type="organization",
            scope_id="ORG-L2",
            manifest_hash=manifest_hash,
            checkpoint_seq=1,
            checkpoint_id="cp-l2-03",
            event_count=5,
            head_hash=head_hash,
            manifest=manifest,
            signing_key_id="hmac-key-expected",
        )


@pytest.mark.parametrize("bad_key_id", ["  padded-key  ", "", 12345, "k" * 65])
def test_l2_04_malformed_signing_key_id_rejected_on_recovery_and_verify(bad_key_id):
    s3 = _FakeS3Client()
    provider = _worm_provider(s3)
    manifest, manifest_hash, head_hash = _sample_manifest()

    ev = provider.anchor(
        scope_type="organization",
        scope_id="ORG-L2",
        manifest_hash=manifest_hash,
        checkpoint_seq=1,
        checkpoint_id="cp-l2-04",
        event_count=5,
        head_hash=head_hash,
        manifest=manifest,
        signing_key_id="hmac-key-valid",
    )
    key = ev.proof_payload["worm"]["object_key"]

    # Corrupt stored envelope's signing_key_id directly in S3 mock and verify both 412 recovery and verify() fail.
    env = json.loads(s3.objects[key]["body"])
    env["signing_key_id"] = bad_key_id
    s3.objects[key]["body"] = json.dumps(env).encode("utf-8")

    with pytest.raises(ProviderVerificationError, match="malformed signing_key_id"):
        provider.anchor(
            scope_type="organization",
            scope_id="ORG-L2",
            manifest_hash=manifest_hash,
            checkpoint_seq=1,
            checkpoint_id="cp-l2-04",
            event_count=5,
            head_hash=head_hash,
            manifest=manifest,
            signing_key_id="hmac-key-valid",
        )

    proof = dict(ev.proof_payload)
    proof["worm"] = dict(ev.proof_payload["worm"], envelope_sha256=hashlib.sha256(s3.objects[key]["body"]).hexdigest())
    res = provider.verify(
        scope_type="organization",
        scope_id="ORG-L2",
        manifest_hash=manifest_hash,
        anchor_uri=ev.anchor_uri,
        anchor_proof=proof,
        checkpoint_id="cp-l2-04",
        signing_key_id="hmac-key-valid",
    )
    assert res.verified is False
    assert "malformed signing_key_id" in res.reason


def test_l2_05_verify_enforces_trusted_and_proof_signing_key_id():
    s3 = _FakeS3Client()
    provider = _worm_provider(s3)
    manifest, manifest_hash, head_hash = _sample_manifest()

    ev = provider.anchor(
        scope_type="organization",
        scope_id="ORG-L2",
        manifest_hash=manifest_hash,
        checkpoint_seq=1,
        checkpoint_id="cp-l2-05",
        event_count=5,
        head_hash=head_hash,
        manifest=manifest,
        signing_key_id="hmac-key-real",
    )

    ok_res = provider.verify(
        scope_type="organization",
        scope_id="ORG-L2",
        manifest_hash=manifest_hash,
        anchor_uri=ev.anchor_uri,
        anchor_proof=ev.proof_payload,
        checkpoint_id="cp-l2-05",
        signing_key_id="hmac-key-real",
    )
    assert ok_res.verified is True

    # Mismatch against trusted checkpoint signing_key_id
    bad_trusted = provider.verify(
        scope_type="organization",
        scope_id="ORG-L2",
        manifest_hash=manifest_hash,
        anchor_uri=ev.anchor_uri,
        anchor_proof=ev.proof_payload,
        checkpoint_id="cp-l2-05",
        signing_key_id="hmac-key-other",
    )
    assert bad_trusted.verified is False
    assert "signing_key_id" in bad_trusted.reason

    # Mismatch against proof['worm']['signing_key_id'] even when explicit arg omitted
    tampered_proof = {
        "worm": {**ev.proof_payload["worm"], "signing_key_id": "hmac-key-tampered"}
    }
    bad_proof = provider.verify(
        scope_type="organization",
        scope_id="ORG-L2",
        manifest_hash=manifest_hash,
        anchor_uri=ev.anchor_uri,
        anchor_proof=tampered_proof,
        checkpoint_id="cp-l2-05",
    )
    assert bad_proof.verified is False
    assert "signing_key_id" in bad_proof.reason

    # Malformed explicit signing_key_id arg rejected cleanly
    bad_arg = provider.verify(
        scope_type="organization",
        scope_id="ORG-L2",
        manifest_hash=manifest_hash,
        anchor_uri=ev.anchor_uri,
        anchor_proof=ev.proof_payload,
        checkpoint_id="cp-l2-05",
        signing_key_id="   ",
    )
    assert bad_arg.verified is False
    assert "malformed" in bad_arg.reason.lower()
