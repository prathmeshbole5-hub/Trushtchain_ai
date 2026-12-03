from datetime import datetime, timedelta, timezone
import hashlib
from typing import Optional
from asn1crypto import algos, cms, core, tsp, x509 as asn1_x509
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
import httpx
import pytest

from app.services.anchoring import (
    ProviderSecurityError,
    ProviderTransientError,
    ProviderVerificationError,
    RFC3161TSAProvider,
)
from app.services.anchoring.tsa_provider import (
    OID_ATTR_SIGNING_CERTIFICATE_V2,
    _ESSCertIDv2,
    _ESSCertIDv2Sequence,
    _ESSIssuerSerial,
    _SigningCertificateV2,
)

OID_TSA_POLICY_DEFAULT = "1.3.6.1.4.1.99999.1.1"
OID_TSA_URL = "https://tsa.example.org/tsr"
OID_CRL_URL = "https://crl.example.org/tsa.crl"
_PUBLIC_DNS = lambda host, port: ["93.184.216.34"]


def _generate_ca_and_tsa(
    *,
    ca_cn: str = "TrustChain Ephemeral Root CA",
    tsa_cn: str = "TrustChain Ephemeral TSA",
    tsa_not_before: Optional[datetime] = None,
    tsa_not_after: Optional[datetime] = None,
    include_eku: bool = True,
    eku_critical: bool = True,
    eku_oids: Optional[list[x509.ObjectIdentifier]] = None,
    digital_signature: bool = True,
    crl_url: Optional[str] = OID_CRL_URL,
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
                digital_signature=False,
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
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )

    tsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    tsa_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, tsa_cn)])
    builder = (
        x509.CertificateBuilder()
        .subject_name(tsa_name)
        .issuer_name(ca_name)
        .public_key(tsa_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(tsa_not_before or (now - timedelta(days=1)))
        .not_valid_after(tsa_not_after or (now + timedelta(days=90)))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=digital_signature,
                content_commitment=True,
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
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(tsa_key.public_key()), critical=False)
    )
    if include_eku:
        builder = builder.add_extension(
            x509.ExtendedKeyUsage(eku_oids or [ExtendedKeyUsageOID.TIME_STAMPING]),
            critical=eku_critical,
        )
    if crl_url:
        builder = builder.add_extension(
            x509.CRLDistributionPoints(
                [
                    x509.DistributionPoint(
                        full_name=[x509.UniformResourceIdentifier(crl_url)],
                        relative_name=None,
                        reasons=None,
                        crl_issuer=None,
                    )
                ]
            ),
            critical=False,
        )
    tsa_cert = builder.sign(ca_key, hashes.SHA256())
    return ca_key, ca_cert, tsa_key, tsa_cert


def _build_crl_der(
    ca_key,
    ca_cert: x509.Certificate,
    *,
    revoked_serial: Optional[int] = None,
    revoked_at: Optional[datetime] = None,
) -> bytes:
    now = datetime.now(timezone.utc)
    builder = (
        x509.CertificateRevocationListBuilder()
        .issuer_name(ca_cert.subject)
        .last_update(now - timedelta(hours=1))
        .next_update(now + timedelta(days=7))
    )
    if revoked_serial is not None:
        rev_cert = (
            x509.RevokedCertificateBuilder()
            .serial_number(revoked_serial)
            .revocation_date(revoked_at or (now - timedelta(minutes=10)))
            .build()
        )
        builder = builder.add_revoked_certificate(rev_cert)
    crl_obj = builder.sign(ca_key, hashes.SHA256())
    return crl_obj.public_bytes(serialization.Encoding.DER)


class _RawSetOfAny(core.SetOf):
    _child_spec = core.Any


class _RawCMSAttribute(core.Sequence):
    _fields = [
        ("type", core.ObjectIdentifier),
        ("values", _RawSetOfAny),
    ]


