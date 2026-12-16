import base64
import datetime
import hashlib
import hmac
import importlib
import json
import time
from typing import Any, Callable, Optional

import pytest
import requests
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

OPENID_URL = "http://idp.test/realms/test"
CONFIG_URL = OPENID_URL + "/.well-known/openid-configuration"
JWKS_URL = OPENID_URL + "/certs"
CLIENT_ID = "browser-copilot"
EMAIL = "user@example.com"
ENTRA_V1_ISSUER = "https://sts.windows.net/{}/"
ENTRA_V2_ISSUER = "https://login.microsoftonline.com/{}/v2.0"


class SigningKey:
    """Synthetic RSA key, generated for each test run."""

    _HASHES = {"RS256": hashes.SHA256(), "RS384": hashes.SHA384(), "RS512": hashes.SHA512()}

    def __init__(self, kid: str):
        self.kid = kid
        self._private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.public_pem = self._public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
        self.public_pem_crlf = self.public_pem.replace(b"\n", b"\r\n")
        self.public_pkcs1_pem = self._public_bytes(Encoding.PEM, PublicFormat.PKCS1)
        self.public_der = self._public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
        self.public_jwk = json.dumps(self.to_jwk()).encode()

    def _public_bytes(self, encoding: Encoding, public_format: PublicFormat) -> bytes:
        return self._private_key.public_key().public_bytes(encoding, public_format)

    def to_jwk(self, **kwargs: Any) -> dict:
        # It does not include alg by default because Microsoft Entra ID does not include it in its keys
        numbers = self._private_key.public_key().public_numbers()
        n, e = (_b64(number.to_bytes((number.bit_length() + 7) // 8, "big")) for number in (numbers.n, numbers.e))
        return {"kty": "RSA", "n": n, "e": e, "kid": self.kid, "use": "sig", **kwargs}

    def sign(self, claims: dict, algorithm: str = "RS256", **header: Any) -> str:
        # Built by hand to not depend on the library that verifies the tokens
        header = {"alg": algorithm, "typ": "JWT", "kid": self.kid, **header}
        unsigned = _unsigned_token({k: v for k, v in header.items() if v is not None}, claims)
        signature = self._private_key.sign(unsigned.encode(), padding.PKCS1v15(), self._HASHES[algorithm])
        return f"{unsigned}.{_b64(signature)}"


class FakeIdentityProvider:

    def __init__(self, *keys: dict):
        self.keys = list(keys)
        self.issuer = OPENID_URL
        self.failing_url = None
        self.requested_urls = []

    def get(self, url: str, **_: Any) -> requests.Response:
        self.requested_urls.append(url)
        ret = requests.Response()
        if url == self.failing_url:
            ret.status_code = 503
            body = {"error": "unavailable"}
        else:
            ret.status_code = 200
            body = {CONFIG_URL: {"issuer": self.issuer, "jwks_uri": JWKS_URL}, JWKS_URL: {"keys": self.keys}}[url]
        ret._content = json.dumps(body).encode()
        return ret


@pytest.fixture(scope="module", name="key")
def key_fixture() -> SigningKey:
    return SigningKey("key")


@pytest.fixture(scope="module", name="other_key")
def other_key_fixture() -> SigningKey:
    return SigningKey("other-key")


@pytest.fixture(name="idp")
def idp_fixture(key: SigningKey, monkeypatch: pytest.MonkeyPatch) -> FakeIdentityProvider:
    ret = FakeIdentityProvider(key.to_jwk())
    monkeypatch.setattr(requests, "get", ret.get)
    return ret


@pytest.fixture(name="auth")
def auth_fixture(idp: FakeIdentityProvider, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Any:
    # The module reads the configuration when it is imported
    env = {"OPENID_URL": OPENID_URL, "OPENID_CLIENT_ID": CLIENT_ID, **getattr(request, "param", {})}
    for name in ("MANIFEST_OPENID_URL", "OPENID_AUDIENCE"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return importlib.reload(importlib.import_module("gpt_agent.auth"))


@pytest.fixture(name="get_user")
def get_user_fixture(auth: Any) -> Callable[[Optional[str]], requests.Response]:
    app = FastAPI()

    @app.get("/user")
    async def get_user(user: str = Depends(auth.get_current_user)) -> str:
        return user

    # Unhandled exceptions have to reach the test as the 500 that a client would get
    client = TestClient(app, raise_server_exceptions=False)
    return lambda token: client.get("/user", headers={"Authorization": f"Bearer {token}"} if token else {})


def _claims(**kwargs: Any) -> dict:
    """Claims of a valid token, with the given changes. A claim is removed when its value is None."""
    ret = {"iss": OPENID_URL, "azp": CLIENT_ID, "aud": "account", "email": EMAIL, "exp": int(time.time()) + 300, **kwargs}
    return {k: v for k, v in ret.items() if v is not None}


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unsigned_token(header: dict, claims: dict) -> str:
    return ".".join(_b64(json.dumps(part).encode()) for part in (header, claims))


def _hs256_token(secret: bytes) -> str:
    # Built by hand because JWT libraries refuse to sign with some of these secrets
    unsigned = _unsigned_token({"alg": "HS256", "typ": "JWT", "kid": "key"}, _claims())
    return f"{unsigned}.{_b64(hmac.new(secret, unsigned.encode(), hashlib.sha256).digest())}"


def _assert_rejected(response: Any):
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_rs256_token_is_accepted(get_user, key):
    response = get_user(key.sign(_claims()))
    assert (response.status_code, response.json()) == (200, EMAIL)


def test_unique_name_is_used_when_there_is_no_email(get_user, key):
    response = get_user(key.sign(_claims(email=None, unique_name="azure@example.com")))
    assert (response.status_code, response.json()) == (200, "azure@example.com")


def test_missing_token_is_rejected(get_user):
    _assert_rejected(get_user(None))


def test_malformed_token_is_rejected(get_user):
    _assert_rejected(get_user("not-a-token"))


def test_expired_token_is_rejected(get_user, key):
    _assert_rejected(get_user(key.sign(_claims(exp=int(time.time()) - 300))))


def test_token_issued_by_a_provider_with_a_clock_ahead_is_accepted(get_user, key):
    assert get_user(key.sign(_claims(iat=int(time.time()) + 30))).status_code == 200


def test_id_token_is_rejected(get_user, key):
    _assert_rejected(get_user(key.sign(_claims(at_hash="c3ludGhldGljLWhhc2g"))))


def test_tampered_claims_are_rejected(get_user, key):
    header, _, signature = key.sign(_claims()).split(".")
    claims = _b64(json.dumps(_claims(email="admin@example.com")).encode())
    _assert_rejected(get_user(f"{header}.{claims}.{signature}"))


def test_token_signed_with_unknown_key_is_rejected(get_user, other_key):
    _assert_rejected(get_user(other_key.sign(_claims())))


@pytest.mark.parametrize("kid", [None, "", "other-key", 1, ["key"], {"key": "key"}])
def test_token_without_the_id_of_a_provider_key_is_rejected(get_user, key, kid):
    _assert_rejected(get_user(key.sign(_claims(), kid=kid)))


def test_key_with_algorithm_is_accepted(get_user, key, idp):
    idp.keys = [key.to_jwk(alg="RS256")]
    assert get_user(key.sign(_claims())).status_code == 200


@pytest.mark.parametrize("unusable_key", [
    {"kty": "RSA", "use": "enc", "alg": "RSA-OAEP"}, {"kty": "EC", "crv": "P-256", "x": "AA", "y": "AA"},
    {"kty": "unknown"}])
def test_keys_that_can_not_verify_tokens_are_ignored(get_user, key, other_key, idp, unusable_key):
    idp.keys = [other_key.to_jwk(**unusable_key), key.to_jwk()]
    assert get_user(key.sign(_claims())).status_code == 200


@pytest.mark.parametrize("secret", ["public_pem", "public_pem_crlf", "public_pkcs1_pem", "public_der", "public_jwk"])
def test_hs256_token_signed_with_public_key_is_rejected(get_user, key, secret):
    _assert_rejected(get_user(_hs256_token(getattr(key, secret))))


@pytest.mark.parametrize("algorithm", ["none", "None", "NONE", ""])
def test_unsigned_token_is_rejected(get_user, algorithm):
    _assert_rejected(get_user(_unsigned_token({"alg": algorithm, "typ": "JWT"}, _claims()) + "."))


def test_token_without_algorithm_is_rejected(get_user):
    _assert_rejected(get_user(_unsigned_token({"typ": "JWT"}, _claims()) + "."))


@pytest.mark.parametrize("algorithm", ["RS384", "RS512"])
def test_other_algorithms_are_rejected_even_with_a_known_key(get_user, key, algorithm):
    _assert_rejected(get_user(key.sign(_claims(), algorithm)))


@pytest.mark.parametrize("algorithm", ["RS384", "RS512"])
def test_other_algorithms_are_rejected_even_when_the_key_is_for_them(get_user, key, idp, algorithm):
    idp.keys = [key.to_jwk(alg=algorithm)]
    _assert_rejected(get_user(key.sign(_claims(), algorithm)))


def test_hs256_token_signed_with_a_symmetric_key_of_the_provider_is_rejected(get_user, idp):
    secret = b"synthetic-secret-of-32-bytes-or-more"
    idp.keys = [{"kty": "oct", "k": _b64(secret), "kid": "key"}]
    _assert_rejected(get_user(_hs256_token(secret)))


@pytest.mark.parametrize("issuer", [None, "", "http://idp.test/realms/other", OPENID_URL + "/"])
def test_token_from_other_issuer_is_rejected(get_user, key, issuer):
    _assert_rejected(get_user(key.sign(_claims(iss=issuer))))


@pytest.mark.parametrize("auth", [
    {"MANIFEST_OPENID_URL": "http://public.test/realms/test"},
    {"MANIFEST_OPENID_URL": "http://public.test/realms/test/"}], indirect=True)
@pytest.mark.parametrize("issuer, status", [
    ("http://public.test/realms/test", 200), (OPENID_URL, 200), ("http://public.test/realms/other", 401)])
def test_issuer_can_be_the_url_used_by_the_extension(get_user, key, issuer, status):
    assert get_user(key.sign(_claims(iss=issuer))).status_code == status


@pytest.mark.parametrize("issuer, client_claim, status", [
    (ENTRA_V2_ISSUER.format("tenant"), "azp", 200),
    (ENTRA_V1_ISSUER.format("tenant"), "appid", 200),
    (ENTRA_V2_ISSUER.format("other"), "azp", 401),
    (ENTRA_V1_ISSUER.format("other"), "appid", 401)])
def test_entra_id_tokens_have_to_be_from_the_configured_tenant(get_user, key, idp, issuer, client_claim, status):
    idp.issuer = ENTRA_V2_ISSUER.format("tenant")
    claims = _claims(**{"iss": issuer, "azp": None, client_claim: CLIENT_ID})
    assert get_user(key.sign(claims)).status_code == status


@pytest.mark.parametrize("issuer", [ENTRA_V1_ISSUER, ENTRA_V2_ISSUER])
def test_entra_id_without_a_specific_tenant_is_not_supported(get_user, key, idp, issuer):
    idp.issuer = ENTRA_V2_ISSUER.format("{tenantid}")
    _assert_rejected(get_user(key.sign(_claims(iss=issuer.format("tenant")))))


@pytest.mark.parametrize("claims", [
    {"azp": None}, {"azp": ""}, {"azp": "other"}, {"azp": None, "appid": "other"}, {"azp": "other", "appid": CLIENT_ID},
    {"azp": None, "aud": CLIENT_ID}])
def test_token_for_other_client_is_rejected(get_user, key, claims):
    _assert_rejected(get_user(key.sign(_claims(**claims))))


@pytest.mark.parametrize("auth", [{"OPENID_AUDIENCE": "api"}], indirect=True)
@pytest.mark.parametrize("audience, status", [("api", 200), (["account", "api"], 200), ("other", 401), ([], 401), (None, 401)])
def test_audience_is_validated_when_configured(get_user, key, audience, status):
    assert get_user(key.sign(_claims(aud=audience))).status_code == status


def test_client_is_required_to_enable_authentication(auth, monkeypatch):
    monkeypatch.delenv("OPENID_CLIENT_ID")
    with pytest.raises(KeyError, match="OPENID_CLIENT_ID"):
        importlib.reload(auth)


def test_keys_are_cached_between_requests(get_user, key, idp):
    for _ in range(3):
        assert get_user(key.sign(_claims())).status_code == 200
    assert idp.requested_urls == [CONFIG_URL, JWKS_URL]


def test_rejected_tokens_do_not_refresh_recent_keys(get_user, key, other_key, idp):
    get_user(key.sign(_claims()))
    for _ in range(3):
        _assert_rejected(get_user(other_key.sign(_claims())))
    assert len(idp.requested_urls) == 2


def test_rotated_key_is_accepted_after_refresh_period(get_user, auth, key, other_key, idp):
    get_user(key.sign(_claims()))
    idp.keys = [other_key.to_jwk()]
    auth.openid_config._last_update -= datetime.timedelta(minutes=6)
    assert get_user(other_key.sign(_claims())).status_code == 200
    _assert_rejected(get_user(key.sign(_claims())))


def test_other_algorithms_are_rejected_after_refreshing_keys(get_user, auth, key, other_key, idp):
    get_user(key.sign(_claims()))
    idp.keys = [other_key.to_jwk()]
    auth.openid_config._last_update -= datetime.timedelta(minutes=6)
    _assert_rejected(get_user(other_key.sign(_claims(), "RS512")))


@pytest.mark.parametrize("url", [CONFIG_URL, JWKS_URL])
def test_failed_key_update_is_not_cached(get_user, key, idp, url):
    idp.failing_url = url
    assert get_user(key.sign(_claims())).status_code == 500
    idp.failing_url = None
    assert get_user(key.sign(_claims())).status_code == 200


@pytest.mark.parametrize("keys", [[], [{"kty": "unknown"}], [{"kty": "oct", "k": _b64(b"synthetic-secret")}]])
def test_recovers_after_refresh_period_from_keys_that_can_not_verify_tokens(get_user, auth, key, idp, keys):
    idp.keys = keys
    _assert_rejected(get_user(key.sign(_claims())))
    idp.keys = [key.to_jwk()]
    auth.openid_config._last_update -= datetime.timedelta(minutes=6)
    assert get_user(key.sign(_claims())).status_code == 200
