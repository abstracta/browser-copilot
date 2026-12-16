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
import rsa
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from jose import jwk, jwt

OPENID_URL = "http://idp.test/realms/test"
CONFIG_URL = OPENID_URL + "/.well-known/openid-configuration"
JWKS_URL = OPENID_URL + "/certs"
EMAIL = "user@example.com"


class SigningKey:
    """Synthetic RSA key, generated for each test run."""

    def __init__(self, kid: str):
        self.kid = kid
        public_key, private_key = rsa.newkeys(2048)
        self.private_pem = private_key.save_pkcs1().decode()
        self._public_key = jwk.construct(public_key.save_pkcs1().decode(), "RS256")
        self.public_pem = self._public_key.to_pem()
        self.public_der = base64.b64decode(b"".join(self.public_pem.splitlines()[1:-1]))

    def to_jwk(self) -> dict:
        ret = {k: v.decode() if isinstance(v, bytes) else v for k, v in self._public_key.to_dict().items()}
        # Microsoft Entra ID does not include alg in its keys
        del ret["alg"]
        return {**ret, "kid": self.kid, "use": "sig"}

    def sign(self, claims: dict, algorithm: str = "RS256") -> str:
        return jwt.encode(claims, self.private_pem, algorithm=algorithm, headers={"kid": self.kid})


class FakeIdentityProvider:

    def __init__(self, *keys: dict):
        self.keys = list(keys)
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
            body = {CONFIG_URL: {"jwks_uri": JWKS_URL}, JWKS_URL: {"keys": self.keys}}[url]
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
def auth_fixture(idp: FakeIdentityProvider, monkeypatch: pytest.MonkeyPatch) -> Any:
    # The module reads the configuration when it is imported
    monkeypatch.setenv("OPENID_URL", OPENID_URL)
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
    return {"email": EMAIL, "exp": int(time.time()) + 300, **kwargs}


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unsigned_token(header: dict, claims: dict) -> str:
    return ".".join(_b64(json.dumps(part).encode()) for part in (header, claims))


def _hs256_token(secret: bytes) -> str:
    # Built by hand because jose refuses to sign with some of these secrets
    unsigned = _unsigned_token({"alg": "HS256", "typ": "JWT", "kid": "key"}, _claims())
    return f"{unsigned}.{_b64(hmac.new(secret, unsigned.encode(), hashlib.sha256).digest())}"


def _assert_rejected(response: Any):
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_rs256_token_is_accepted(get_user, key):
    response = get_user(key.sign(_claims()))
    assert (response.status_code, response.json()) == (200, EMAIL)


def test_unique_name_is_used_when_there_is_no_email(get_user, key):
    claims = _claims(unique_name="azure@example.com")
    del claims["email"]
    response = get_user(key.sign(claims))
    assert (response.status_code, response.json()) == (200, "azure@example.com")


def test_missing_token_is_rejected(get_user):
    _assert_rejected(get_user(None))


def test_malformed_token_is_rejected(get_user):
    _assert_rejected(get_user("not-a-token"))


def test_expired_token_is_rejected(get_user, key):
    _assert_rejected(get_user(key.sign(_claims(exp=int(time.time()) - 300))))


def test_tampered_claims_are_rejected(get_user, key):
    header, _, signature = key.sign(_claims()).split(".")
    claims = _b64(json.dumps(_claims(email="admin@example.com")).encode())
    _assert_rejected(get_user(f"{header}.{claims}.{signature}"))


def test_token_signed_with_unknown_key_is_rejected(get_user, other_key):
    _assert_rejected(get_user(other_key.sign(_claims())))


@pytest.mark.parametrize("secret", ["public_pem", "public_der"])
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


def test_recovers_after_refresh_period_from_keys_that_can_not_verify_tokens(get_user, auth, key, idp):
    idp.keys = [{"kty": "oct", "k": _b64(b"synthetic-secret")}]
    _assert_rejected(get_user(key.sign(_claims())))
    idp.keys = [key.to_jwk()]
    auth.openid_config._last_update -= datetime.timedelta(minutes=6)
    assert get_user(key.sign(_claims())).status_code == 200