def _sign_tsp_response(
    tsq_der: bytes,
    tsa_key,
    tsa_cert: x509.Certificate,
    ca_cert: Optional[x509.Certificate] = None,
    *,
    override_imprint: Optional[bytes] = None,
    override_nonce: Optional[int] = None,
    override_policy: Optional[str] = None,
    override_gen_time: Optional[datetime] = None,
    corrupt_cms_sig: bool = False,
) -> bytes:
    req = tsp.TimeStampReq.load(tsq_der)
    req_imprint = bytes(req["message_imprint"]["hashed_message"].native)
    req_nonce = int(req["nonce"].native) if req["nonce"].native is not None else 1
    req_policy = req["req_policy"].dotted if req["req_policy"].native else OID_TSA_POLICY_DEFAULT

    gen_time = override_gen_time or datetime.now(timezone.utc)
    tst_info = tsp.TSTInfo(
        {
            "version": 1,
            "policy": tsp.ObjectIdentifier(override_policy or req_policy),
            "message_imprint": tsp.MessageImprint(
                {
                    "hash_algorithm": algos.DigestAlgorithm({"algorithm": "sha256"}),
                    "hashed_message": override_imprint if override_imprint is not None else req_imprint,
                }
            ),
            "serial_number": 987654321,
            "gen_time": gen_time,
            "nonce": override_nonce if override_nonce is not None else req_nonce,
        }
    )
    tst_der = tst_info.dump()
    msg_digest = hashlib.sha256(tst_der).digest()
    tsa_cert_der = tsa_cert.public_bytes(serialization.Encoding.DER)
    asn1_tsa_cert = asn1_x509.Certificate.load(tsa_cert_der)
    ess_v2_der = _SigningCertificateV2(
        {
            "certs": _ESSCertIDv2Sequence(
                [
                    _ESSCertIDv2(
                        {
                            "cert_hash": hashlib.sha256(tsa_cert_der).digest(),
                            "issuer_serial": _ESSIssuerSerial(
                                {
                                    "issuer": [asn1_x509.GeneralName({"directory_name": asn1_tsa_cert.issuer})],
                                    "serial_number": tsa_cert.serial_number,
                                }
                            ),
                        }
                    )
                ]
            )
        }
    ).dump()

    signed_attrs = cms.CMSAttributes(
        [
            cms.CMSAttribute(
                {
                    "type": "content_type",
                    "values": [cms.ContentType("1.2.840.113549.1.9.16.1.4")],
                }
            ),
            cms.CMSAttribute(
                {
                    "type": "message_digest",
                    "values": [cms.OctetString(msg_digest)],
                }
            ),
            cms.CMSAttribute.load(
                _RawCMSAttribute(
                    {
                        "type": OID_ATTR_SIGNING_CERTIFICATE_V2,
                        "values": [core.Any.load(ess_v2_der)],
                    }
                ).dump()
            ),
        ]
    )
    raw_attrs_der = signed_attrs.dump()
    sig_bytes = tsa_key.sign(raw_attrs_der, padding.PKCS1v15(), hashes.SHA256())
    if corrupt_cms_sig:
        sig_bytes = bytes([sig_bytes[0] ^ 0xFF]) + sig_bytes[1:]

    certs_list = [cms.CertificateChoices({"certificate": asn1_tsa_cert})]
    if ca_cert is not None:
        certs_list.append(
            cms.CertificateChoices(
                {"certificate": asn1_x509.Certificate.load(ca_cert.public_bytes(serialization.Encoding.DER))}
            )
        )

    signer_info = cms.SignerInfo(
        {
            "version": 1,
            "sid": cms.SignerIdentifier(
                {
                    "issuer_and_serial_number": cms.IssuerAndSerialNumber(
                        {
                            "issuer": asn1_tsa_cert.issuer,
                            "serial_number": tsa_cert.serial_number,
                        }
                    )
                }
            ),
            "digest_algorithm": algos.DigestAlgorithm({"algorithm": "sha256"}),
            "signed_attrs": signed_attrs,
            "signature_algorithm": algos.SignedDigestAlgorithm({"algorithm": "sha256_rsa"}),
            "signature": sig_bytes,
        }
    )

    signed_data = cms.SignedData(
        {
            "version": 3,
            "digest_algorithms": [algos.DigestAlgorithm({"algorithm": "sha256"})],
            "encap_content_info": cms.EncapsulatedContentInfo(
                {
                    "content_type": "1.2.840.113549.1.9.16.1.4",
                    "content": tst_info,
                }
            ),
            "certificates": certs_list,
            "signer_infos": [signer_info],
        }
    )

    token_info = cms.ContentInfo({"content_type": "signed_data", "content": signed_data})
    ts_resp = tsp.TimeStampResp(
        {
            "status": {"status": "granted"},
            "time_stamp_token": token_info,
        }
    )
    return ts_resp.dump()


