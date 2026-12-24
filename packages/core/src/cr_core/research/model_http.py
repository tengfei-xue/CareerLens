"""Single explicit chat-model HTTP request; imports never access keys or network."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import ssl

import httpx

from cr_core.research.generation import GenerationConfig, GenerationError
from cr_core.research.model_providers import route_for_model

logger = logging.getLogger(__name__)


def _http_error_category(body: bytes) -> str:
    try:
        payload = json.loads(body.decode("utf-8"))
        error = payload.get("error", payload) if isinstance(payload, dict) else {}
        values = (
            error.get(key)
            for key in ("code", "type", "param", "message")
            if isinstance(error, dict)
        )
        diagnostic = " ".join(str(value) for value in values if value is not None).casefold()
        if isinstance(error, dict):
            safe_fields = {
                key: (
                    value[:64]
                    if isinstance(value, str)
                    and re.fullmatch(r"[A-Za-z0-9_.:/-]{1,64}", value)
                    else None
                )
                for key in ("code", "type", "param")
                for value in (error.get(key),)
            }
            logger.warning(
                "model_http_rejected status=400 code=%s type=%s param=%s",
                safe_fields["code"],
                safe_fields["type"],
                safe_fields["param"],
            )
    except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
        diagnostic = ""
    if any(term in diagnostic for term in ("context length", "context_length", "too long")):
        return "context_length"
    if "max_tokens" in diagnostic or "max tokens" in diagnostic:
        return "max_tokens"
    if any(term in diagnostic for term in ("quota", "balance", "billing")):
        return "account"
    if any(term in diagnostic for term in ("content filter", "content_filter", "safety")):
        return "content_filter"
    if any(term in diagnostic for term in ("model not found", "model_not_found", "unsupported model")):
        return "model"
    if any(term in diagnostic for term in ("invalid", "parameter", "request")):
        return "invalid_request"
    return "other"


def _route(model: str) -> tuple[str, str]:
    route = route_for_model(model)
    if route is None:
        raise GenerationError("model_config_invalid", outcome="not_sent")
    return route.provider, route.url


class DeepSeekHTTPTransport:
    """Fixed provider endpoint, no caller/model-selected URL or automatic replay.

    Async cancellation bounds the whole network operation, including DNS/connect,
    writes, headers and slow-drip body. The caller owns the event loop. Cancellation
    after entering the request may leave the provider outcome/cost unknown.
    """

    def __init__(self):
        # Explicit construction loads platform CA roots once; it performs no
        # networking or credential read. Avoid blocking TLS setup inside the
        # event loop's short, cancellable per-request deadline.
        self._tls = ssl.create_default_context()

    async def send(self, payload: bytes, config: GenerationConfig) -> bytes:
        if not config.allow_network:
            payload = None
            raise GenerationError("model_network_disabled", outcome="not_sent")
        if config.api_key is None:
            payload = None
            raise GenerationError("model_key_required", outcome="not_sent")
        key = config.api_key.get_secret_value()
        if not key or len(key) > 4096 or any(not 33 <= ord(char) <= 126 for char in key):
            key = payload = None
            raise GenerationError("model_key_invalid", outcome="not_sent")
        if not isinstance(payload, bytes) or len(payload) > config.max_request_bytes:
            key = payload = None
            raise GenerationError("model_input_too_large", outcome="not_sent")
        # Configurable limits are capped by the outer, absolute async deadline.
        timeout = httpx.Timeout(
            connect=min(config.connect_timeout, config.total_timeout),
            # Inference may spend substantial time reasoning before the first
            # response headers. The absolute request deadline still bounds all
            # phases, so a shorter per-read timeout only truncates that work.
            read=config.total_timeout,
            write=min(config.io_timeout, config.total_timeout),
            pool=min(config.connect_timeout, config.total_timeout),
        )
        stage = "before_headers"
        provider, endpoint = _route(config.route_model or config.model)
        if config.endpoint_url is not None:
            endpoint = config.endpoint_url
        failure: GenerationError | asyncio.CancelledError
        try:
            async with asyncio.timeout(config.total_timeout):
                async with httpx.AsyncClient(
                    transport=httpx.AsyncHTTPTransport(
                        retries=0, trust_env=False, verify=self._tls
                    ),
                    timeout=timeout,
                    follow_redirects=False,
                    trust_env=False,
                ) as client:
                    async with client.stream(
                        "POST",
                        endpoint,
                        content=payload,
                        headers={
                            "Authorization": "Bearer " + key,
                            "Content-Type": "application/json",
                            "Accept": "application/json",
                            "Accept-Encoding": "identity",
                        },
                    ) as response:
                        stage = "response_body"
                        if response.status_code != 200:
                            # Only reduce bounded structured fields to a fixed category. The
                            # provider body is never retained, logged, or returned.
                            status = response.status_code
                            if status == 400:
                                body = bytearray()
                                async for chunk in response.aiter_raw(chunk_size=512):
                                    if len(body) + len(chunk) > 4096:
                                        break
                                    body.extend(chunk)
                                failure_stage = (
                                    f"model_http_400_{_http_error_category(bytes(body))}"
                                )
                            elif status in {401, 403, 404, 408, 409, 413, 422, 429}:
                                failure_stage = f"model_http_{status}"
                            elif status >= 500:
                                failure_stage = "model_http_5xx"
                            else:
                                failure_stage = "model_http_other"
                            raise GenerationError(
                                "model_http_error",
                                outcome="unknown" if status >= 500 else "rejected",
                                safe_failure_stage=failure_stage,
                            )
                        if (
                            response.headers.get("Content-Encoding", "identity").lower()
                            != "identity"
                        ):
                            raise GenerationError("model_response_encoding", outcome="rejected")
                        content_type = response.headers.get("Content-Type", "").split(";", 1)[0]
                        if content_type.strip().lower() != "application/json":
                            raise GenerationError("model_response_type", outcome="rejected")
                        length = response.headers.get("Content-Length")
                        if length is not None:
                            if not length.isascii() or not length.isdecimal():
                                raise GenerationError("model_response_framing", outcome="rejected")
                            if len(length) > 10 or int(length) > config.max_response_bytes:
                                raise GenerationError(
                                    "model_response_too_large", outcome="rejected"
                                )
                        data = bytearray()
                        async for chunk in response.aiter_raw(chunk_size=4096):
                            if len(data) + len(chunk) > config.max_response_bytes:
                                raise GenerationError(
                                    "model_response_too_large", outcome="rejected"
                                )
                            data.extend(chunk)
                        return bytes(data)
        except GenerationError as exc:
            failure = GenerationError(
                exc.code,
                outcome=exc.outcome,
                safe_failure_stage=exc.safe_failure_stage,
                safe_failure_value=exc.safe_failure_value,
            )
        except TimeoutError:
            # `asyncio.timeout` converts its own expiry into TimeoutError. It
            # must be classified as a deadline, not as an external cancel:
            # the old order swallowed it as CancelledError and logged a
            # misleading "request cancelled" while the deadline was the cause.
            logger.warning("model_deadline_exceeded provider=%s stage=%s", provider, stage)
            failure = GenerationError("model_timeout_unknown", outcome="unknown")
        except asyncio.CancelledError:
            logger.warning("model_request_cancelled provider=%s stage=%s", provider, stage)
            failure = asyncio.CancelledError()
        except httpx.TimeoutException as exc:
            if isinstance(exc, httpx.ConnectTimeout):
                stage = "connect"
                # A connect deadline expires before any request byte reaches the
                # provider, so the call was never sent and is safe to retry.
                # Classifying it as unknown would park the run in reconciling
                # forever on a single network blip.
                failure = GenerationError("model_connect_timeout", outcome="not_sent")
                logger.warning(
                    "model_transport_timeout provider=%s stage=%s code=%s",
                    provider,
                    stage,
                    failure.code,
                )
            else:
                if isinstance(exc, httpx.PoolTimeout):
                    stage = "connection_pool"
                elif isinstance(exc, httpx.WriteTimeout):
                    stage = "request_write"
                elif isinstance(exc, httpx.ReadTimeout) and stage == "before_headers":
                    stage = "response_headers"
                logger.warning("model_transport_timeout provider=%s stage=%s", provider, stage)
                # A request that got as far as the socket is conservatively
                # unknown; no automatic replay.
                failure = GenerationError("model_timeout_unknown", outcome="unknown")
        except (httpx.HTTPError, OSError):
            failure = GenerationError("model_result_unknown", outcome="unknown")
        finally:
            key = payload = client = response = data = chunk = content_type = length = None
        # Raise outside the handler so the HTTP library's request and frames
        # cannot be reached through the public exception's context.
        raise failure from None
