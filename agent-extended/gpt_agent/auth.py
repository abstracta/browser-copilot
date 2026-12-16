import datetime
import os
import re
import traceback
from typing import Optional, Annotated, Any

import jwt
import requests
from fastapi import Depends, HTTPException, status
from fastapi.security import OpenIdConnect
from fastapi.security.utils import get_authorization_scheme_param
from starlette.requests import Request

# Keycloak and Microsoft Entra ID sign tokens with RS256 by default. If your identity provider uses
# another algorithm, change it here, but only include asymmetric ones (never HS*): tokens are
# verified with the public keys of the provider.
SIGNING_ALGORITHMS = ["RS256"]


def _build_auth_exception() -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, headers={"WWW-Authenticate": "Bearer"})


class BearerOpenIdConnect(OpenIdConnect):

    async def __call__(self, request: Request) -> Optional[str]:
        authorization = request.headers.get("Authorization")
        scheme, param = get_authorization_scheme_param(authorization)
        if not authorization or scheme.lower() != "bearer":
            raise _build_auth_exception()
        return param


class OpenIdConfig:

    def __init__(self, url: str):
        self.url = url
        self.issuers = []
        self._last_update = None
        self._keys = None

    def get_updated_keys(self, period: datetime.timedelta) -> Any:
        if self._last_update is None or datetime.datetime.utcnow() - self._last_update > period:
            self._update_keys()
        return self._keys

    def _update_keys(self):
        config_resp = requests.get(self.url)
        config_resp.raise_for_status()
        config = config_resp.json()
        ret_resp = requests.get(config['jwks_uri'])
        ret_resp.raise_for_status()
        self.issuers = self._find_issuers(config['issuer'])
        self._keys = ret_resp.json()
        # Only set after a successful update, so a failed one is retried in the next request
        self._last_update = datetime.datetime.utcnow()

    @staticmethod
    def _find_issuers(issuer: str) -> list[str]:
        ret = [issuer]
        # The issuer may depend on the URL used to get the token, and the extension uses this one when
        # it can not access the provider through the same URL as the agent (e.g.: docker-compose.yml)
        manifest_openid_url = os.getenv("MANIFEST_OPENID_URL")
        if manifest_openid_url:
            # The extension accepts the URL with or without a final slash, but the issuer has to match exactly
            ret += [manifest_openid_url, manifest_openid_url.rstrip("/")]
        # Microsoft Entra ID may issue v1.0 access tokens, which have a different issuer, even when
        # they are requested to the v2.0 endpoint
        entra_tenant = re.fullmatch(r"https://login\.microsoftonline\.com/([^/]+)/v2\.0", issuer)
        if entra_tenant:
            ret.append(f"https://sts.windows.net/{entra_tenant.group(1)}/")
        return ret


openid_url = os.getenv("OPENID_URL")
if openid_url is not None:
    config_url = openid_url + "/.well-known/openid-configuration"
    openid_config = OpenIdConfig(config_url)
    openid_client_id = os.environ["OPENID_CLIENT_ID"]
    openid_audience = os.getenv("OPENID_AUDIENCE")
    auth_scheme = BearerOpenIdConnect(openIdConnectUrl=config_url)
else:
    openid_config = None
    auth_scheme = lambda: None


def _decode_token(token: str) -> dict:
    openid_keys = openid_config.get_updated_keys(datetime.timedelta(days=1))
    try:
        return _verify_token(token, openid_keys)
    except jwt.PyJWTError as e:
        new_keys = openid_config.get_updated_keys(datetime.timedelta(minutes=5))
        if new_keys == openid_keys:
            raise e
        return _verify_token(token, new_keys)


def _verify_token(token: str, openid_keys: Any) -> dict:
    key_id = jwt.get_unverified_header(token).get("kid")
    try:
        key = jwt.PyJWKSet.from_dict(openid_keys)[key_id]
    except KeyError:
        raise jwt.InvalidTokenError("Unknown signing key")
    # aud is checked in _validate_claims. iat is not checked because tokens that were just issued would be
    # rejected when the clock of the identity provider is slightly ahead
    options = {"verify_aud": False, "verify_iat": False}
    return jwt.decode(token, key, algorithms=SIGNING_ALGORITHMS, options=options)


def _validate_claims(claims: dict):
    # Only ID tokens have this claim, and they are not meant to give access to an API
    if "at_hash" in claims:
        raise jwt.InvalidTokenError("ID tokens are not accepted")
    if claims.get("iss") not in openid_config.issuers:
        raise jwt.InvalidTokenError("Invalid issuer")
    # Check the client that requested the token (appid in Microsoft Entra ID v1.0 tokens) since, by
    # default, aud does not identify the copilot: Keycloak does not include the client in it, and
    # Microsoft Entra ID uses the ID of the API
    if (claims.get("azp") or claims.get("appid")) != openid_client_id:
        raise jwt.InvalidTokenError("Invalid client")
    if openid_audience:
        audience = claims.get("aud")
        if openid_audience not in (audience if isinstance(audience, list) else [audience]):
            raise jwt.InvalidTokenError("Invalid audience")


async def get_current_user(token: Annotated[Optional[str], Depends(auth_scheme)]) -> str:
    if openid_url is None:
        return ""
    try:
        payload = _decode_token(token)
        _validate_claims(payload)
        username = payload.get("email")
        # In Azure Authentication we haven't been able to get email attribute, but it is contained
        # in this attribute
        if username is None:
            username = payload.get("unique_name")
        if username is None:
            raise _build_auth_exception()
        return username
    except jwt.PyJWTError as e:
        traceback.print_exception(e)
        raise _build_auth_exception()