def _make_mock_client_factory(tsa_handler, crl_der: Optional[bytes] = None):
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/tsa.crl":
            if crl_der is None:
                return httpx.Response(404)
            return httpx.Response(200, content=crl_der, headers={"Content-Type": "application/pkix-crl"})
        return tsa_handler(request)

    transport = httpx.MockTransport(_handler)
    return lambda: httpx.Client(transport=transport, follow_redirects=False)


def _anchor_sample(provider: RFC3161TSAProvider, manifest_hash: Optional[str] = None):
    mhash = manifest_hash or hashlib.sha256(b'{"manifest_version":1}').hexdigest()
    return provider.anchor(
        scope_type="organization",
        scope_id="ORG-TSA01",
        checkpoint_seq=1,
        event_count=2,
        head_hash="b" * 64,
        manifest_hash=mhash,
        manifest={"manifest_version": 1},
    ), mhash


def test_1_valid_rfc3161_timestamp_token():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_ca_and_tsa()
    crl_der = _build_crl_der(ca_key, ca_cert)
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM)

    captured_req = {}

    def _tsa(req: httpx.Request) -> httpx.Response:
        captured_req["content"] = req.content
        captured_req["content_type"] = req.headers.get("content-type")
        captured_req["accept"] = req.headers.get("accept")
        return httpx.Response(
            200,
            content=_sign_tsp_response(req.content, tsa_key, tsa_cert, ca_cert),
            headers={"Content-Type": "application/timestamp-reply"},
        )

    provider = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[ca_pem],
        policy_oid=OID_TSA_POLICY_DEFAULT,
        revocation_mode="snapshot_or_crl",
        environment="production",
        is_test_ca=True,
        dns_resolver=_PUBLIC_DNS,
        http_client_factory=_make_mock_client_factory(_tsa, crl_der=crl_der),
    )

    ev, mhash = _anchor_sample(provider)
    assert captured_req["content_type"] == "application/timestamp-query"
    assert captured_req["accept"] == "application/timestamp-reply"
    assert b"manifest_version" not in captured_req["content"]  # only SHA-256 imprint submitted
    assert ev.provider_name == "rfc3161_tsa"
    assert ev.provider_type == "trusted_timestamp"
    assert ev.manifest_hash == mhash
    assert ev.production_grade is False  # test CA never treated as production-grade
    assert "rfc3161" in ev.proof_payload
    assert ev.proof_payload["rfc3161"]["revocation_evidence"]["status"] == "verified_not_revoked"
    assert "password" not in str(ev.proof_payload).lower()

    v = provider.verify(
        scope_type="organization",
        scope_id="ORG-TSA01",
        manifest_hash=mhash,
        anchor_uri=ev.anchor_uri,
        anchor_proof=ev.proof_payload,
    )
    assert v.verified is True
    assert v.trusted_timestamp_verified is True
    assert v.immutable_storage_verified is False
    assert v.metadata["revocation_checked"] is True


def test_2_wrong_message_imprint_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_ca_and_tsa()
    crl_der = _build_crl_der(ca_key, ca_cert)
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM)

    provider = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[ca_pem],
        is_test_ca=True,
        dns_resolver=_PUBLIC_DNS,
        http_client_factory=_make_mock_client_factory(
            lambda req: httpx.Response(
                200,
                content=_sign_tsp_response(req.content, tsa_key, tsa_cert, override_imprint=b"\x99" * 32),
                headers={"Content-Type": "application/timestamp-reply"},
            ),
            crl_der=crl_der,
        ),
    )
    with pytest.raises(ProviderVerificationError, match="messageImprint"):
        _anchor_sample(provider)


