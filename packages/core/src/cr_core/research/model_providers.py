"""Single source of truth for chat-model provider routes.

Each route binds a provider/model pair to its stable endpoint id (the value the
durable ledger records), its fixed HTTPS URL, and the reasoning mode the consent
contract pins. Everything else (consent Literals, transport URL, key lookup,
provisioning templates and the active-provider check) is derived from this table,
so adding or switching a provider is a one-entry change here plus a reviewed
migration that widens the database allowlist.

Credentials are deliberately not part of the table: the platform-side key comes
from the generic ``chat_api_key`` setting, while BYOK requests carry their own
encrypted key. Importing this module performs no network access and reads no
credential.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal

Thinking = Literal["disabled", "medium"]


@dataclass(frozen=True)
class ChatModelRoute:
    provider: str
    model: str
    endpoint_id: str
    url: str
    thinking: Thinking
    # Conservative output budget accepted together with a full preparation
    # payload. Provider model metadata can overstate the usable gateway limit.
    max_output_tokens: int
    # Preparation-only routes never accepted the historical profile payload.
    preparation_only: bool = True

    @property
    def wire_thinking(self) -> dict[str, str]:
        return {"type": "disabled" if self.thinking == "disabled" else "enabled"}


_DEFAULT_ROUTES: tuple[ChatModelRoute, ...] = (
    ChatModelRoute(
        provider="deepseek",
        model="deepseek-flash",
        endpoint_id="deepseek-beta-chat-completions",
        url="https://api.deepseek.com/beta/chat/completions",
        thinking="disabled",
        max_output_tokens=8192,
        preparation_only=False,
    ),
    ChatModelRoute(
        provider="zhipu",
        model="glm-5.3-flash",
        endpoint_id="zhipu-paas-chat-completions",
        url="https://open.bigmodel.cn/api/paas/v4/chat/completions",
        thinking="medium",
        max_output_tokens=65536,
    ),
    ChatModelRoute(
        provider="qiniu",
        model="deepseek/deepseek-v4.1-flash-1017",
        endpoint_id="qiniu-openai-chat-completions",
        url="https://api.qnaigc.com/v1/chat/completions",
        thinking="disabled",
        max_output_tokens=16384,
    ),
    # The ledger records this route. Each pending plan separately binds the
    # user's provider, model, URL and settings revision without storing a key.
    ChatModelRoute(
        provider="custom",
        model="byok-openai-compatible",
        endpoint_id="byok-openai-compatible-chat-completions",
        url="https://byok.invalid/v1/chat/completions",
        thinking="disabled",
        max_output_tokens=65536,
    ),
)

# Fallback used when no provider is configured. Every route above is a reviewed
# endpoint, and chat_provider selects which one new plans are admitted for.
DEFAULT_CHAT_PROVIDER = "qiniu"

_BY_PROVIDER = {route.provider: route for route in _DEFAULT_ROUTES}
# A provider can serve multiple reviewed model revisions at the same endpoint.
# Keep the default stable for installations without an explicit chat_model.
CHAT_MODEL_ROUTES = (
    *_DEFAULT_ROUTES,
    replace(_BY_PROVIDER["qiniu"], model="deepseek/deepseek-v4.1-flash-1214"),
)
_BY_PAIR = {(route.provider, route.model): route for route in CHAT_MODEL_ROUTES}
_BY_MODEL = {route.model: route for route in CHAT_MODEL_ROUTES}
if len(_BY_PROVIDER) != len(_DEFAULT_ROUTES) or len(_BY_MODEL) != len(CHAT_MODEL_ROUTES):
    raise RuntimeError("chat model names and provider defaults must be unique")

PROVIDERS: tuple[str, ...] = tuple(_BY_PROVIDER)
MODELS: tuple[str, ...] = tuple(_BY_MODEL)
ENDPOINT_IDS: tuple[str, ...] = tuple(route.endpoint_id for route in _DEFAULT_ROUTES)


def route_for(provider: str, model: str) -> ChatModelRoute | None:
    return _BY_PAIR.get((provider, model))


def route_for_model(model: str) -> ChatModelRoute | None:
    return _BY_MODEL.get(model)


def route_for_provider(provider: str) -> ChatModelRoute | None:
    return _BY_PROVIDER.get(provider)


def active_route(provider: str | None) -> ChatModelRoute:
    """The configured provider, which must exist and be able to authorize requests."""
    route = route_for_provider(provider or DEFAULT_CHAT_PROVIDER)
    if route is None:
        raise ValueError("chat_model_provider_invalid")
    return route


def configured_route(provider: str, model: str | None) -> ChatModelRoute:
    """Resolve an omitted revision the same way at consent and dispatch."""
    route = active_route(provider) if model is None else route_for(provider, model)
    if route is None:
        raise ValueError("chat_model_revision_invalid")
    return route
