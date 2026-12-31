"""Bounded, SSRF-resistant probes for user-configured OpenAI-compatible providers."""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import Engine, text

from cr_core.config import Settings
from cr_core.model_credentials import (
    ModelCredentialError,
    load_provider_credential,
    validate_model_api_key,
)
from cr_core.model_provider_settings import (
    PROVIDER_DEFAULTS,
    ModelProviderError,
    _require_provider,
)
from cr_core.tenancy import WorkspaceContext, workspace_session

MAX_RESPONSE_BYTES = 2 * 1024 * 1024
CONNECT_TIMEOUT_SECONDS = 4.0
TOTAL_TIMEOUT_SECONDS = 8.0


class ModelProviderProbeError(ValueError):
    def __init__(self, code: str, message: str, *, upstream_status: int | None = None):
        self.code = code
        self.message = message
        self.upstream_status = upstream_status
        super().__init__(code)


class ProbeModelProvider(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    base_url: str | None = Field(default=None, max_length=2048)
    api_key: SecretStr | None = Field(default=None, max_length=512)


@dataclass(frozen=True)
class ProbeOutcome:
    ok: bool
    code: str
    message: str
    models: tuple[str, ...] = ()
    upstream_status: int | None = None

    def public(self) -> dict:
        return {
            "ok": self.ok,
            "code": self.code,
            "message": self.message,
            "upstream_status": self.upstream_status,
            "models_count": len(self.models),
        }


def _blocked_address(address: str) -> bool:
    parsed = ipaddress.ip_address(address)
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        parsed = parsed.ipv4_mapped
    return not parsed.is_global


def validate_provider_base_url(value: str, *, resolve_dns: bool = True) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 2048:
        raise ModelProviderProbeError("model_base_url_invalid", "API 地址格式无效")
    if any(ord(char) < 33 or ord(char) == 127 for char in value):
        raise ModelProviderProbeError("model_base_url_invalid", "API 地址不能包含空格或控制字符")
    try:
        parsed = urlsplit(value.strip())
        port = parsed.port
    except ValueError:
        raise ModelProviderProbeError("model_base_url_invalid", "API 地址格式无效") from None
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ModelProviderProbeError("model_base_url_invalid", "API 地址仅支持 http 或 https")
    if parsed.username is not None or parsed.password is not None:
        raise ModelProviderProbeError("model_base_url_invalid", "API 地址不能包含用户名或密码")
    if parsed.query or parsed.fragment:
        raise ModelProviderProbeError("model_base_url_invalid", "API 地址不能包含查询参数或片段")
    if port is not None and not 1 <= port <= 65535:
        raise ModelProviderProbeError("model_base_url_invalid", "API 端口无效")
    hostname = parsed.hostname.rstrip(".")
    if not hostname:
        raise ModelProviderProbeError("model_base_url_invalid", "API 地址缺少主机名")
    try:
        literal = ipaddress.ip_address(hostname)
    except ValueError:
        literal = None
    if literal is not None and _blocked_address(str(literal)):
        raise ModelProviderProbeError("model_base_url_blocked", "API 地址不能指向内网或本机")
    if resolve_dns:
        try:
            resolved = socket.getaddrinfo(
                hostname,
                port or (443 if parsed.scheme == "https" else 80),
                type=socket.SOCK_STREAM,
            )
        except OSError:
            raise ModelProviderProbeError(
                "model_provider_network_error", "无法解析服务商域名"
            ) from None
        if not resolved:
            raise ModelProviderProbeError("model_provider_network_error", "无法解析服务商域名")
        if any(_blocked_address(item[4][0]) for item in resolved):
            raise ModelProviderProbeError("model_base_url_blocked", "API 地址不能指向内网或本机")
    normalized_host = hostname.lower()
    netloc = normalized_host
    if port is not None:
        netloc = f"{netloc}:{port}"
    path = parsed.path.rstrip("/")
    if not path:
        path = "/v1"
    return urlunsplit((parsed.scheme, netloc, path, "", ""))


def _saved_provider(
    engine: Engine,
    identity: WorkspaceContext,
    settings: Settings,
    provider: str,
    payload: ProbeModelProvider,
) -> tuple[str, str]:
    with workspace_session(engine, identity, read_only=True) as session:
        row = (
            session.execute(
                text(
                    """
                    SELECT base_url FROM user_model_provider_settings
                    WHERE workspace_id=:workspace AND owner_id=:actor AND provider=:provider
                    """
                ),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "provider": provider,
                },
            )
            .mappings()
            .one_or_none()
        )
    base_url = (
        payload.base_url
        or (row["base_url"] if row else None)
        or PROVIDER_DEFAULTS[provider]["base_url"]
    )
    if not base_url:
        raise ModelProviderError("model_provider_base_url_required")
    supplied_key = payload.api_key.get_secret_value().strip() if payload.api_key else ""
    if supplied_key:
        try:
            api_key = validate_model_api_key(supplied_key)
        except ModelCredentialError:
            raise ModelProviderError("model_api_key_invalid") from None
    else:
        try:
            api_key = load_provider_credential(engine, identity, settings, provider) or ""
        except ModelCredentialError as exc:
            raise ModelProviderError(exc.code) from None
    if not api_key:
        raise ModelProviderError("model_provider_key_required")
    return validate_provider_base_url(base_url), api_key