def test_3_wrong_nonce_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_ca_and_tsa()
    crl_der = _build_crl_der(ca_key, ca_cert)
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM)

    provider = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[ca_pem],
        is_test_ca=True,
        dns_resolver=_PUBLIC_DNS,
        http_client_factory=_make_mock_client_factory(
            lambda req: httpx.Response(
                200,
                content=_sign_tsp_response(req.content, tsa_key, tsa_cert, override_nonce=12345),
                headers={"Content-Type": "application/timestamp-reply"},
            ),
            crl_der=crl_der,
        ),
    )
    with pytest.raises(ProviderVerificationError, match="nonce"):
        _anchor_sample(provider)


def test_4_wrong_policy_oid_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_ca_and_tsa()
    crl_der = _build_crl_der(ca_key, ca_cert)
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM)

    provider = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[ca_pem],
        policy_oid=OID_TSA_POLICY_DEFAULT,
        is_test_ca=True,
        dns_resolver=_PUBLIC_DNS,
        http_client_factory=_make_mock_client_factory(
            lambda req: httpx.Response(
                200,
                content=_sign_tsp_response(req.content, tsa_key, tsa_cert, override_policy="1.3.6.1.4.1.99999.9.9"),
                headers={"Content-Type": "application/timestamp-reply"},
            ),
            crl_der=crl_der,
        ),
    )
    with pytest.raises(ProviderVerificationError, match="policy OID"):
        _anchor_sample(provider)


def test_5_invalid_cms_signature_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_ca_and_tsa()
    crl_der = _build_crl_der(ca_key, ca_cert)
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM)

    provider = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[ca_pem],
        is_test_ca=True,
        dns_resolver=_PUBLIC_DNS,
        http_client_factory=_make_mock_client_factory(
            lambda req: httpx.Response(
                200,
                content=_sign_tsp_response(req.content, tsa_key, tsa_cert, corrupt_cms_sig=True),
                headers={"Content-Type": "application/timestamp-reply"},
            ),
            crl_der=crl_der,
        ),
    )
    with pytest.raises(ProviderVerificationError, match="signature verification failed"):
        _anchor_sample(provider)


def test_6_untrusted_certificate_chain_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_ca_and_tsa()
    _, other_ca_cert, _, _ = _generate_ca_and_tsa(ca_cn="Unrelated Root CA")
    crl_der = _build_crl_der(ca_key, ca_cert)
    other_ca_pem = other_ca_cert.public_bytes(serialization.Encoding.PEM)

    provider = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[other_ca_pem],
        is_test_ca=True,
        dns_resolver=_PUBLIC_DNS,
        http_client_factory=_make_mock_client_factory(
            lambda req: httpx.Response(
                200,
                content=_sign_tsp_response(req.content, tsa_key, tsa_cert, ca_cert),
                headers={"Content-Type": "application/timestamp-reply"},
            ),
            crl_der=crl_der,
        ),
    )
    with pytest.raises(ProviderVerificationError, match="Unable to build trusted X.509 chain"):
        _anchor_sample(provider)


def test_7_missing_or_non_critical_timestamping_eku_rejected():
    # Missing EKU
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_ca_and_tsa(include_eku=False)
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM)
    provider = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[ca_pem],
        revocation_mode="trust_store_only",
        is_test_ca=True,
        dns_resolver=_PUBLIC_DNS,
        http_client_factory=_make_mock_client_factory(
            lambda req: httpx.Response(200, content=_sign_tsp_response(req.content, tsa_key, tsa_cert))
        ),
    )
    with pytest.raises(ProviderVerificationError, match="missing ExtendedKeyUsage"):
        _anchor_sample(provider)

    # Non-critical EKU
    ca_key2, ca_cert2, tsa_key2, tsa_cert2 = _generate_ca_and_tsa(include_eku=True, eku_critical=False)
    provider2 = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[ca_cert2.public_bytes(serialization.Encoding.PEM)],
        revocation_mode="trust_store_only",
        is_test_ca=True,
        dns_resolver=_PUBLIC_DNS,
        http_client_factory=_make_mock_client_factory(
            lambda req: httpx.Response(200, content=_sign_tsp_response(req.content, tsa_key2, tsa_cert2))
        ),
    )
    with pytest.raises(ProviderVerificationError, match="critical"):
        _anchor_sample(provider2)


