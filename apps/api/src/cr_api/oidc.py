"""Verify identity at the OIDC boundary before resolving a workspace."""

from dataclasses import dataclass, field
from hmac import compare_digest
from urllib.parse import urlsplit

import httpx
import jwt


class OIDCError(ValueError):
    """A provider or identity response could not be trusted."""


_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def trusted_url(value: str, *, allow_insecure_loopback: bool):
    """Parse a URL, allowing plain HTTP only for explicit local loopback use."""

    url = urlsplit(value)
    secure = url.scheme == "https" and bool(url.hostname)
    loopback = (
        allow_insecure_loopback
        and url.scheme == "http"
        and (url.hostname or "").lower() in _LOOPBACK_HOSTS
    )
    if url.username is not None or url.fragment or not (secure or loopback):
        raise ValueError("OIDC requires trusted HTTPS URLs")
    return url


@dataclass(frozen=True)
class OIDCProvider:
    issuer: str
    client_id: str
    client_secret: str = field(repr=False)
    token_endpoint: str
    jwks_uri: str
    redirect_uri: str
    allow_insecure_loopback: bool = False

    def __post_init__(self):
        for value in (self.issuer, self.token_endpoint, self.jwks_uri):
            trusted_url(value, allow_insecure_loopback=self.allow_insecure_loopback)
        callback = urlsplit(self.redirect_uri)
        secure = callback.scheme == "https" or (
            self.allow_insecure_loopback
            and callback.scheme == "http"
            and (callback.hostname or "").lower() in _LOOPBACK_HOSTS
        )
        if (
            not secure
            or not callback.hostname
            or callback.username is not None
            or self.redirect_uri != f"{callback.scheme}://{callback.netloc}/auth/callback"
        ):
            raise ValueError("OIDC requires a trusted HTTPS /auth/callback URI")
        if not self.client_id or not self.client_secret:
            raise ValueError("OIDC requires a confidential client")


@dataclass(frozen=True)
class OIDCSubject:
    issuer: str
    subject: str = field(repr=False)


async def exchange_code(
    client: httpx.AsyncClient,
    provider: OIDCProvider,
    *,
    code: str,
    verifier: str,
    nonce: str,
) -> OIDCSubject:
    """Exchange a code from a validated login attempt and verify the signed ID token."""
    try:
        response = await client.post(
            provider.token_endpoint,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": provider.redirect_uri,
            },
            auth=(provider.client_id, provider.client_secret),
            follow_redirects=False,
            timeout=5.0,
        )
        response.raise_for_status()
        token = response.json()["id_token"]
        if not isinstance(token, str) or len(token) > 16384:
            raise OIDCError("Invalid ID token")
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        if header.get("alg") != "RS256" or not isinstance(kid, str) or not kid:
            raise OIDCError("Unsupported ID token signature")
        response = await client.get(provider.jwks_uri, follow_redirects=False, timeout=5.0)
        response.raise_for_status()
        keys = [
            key
            for key in jwt.PyJWKSet.from_dict(response.json()).keys
            if key.key_id == kid
            and key.public_key_use in (None, "sig")
            and key.algorithm_name == "RS256"
        ]
        if len(keys) != 1:
            raise OIDCError("No unique signing key")
        claims = jwt.decode(
            token,
            keys[0].key,
            algorithms=["RS256"],
            audience=provider.client_id,
            issuer=provider.issuer,
            options={"require": ["iss", "sub", "aud", "exp", "iat", "nonce"]},
        )
        received_nonce = claims["nonce"]
        if (
            not nonce
            or not isinstance(received_nonce, str)
            or not compare_digest(nonce.encode(), received_nonce.encode())
        ):
            raise OIDCError("Login nonce mismatch")
        audience = claims["aud"]
        if ("azp" in claims or isinstance(audience, list) and len(audience) > 1) and (
            claims.get("azp") != provider.client_id
        ):
            raise OIDCError("Invalid authorized party")
        subject = claims["sub"]
        if (
            not isinstance(subject, str)
            or not subject.isascii()
            or not 0 < len(subject) <= 255
            or not subject.strip()
        ):
            raise OIDCError("Invalid subject")
    except (httpx.HTTPError, jwt.PyJWTError, KeyError, TypeError, ValueError):
        raise OIDCError("OIDC login verification failed") from None
    return OIDCSubject(provider.issuer, subject)
