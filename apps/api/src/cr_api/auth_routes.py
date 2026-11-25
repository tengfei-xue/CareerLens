"""OIDC browser entry points with a server-resolved workspace identity."""

import base64
from collections.abc import Awaitable, Callable
from hashlib import sha256
from urllib.parse import urlencode, urlsplit

import httpx
from cr_core.tenancy import WorkspaceContext
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from redis.exceptions import RedisError

from cr_api.auth_identity import IdentityProvisioningUnavailable
from cr_api.auth_sessions import (
    LOGIN_TTL_SECONDS,
    SESSION_TTL_SECONDS,
    AuthSessions,
    LoginRateLimitExceeded,
)
from cr_api.oidc import OIDCError, OIDCProvider, OIDCSubject, exchange_code

SESSION_COOKIE = "__Host-cr-session"
LOGIN_COOKIE = "__Host-cr-login"
COOKIE_OPTIONS = {"secure": True, "httponly": True, "samesite": "lax", "path": "/"}
AUTH_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


def auth_router(
    provider: OIDCProvider,
    authorization_endpoint: str,
    web_origin: str,
    sessions: AuthSessions,
    client: httpx.AsyncClient,
    resolve_identity: Callable[[OIDCSubject], Awaitable[WorkspaceContext | None]],
) -> APIRouter:
    web = urlsplit(web_origin)
    endpoint = urlsplit(authorization_endpoint)
    if (
        web.scheme != "https"
        or not web.hostname
        or web.username is not None
        or web_origin != f"https://{web.netloc}"
        or endpoint.scheme != "https"
        or not endpoint.hostname
        or endpoint.username is not None
        or endpoint.query
        or endpoint.fragment
    ):
        raise ValueError("Invalid OIDC browser configuration")

    router = APIRouter(prefix="/auth")

    @router.get("/login")
    async def login(request: Request):
        client_host = request.client.host if request.client is not None else ""
        try:
            attempt = await sessions.begin_login(client_host)
        except LoginRateLimitExceeded as error:
            return Response(
                status_code=429,
                headers={**AUTH_HEADERS, "Retry-After": str(error.retry_after)},
            )
        except (RedisError, RuntimeError):
            raise HTTPException(
                503,
                "Login temporarily unavailable",
                headers=AUTH_HEADERS,
            ) from None
        challenge = base64.urlsafe_b64encode(sha256(attempt.verifier.encode()).digest())
        query = urlencode(
            {
                "response_type": "code",
                "scope": "openid",
                "client_id": provider.client_id,
                "redirect_uri": provider.redirect_uri,
                "state": attempt.state,
                "nonce": attempt.nonce,
                "code_challenge": challenge.rstrip(b"=").decode(),
                "code_challenge_method": "S256",
            }
        )
        response = RedirectResponse(f"{authorization_endpoint}?{query}", headers=AUTH_HEADERS)
        response.set_cookie(
            LOGIN_COOKIE, attempt.state, max_age=LOGIN_TTL_SECONDS, **COOKIE_OPTIONS
        )
        return response

    @router.get("/callback")
    async def callback(request: Request):
        query = request.query_params
        state = query.get("state", "")
        code = query.get("code", "")
        if (
            "error" in query
            or not 0 < len(code) <= 4096
            or len(query.getlist("code")) != 1
            or len(query.getlist("state")) != 1
        ):
            return Response(status_code=400, headers=AUTH_HEADERS)
        try:
            attempt = await sessions.consume_login(state, request.cookies.get(LOGIN_COOKIE, ""))
            if attempt is None:
                return Response(status_code=400, headers=AUTH_HEADERS)
            subject = await exchange_code(
                client, provider, code=code, verifier=attempt.verifier, nonce=attempt.nonce
            )
            identity = await resolve_identity(subject)
            if identity is None:
                return Response(status_code=403, headers=AUTH_HEADERS)
            await sessions.revoke_session(request.cookies.get(SESSION_COOKIE, ""))
            token = await sessions.open_session(identity)
        except OIDCError:
            return Response(status_code=401, headers=AUTH_HEADERS)
        except IdentityProvisioningUnavailable:
            return Response(status_code=503, headers=AUTH_HEADERS)
        except RedisError:
            return Response(status_code=503, headers=AUTH_HEADERS)
        response = RedirectResponse(f"{web_origin}/", status_code=303, headers=AUTH_HEADERS)
        response.delete_cookie(LOGIN_COOKIE, **COOKIE_OPTIONS)
        response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_TTL_SECONDS, **COOKIE_OPTIONS)
        return response

    @router.post("/logout")
    async def logout(request: Request):
        if request.headers.get("origin") != web_origin:
            return Response(status_code=403, headers=AUTH_HEADERS)
        try:
            await sessions.revoke_session(request.cookies.get(SESSION_COOKIE, ""))
        except RedisError:
            return Response(status_code=503, headers=AUTH_HEADERS)
        response = Response(status_code=204, headers=AUTH_HEADERS)
        response.delete_cookie(SESSION_COOKIE, **COOKIE_OPTIONS)
        response.delete_cookie(LOGIN_COOKIE, **COOKIE_OPTIONS)
        return response

    return router