def test_8_expired_or_not_yet_valid_tsa_cert_at_gentime_rejected():
    now = datetime.now(timezone.utc)
    # Expired before genTime
    _, ca_cert, tsa_key, tsa_cert = _generate_ca_and_tsa(
        tsa_not_before=now - timedelta(days=20),
        tsa_not_after=now - timedelta(days=1),
    )
    provider = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[ca_cert.public_bytes(serialization.Encoding.PEM)],
        revocation_mode="trust_store_only",
        is_test_ca=True,
        dns_resolver=_PUBLIC_DNS,
        http_client_factory=_make_mock_client_factory(
            lambda req: httpx.Response(200, content=_sign_tsp_response(req.content, tsa_key, tsa_cert))
        ),
    )
    with pytest.raises(ProviderVerificationError, match="not valid at genTime"):
        _anchor_sample(provider)

    # Not yet valid at genTime
    _, ca_cert2, tsa_key2, tsa_cert2 = _generate_ca_and_tsa(
        tsa_not_before=now + timedelta(days=2),
        tsa_not_after=now + timedelta(days=30),
    )
    provider2 = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[ca_cert2.public_bytes(serialization.Encoding.PEM)],
        revocation_mode="trust_store_only",
        is_test_ca=True,
        dns_resolver=_PUBLIC_DNS,
        http_client_factory=_make_mock_client_factory(
            lambda req: httpx.Response(200, content=_sign_tsp_response(req.content, tsa_key2, tsa_cert2))
        ),
    )
    with pytest.raises(ProviderVerificationError, match="not valid at genTime"):
        _anchor_sample(provider2)


def test_9_invalid_gentime_clock_skew_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_ca_and_tsa()
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM)
    bad_time = datetime.now(timezone.utc) - timedelta(hours=2)
    provider = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[ca_pem],
        revocation_mode="trust_store_only",
        max_clock_skew_seconds=60,
        is_test_ca=True,
        dns_resolver=_PUBLIC_DNS,
        http_client_factory=_make_mock_client_factory(
            lambda req: httpx.Response(
                200, content=_sign_tsp_response(req.content, tsa_key, tsa_cert, override_gen_time=bad_time)
            )
        ),
    )
    with pytest.raises(ProviderVerificationError, match="clock-skew"):
        _anchor_sample(provider)


def test_10_missing_revocation_evidence_fails_honestly():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_ca_and_tsa(crl_url=None)
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM)
    provider = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[ca_pem],
        revocation_mode="snapshot_or_crl",
        is_test_ca=True,
        dns_resolver=_PUBLIC_DNS,
        http_client_factory=_make_mock_client_factory(
            lambda req: httpx.Response(200, content=_sign_tsp_response(req.content, tsa_key, tsa_cert))
        ),
    )
    with pytest.raises(ProviderVerificationError, match="Revocation evidence unavailable"):
        _anchor_sample(provider)


def test_11_revoked_tsa_certificate_rejected():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_ca_and_tsa()
    revoked_crl = _build_crl_der(ca_key, ca_cert, revoked_serial=tsa_cert.serial_number)
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM)

    provider = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[ca_pem],
        revocation_mode="snapshot_or_crl",
        is_test_ca=True,
        dns_resolver=_PUBLIC_DNS,
        http_client_factory=_make_mock_client_factory(
            lambda req: httpx.Response(200, content=_sign_tsp_response(req.content, tsa_key, tsa_cert)),
            crl_der=revoked_crl,
        ),
    )
    with pytest.raises(ProviderVerificationError, match="revoked"):
        _anchor_sample(provider)


def test_12_malformed_der_rejected():
    _, ca_cert, _, _ = _generate_ca_and_tsa()
    provider = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[ca_cert.public_bytes(serialization.Encoding.PEM)],
        is_test_ca=True,
        dns_resolver=_PUBLIC_DNS,
        http_client_factory=_make_mock_client_factory(
            lambda req: httpx.Response(
                200, content=b"NOT_VALID_ASN1_DER", headers={"Content-Type": "application/timestamp-reply"}
            )
        ),
    )
    with pytest.raises(ProviderVerificationError, match="Malformed DER"):
        _anchor_sample(provider)


