"""BYOK model credentials, provider configuration and model probing endpoints."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

from cr_core.config import Settings
from cr_core.model_credentials import (
    ModelCredentialError,
    delete_model_credential,
    model_credential_status,
    save_model_credential,
)
from cr_core.model_provider_probe import (
    ModelProviderProbeError,
    ProbeModelProvider,
    list_model_provider_models,
    probe_model_provider,
)
from cr_core.model_provider_settings import (
    ModelProviderError,
    SaveModelProvider,
    get_model_providers,
    remove_model_provider_key,
    save_model_provider,
)
from cr_core.tenancy import WorkspaceContext
from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool


class SaveModelCredential(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    api_key: SecretStr = Field(min_length=8, max_length=512)


def create_model_settings_router(
    *,
    settings: Settings,
    engine: Engine,
    identity_for: Callable[[Request], WorkspaceContext],
    require_write: Callable[[Request, str | None], None],
    error: Callable[[Request, int, str, str], JSONResponse],
) -> APIRouter:
    router = APIRouter()

    def model_credential_failure(request: Request, exc: ModelCredentialError):
        statuses = {
            "model_api_key_invalid": (
                422,
                "MODEL_CREDENTIAL_INVALID",
                "Model key format is invalid",
            ),
            "model_provider_unavailable": (
                503,
                "MODEL_PROVIDER_UNAVAILABLE",
                "Model provider is unavailable",
            ),
            "model_provider_mismatch": (
                422,
                "MODEL_PROVIDER_MISMATCH",
                "Model provider does not match",
            ),
            "model_credential_key_unavailable": (
                503,
                "MODEL_CREDENTIAL_STORAGE_UNAVAILABLE",
                "Model credential storage is unavailable",
            ),
            "model_credential_key_invalid": (
                503,
                "MODEL_CREDENTIAL_STORAGE_UNAVAILABLE",
                "Model credential storage is unavailable",
            ),
            "model_credential_unreadable": (
                503,
                "MODEL_CREDENTIAL_UNREADABLE",
                "Stored model credential cannot be unlocked",
            ),
        }
        status, code, message = statuses.get(
            exc.code,
            (422, "MODEL_CREDENTIAL_INVALID", "Model credential is invalid"),
        )
        return error(request, status, code, message)

    def model_provider_failure(request: Request, exc: ModelProviderError):
        messages = {
            "model_provider_unavailable": (404, "模型服务商不存在"),
            "model_provider_revision_conflict": (409, "模型服务商配置已被其他位置更新"),
            "model_api_key_invalid": (422, "API Key 格式无效"),
            "model_provider_base_url_required": (422, "请填写服务商 API 地址"),
            "model_provider_active_model_required": (422, "请先获取模型列表并选择当前模型"),
            "model_provider_models_unavailable": (
                422,
                "暂时无法获取可用模型，请稍后重试或手动填写模型",
            ),
            "model_provider_key_required": (422, "请填写 API Key"),
            "model_platform_key_not_supported": (422, "平台默认模型不接受自定义密钥"),
            "model_platform_probe_not_supported": (422, "平台默认模型由部署环境管理"),
            "model_base_url_invalid": (422, "API 地址格式无效"),
            "model_base_url_blocked": (422, "API 地址不能指向内网或本机"),
            "model_provider_network_error": (422, "无法解析服务商域名"),
            "model_credential_key_unavailable": (503, "服务端尚未配置模型密钥加密密钥"),
            "model_credential_key_invalid": (503, "服务端模型密钥加密配置无效"),
            "model_credential_unreadable": (503, "已保存的模型密钥无法解密"),
        }
        status, message = messages.get(exc.code, (422, "模型服务商配置无效"))
        if exc.message:
            message = exc.message
        return error(request, status, exc.code.upper(), message)

    def model_provider_probe_failure(request: Request, exc: ModelProviderProbeError):
        if exc.code in {"model_base_url_invalid", "model_base_url_blocked"}:
            status = 422
        elif exc.code == "model_provider_timeout":
            status = 504
        else:
            status = 502
        return error(request, status, exc.code.upper(), exc.message)

    @router.get("/v1/settings/model-credential")
    async def read_model_credential(request: Request):
        try:
            return await run_in_threadpool(
                model_credential_status, engine, identity_for(request), settings
            )
        except ModelCredentialError as exc:
            return model_credential_failure(request, exc)

    @router.put("/v1/settings/model-credential")
    async def put_model_credential(
        payload: SaveModelCredential,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        try:
            return await run_in_threadpool(
                save_model_credential,
                engine,
                identity_for(request),
                settings,
                payload.api_key.get_secret_value(),
            )
        except ModelCredentialError as exc:
            return model_credential_failure(request, exc)

    @router.delete("/v1/settings/model-credential")
    async def remove_model_credential(
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        try:
            return await run_in_threadpool(
                delete_model_credential, engine, identity_for(request), settings
            )
        except ModelCredentialError as exc:
            return model_credential_failure(request, exc)

    @router.get("/v1/settings/model-providers")
    async def read_model_providers(request: Request):
        try:
            return await run_in_threadpool(
                get_model_providers, engine, identity_for(request), settings
            )
        except ModelProviderError as exc:
            return model_provider_failure(request, exc)

    @router.put("/v1/settings/model-providers/{provider}")
    async def put_model_provider(
        provider: str,
        payload: SaveModelProvider,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        try:
            return await run_in_threadpool(
                save_model_provider,
                engine,
                identity_for(request),
                settings,
                provider,
                payload,
            )
        except ModelProviderError as exc:
            return model_provider_failure(request, exc)

    @router.delete("/v1/settings/model-providers/{provider}/api-key")
    async def delete_model_provider_key(
        provider: str,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        try:
            return await run_in_threadpool(
                remove_model_provider_key,
                engine,
                identity_for(request),
                settings,
                provider,
            )
        except ModelProviderError as exc:
            return model_provider_failure(request, exc)

    @router.post("/v1/settings/model-providers/{provider}/test")
    async def test_model_provider(
        provider: str,
        request: Request,
        payload: ProbeModelProvider | None = None,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        try:
            outcome = await run_in_threadpool(
                probe_model_provider,
                engine,
                identity_for(request),
                settings,
                provider,
                payload or ProbeModelProvider(),
            )
            return outcome.public()
        except ModelProviderError as exc:
            return model_provider_failure(request, exc)
        except ModelProviderProbeError as exc:
            return model_provider_probe_failure(request, exc)

    async def read_or_refresh_provider_models(
        provider: str,
        request: Request,
        payload: ProbeModelProvider,
    ):
        try:
            models = await run_in_threadpool(
                list_model_provider_models,
                engine,
                identity_for(request),
                settings,
                provider,
                payload,
            )
            return {"provider": provider, "models": models}
        except ModelProviderError as exc:
            return model_provider_failure(request, exc)
        except ModelProviderProbeError as exc:
            return model_provider_probe_failure(request, exc)

    @router.get("/v1/settings/model-providers/{provider}/models")
    async def read_model_provider_models(provider: str, request: Request):
        return await read_or_refresh_provider_models(provider, request, ProbeModelProvider())

    @router.post("/v1/settings/model-providers/{provider}/models")
    async def refresh_model_provider_models(
        provider: str,
        request: Request,
        payload: ProbeModelProvider | None = None,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        return await read_or_refresh_provider_models(
            provider, request, payload or ProbeModelProvider()
        )

    return router
