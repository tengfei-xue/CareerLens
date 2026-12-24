"""Single source of truth for chat-model provider routes.

Each route binds a provider/model pair to its stable endpoint id (the value the
durable ledger records), its fixed HTTPS URL, the reasoning mode the consent
contract pins, and the environment variable that holds its credential.
Everything else (consent Literals, transport URL, key lookup, provisioning
templates and the active-provider check) is derived from this table, so adding
or switching a provider is a one-entry change here plus a reviewed migration
that widens the database allowlist.

A route with ``key_env=None`` is historical: rows remain auditable but the
runtime never reads a credential for it, so it cannot start a new request.
Importing this module performs no network access and reads no credential.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Thinking = Literal["disabled", "medium"]


@dataclass(frozen=True)
class ChatModelRoute:
    provider: str
    model: str
    endpoint_id: str
    url: str
    thinking: Thinking
    key_env: str | None
    # Conservative output budget accepted together with a full preparation
    # payload. Provider model metadata can overstate the usable gateway limit.
    max_output_tokens: int
    # Preparation-only routes never accepted the historical profile payload.
    preparation_only: bool = True

    @property
    def wire_thinking(self) -> dict[str, str]:
        return {"type": "disabled" if self.thinking == "disabled" else "enabled"}


CHAT_MODEL_ROUTES: tuple[ChatModelRoute, ...] = (
    ChatModelRoute(
        provider="deepseek",
        model="deepseek-flash",
        endpoint_id="deepseek-beta-chat-completions",
        url="https://api.deepseek.com/beta/chat/completions",
        thinking="disabled",
        key_env=None,
        max_output_tokens=8192,
        preparation_only=False,
    ),
    ChatModelRoute(
        provider="zhipu",
        model="glm-5.3-flash",
        endpoint_id="zhipu-paas-chat-completions",
        url="https://open.bigmodel.cn/api/paas/v4/chat/completions",
        thinking="medium",
        key_env="ZHIPU_API_KEY",
        max_output_tokens=65536,
    ),
    ChatModelRoute(
        provider="qiniu",
        model="deepseek/deepseek-v4.1-flash-1017",
        endpoint_id="qiniu-openai-chat-completions",
        url="https://api.qnaigc.com/v1/chat/completions",
        thinking="disabled",
        key_env="QINIU_API_KEY",
        max_output_tokens=16384,
    ),
    # The ledger records this reviewed route. The user's selected provider,
    # model, base URL, and encrypted key are resolved only at execution time.
    ChatModelRoute(
        provider="custom",
        model="byok-openai-compatible",
        endpoint_id="byok-openai-compatible-chat-completions",
        url="https://byok.invalid/v1/chat/completions",
        thinking="disabled",
        key_env=None,
        max_output_tokens=65536,
    ),
)

# New plans are admitted only for this provider unless CR_CHAT_MODEL_PROVIDER says otherwise.
DEFAULT_CHAT_PROVIDER = "qiniu"

_BY_PAIR = {(route.provider, route.model): route for route in CHAT_MODEL_ROUTES}
_BY_MODEL = {route.model: route for route in CHAT_MODEL_ROUTES}
_BY_PROVIDER = {route.provider: route for route in CHAT_MODEL_ROUTES}
if not len(_BY_PAIR) == len(_BY_MODEL) == len(_BY_PROVIDER) == len(CHAT_MODEL_ROUTES):
    raise RuntimeError("chat model routes must be unique by provider and by model")

PROVIDERS: tuple[str, ...] = tuple(route.provider for route in CHAT_MODEL_ROUTES)
MODELS: tuple[str, ...] = tuple(route.model for route in CHAT_MODEL_ROUTES)
ENDPOINT_IDS: tuple[str, ...] = tuple(route.endpoint_id for route in CHAT_MODEL_ROUTES)


def route_for(provider: str, model: str) -> ChatModelRoute | None:
    return _BY_PAIR.get((provider, model))


def route_for_model(model: str) -> ChatModelRoute | None:
    return _BY_MODEL.get(model)


def route_for_provider(provider: str) -> ChatModelRoute | None:
    return _BY_PROVIDER.get(provider)


def active_route(provider: str | None) -> ChatModelRoute:
    """The configured provider, which must exist and be able to authorize requests."""
    route = route_for_provider(provider or DEFAULT_CHAT_PROVIDER)
    if route is None or route.key_env is None:
        raise ValueError("chat_model_provider_invalid")
    return route