def _probe_models(base_url: str, api_key: str) -> ProbeOutcome:
    endpoint = base_url.rstrip("/") + "/models"
    timeout = httpx.Timeout(
        TOTAL_TIMEOUT_SECONDS,
        connect=CONNECT_TIMEOUT_SECONDS,
        read=TOTAL_TIMEOUT_SECONDS,
        write=CONNECT_TIMEOUT_SECONDS,
        pool=CONNECT_TIMEOUT_SECONDS,
    )
    try:
        with httpx.Client(
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Accept": "application/json",
                "Accept-Encoding": "identity",
            },
        ) as client:
            with client.stream("GET", endpoint) as response:
                status = response.status_code
                if status in {401, 403}:
                    return ProbeOutcome(
                        False,
                        "model_provider_unauthorized",
                        "密钥无效或已过期",
                        upstream_status=status,
                    )
                if status == 404:
                    return ProbeOutcome(
                        False,
                        "model_provider_endpoint_not_found",
                        "API 地址或模型路径错误",
                        upstream_status=status,
                    )
                if 300 <= status < 400:
                    return ProbeOutcome(
                        False,
                        "model_provider_redirect_rejected",
                        "服务商返回了不允许的地址跳转",
                        upstream_status=status,
                    )
                if status == 429:
                    return ProbeOutcome(
                        False,
                        "model_provider_rate_limited",
                        "服务商请求过于频繁，请稍后重试",
                        upstream_status=status,
                    )
                if status >= 500:
                    return ProbeOutcome(
                        False,
                        "model_provider_upstream_error",
                        "服务商暂时不可用",
                        upstream_status=status,
                    )
                if status != 200:
                    return ProbeOutcome(
                        False,
                        "model_provider_request_rejected",
                        "服务商拒绝了请求，请检查 API 地址与模型配置",
                        upstream_status=status,
                    )
                length = response.headers.get("Content-Length")
                if length and (
                    not length.isascii()
                    or not length.isdecimal()
                    or int(length) > MAX_RESPONSE_BYTES
                ):
                    return ProbeOutcome(
                        False,
                        "model_provider_response_too_large",
                        "服务商返回内容过大",
                        upstream_status=status,
                    )
                body = bytearray()
                for chunk in response.iter_raw(4096):
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        return ProbeOutcome(
                            False,
                            "model_provider_response_too_large",
                            "服务商返回内容过大",
                            upstream_status=status,
                        )
    except httpx.TimeoutException:
        return ProbeOutcome(
            False, "model_provider_timeout", "连接服务商超时，请检查网络或 API 地址"
        )
    except (httpx.HTTPError, OSError):
        return ProbeOutcome(
            False, "model_provider_network_error", "无法连接到服务商，请检查网络或 API 地址"
        )
    try:
        import json

        document = json.loads(body)
        items = document.get("data") if isinstance(document, dict) else None
        if not isinstance(items, list):
            raise ValueError
        models = tuple(
            dict.fromkeys(
                item["id"]
                for item in items
                if isinstance(item, dict)
                and isinstance(item.get("id"), str)
                and 0 < len(item["id"]) <= 200
            )
        )
    except (TypeError, ValueError, UnicodeError):
        return ProbeOutcome(
            False,
            "model_provider_invalid_response",
            "服务商返回的模型列表格式无效",
            upstream_status=200,
        )
    if not models:
        return ProbeOutcome(
            False, "model_provider_empty_models", "服务商没有返回可用模型", upstream_status=200
        )
    return ProbeOutcome(True, "model_provider_ok", "连接成功", models=models, upstream_status=200)


def probe_model_provider(
    engine: Engine,
    identity: WorkspaceContext,
    settings: Settings,
    provider: str,
    payload: ProbeModelProvider,
) -> ProbeOutcome:
    selected = _require_provider(provider)
    if selected == "platform":
        raise ModelProviderError("model_platform_probe_not_supported")
    base_url, api_key = _saved_provider(engine, identity, settings, selected, payload)
    return _probe_models(base_url, api_key)


def list_model_provider_models(
    engine: Engine,
    identity: WorkspaceContext,
    settings: Settings,
    provider: str,
    payload: ProbeModelProvider,
) -> list[str]:
    outcome = probe_model_provider(engine, identity, settings, provider, payload)
    if not outcome.ok:
        raise ModelProviderProbeError(
            outcome.code, outcome.message, upstream_status=outcome.upstream_status
        )
    return list(outcome.models)


__all__ = [
    "ModelProviderProbeError",
    "ProbeModelProvider",
    "ProbeOutcome",
    "list_model_provider_models",
    "probe_model_provider",
    "validate_provider_base_url",
]