def test_13_oversized_tsa_response_rejected():
    _, ca_cert, _, _ = _generate_ca_and_tsa()
    oversized = b"\x30" * (262_144 + 64)
    provider = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[ca_cert.public_bytes(serialization.Encoding.PEM)],
        is_test_ca=True,
        dns_resolver=_PUBLIC_DNS,
        http_client_factory=_make_mock_client_factory(
            lambda req: httpx.Response(
                200, content=oversized, headers={"Content-Type": "application/timestamp-reply"}
            )
        ),
    )
    with pytest.raises(ProviderSecurityError, match="256 KB"):
        _anchor_sample(provider)


def test_14_http_redirect_rejected():
    _, ca_cert, _, _ = _generate_ca_and_tsa()
    provider = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[ca_cert.public_bytes(serialization.Encoding.PEM)],
        is_test_ca=True,
        dns_resolver=_PUBLIC_DNS,
        http_client_factory=_make_mock_client_factory(
            lambda req: httpx.Response(302, headers={"Location": "http://127.0.0.1:8000/"})
        ),
    )
    with pytest.raises(ProviderSecurityError, match="redirect"):
        _anchor_sample(provider)


def test_15_timeout_and_transient_network_failure():
    _, ca_cert, _, _ = _generate_ca_and_tsa()
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM)

    def _timeout_handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("TSA timed out", request=req)

    provider_to = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[ca_pem],
        is_test_ca=True,
        dns_resolver=_PUBLIC_DNS,
        http_client_factory=_make_mock_client_factory(_timeout_handler),
    )
    with pytest.raises(ProviderTransientError, match="network failure"):
        _anchor_sample(provider_to)

    provider_503 = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[ca_pem],
        is_test_ca=True,
        dns_resolver=_PUBLIC_DNS,
        http_client_factory=_make_mock_client_factory(lambda req: httpx.Response(503)),
    )
    with pytest.raises(ProviderTransientError, match="transient HTTP 503"):
        _anchor_sample(provider_503)


def test_16_offline_verification_of_persisted_token_and_rollover():
    ca_key, ca_cert, tsa_key, tsa_cert = _generate_ca_and_tsa()
    _, newer_ca_cert, _, _ = _generate_ca_and_tsa(ca_cn="Newer Root CA")
    crl_der = _build_crl_der(ca_key, ca_cert)
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM)
    newer_ca_pem = newer_ca_cert.public_bytes(serialization.Encoding.PEM)

    live_provider = RFC3161TSAProvider(
        tsa_url=OID_TSA_URL,
        trusted_ca_pems=[ca_pem],
        policy_oid=OID_TSA_POLICY_DEFAULT,
        revocation_mode="snapshot_or_crl",
        is_test_ca=True,
        dns_resolver=_PUBLIC_DNS,
        http_client_factory=_make_mock_client_factory(
            lambda req: httpx.Response(200, content=_sign_tsp_response(req.content, tsa_key, tsa_cert, ca_cert)),
            crl_der=crl_der,
        ),
    )
    ev, mhash = _anchor_sample(live_provider)

    # Offline verifier with archived root CA and NO HTTP client verifies cleanly
    def _fail_if_network_called():
        raise AssertionError("verify() must never make network calls during offline verification.")

    offline_verifier = RFC3161TSAProvider(
        tsa_url="",
        trusted_ca_pems=[newer_ca_pem],
        archived_ca_pems=[ca_pem],
        policy_oid=OID_TSA_POLICY_DEFAULT,
        revocation_mode="snapshot_or_crl",
        is_test_ca=True,
        http_client_factory=_fail_if_network_called,
    )
    ok = offline_verifier.verify(
        scope_type="organization",
        scope_id="ORG-TSA01",
        manifest_hash=mhash,
        anchor_uri=ev.anchor_uri,
        anchor_proof=ev.proof_payload,
    )
    assert ok.verified is True
    assert ok.trusted_timestamp_verified is True
    assert ok.offline_verifiable is True
    assert ok.metadata["revocation_checked"] is True

    # Tampered manifest_hash fails offline verification
    bad = offline_verifier.verify(
        scope_type="organization",
        scope_id="ORG-TSA01",
        manifest_hash="f" * 64,
        anchor_uri=ev.anchor_uri,
        anchor_proof=ev.proof_payload,
    )
    assert bad.verified is False
    assert bad.trusted_timestamp_verified is False
