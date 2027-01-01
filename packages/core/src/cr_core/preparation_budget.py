"""Operator-reviewed limits for one preparation and an owner's whole grant."""

from datetime import datetime
from typing import Mapping

from pydantic import BaseModel, ConfigDict, Field

from cr_core.config import Settings
from cr_core.research.ledger_json import canonical_sha256
from cr_core.research.model_planning import (
    CATEGORIES,
    ConsentConfig,
    ModelPrice,
    ModelQuota,
    reserved_cost,
)
from cr_core.research.model_providers import configured_route
from cr_core.research.preparation_batch_adapter import (
    ADAPTER_VERSION,
    PAYLOAD_VERSION,
    answer_batch_artifact_hashes,
)

# Peak, uncached rates. Source and units are recorded in the configuration guide.
PRICING_VERSION = "qiniu-flash-1214-peak-20270101"
PRICE = {
    "input_ceiling": 65536,
    "output_ceiling": 16384,
    "input_rate_micro": 2_000_000,
    "output_rate_micro": 8_000_000,
    "fixed_micro": 0,
    "rounding": "ceil_total_v1",
    "bounds_evidence_sha256": "16d91c7b199e4781e9b7f29b4d334b79aff7b04722b1206a710e221b73352b22",
}


class GrantTerms(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    requests: int = Field(default=100, ge=1, le=10_000)
    days: int = Field(default=30, ge=1, le=365)
    grant: int = Field(default=1, ge=1, le=999_999)

    def limits(self, quota: ModelQuota) -> dict[str, int]:
        return {key: value * self.requests for key, value in quota.model_dump().items()}


def preparation_defaults(settings: Settings) -> tuple[ConsentConfig, ModelQuota]:
    route = configured_route(settings.chat_provider, settings.chat_model)
    if (route.provider, route.model) != ("qiniu", "deepseek/deepseek-v4.1-flash-1214"):
        raise ValueError("preparation_pricing_unavailable")
    if settings.chat_base_url and settings.chat_base_url.rstrip("/") not in {
        route.url,
        route.url.removesuffix("/chat/completions"),
    }:
        raise ValueError("preparation_pricing_endpoint_mismatch")
    price = ModelPrice(
        pricing_version=PRICING_VERSION,
        pricing_sha256=canonical_sha256(PRICE),
        currency="CNY",
        input_micro_per_million=PRICE["input_rate_micro"],
        output_micro_per_million=PRICE["output_rate_micro"],
        fixed_micro=PRICE["fixed_micro"],
        rounding_rule=PRICE["rounding"],
        upper_bound_evidence_sha256=PRICE["bounds_evidence_sha256"],
        billing_output_ceiling=PRICE["output_ceiling"],
    )
    inputs = PRICE["input_ceiling"]
    outputs = min(PRICE["output_ceiling"], route.max_output_tokens)
    config = ConsentConfig(
        config_version="model-config-v3",
        provider=route.provider,
        model=route.model,
        adapter_version=ADAPTER_VERSION,
        payload_version=PAYLOAD_VERSION,
        report_schema="research-report-v1",
        thinking=route.thinking,
        max_tokens=outputs,
        max_output_tokens=outputs,
        max_request_bytes=65536,
        max_input_bytes=65536,
        max_response_bytes=262144,
        total_timeout_ms=300000,
        connect_timeout_ms=10000,
        io_timeout_ms=240000,
        max_evidence=10,
        max_evidence_bytes=16000,
        max_total_evidence_bytes=48000,
        allow_network=True,
        max_requests=1,
        consent_version="model-consent-v1",
        data_categories=CATEGORIES,
        **answer_batch_artifact_hashes(),
    )
    return config, ModelQuota(
        request_limit=1,
        input_token_limit=inputs,
        output_token_limit=outputs,
        cost_limit_micro=reserved_cost(inputs, outputs, price),
    )


def budget_summary(account: Mapping, quota: ModelQuota, now: datetime) -> dict:
    """Snapshot only. The ledger rechecks all four limits while reserving a call."""
    available = (
        account["cost_limit_micro"] - account["held_cost_micro"] - account["settled_cost_micro"]
    )
    remaining = min(
        (account["request_limit"] - account["requests_committed"]) // quota.request_limit,
        (account["input_token_limit"] - account["input_tokens_committed"])
        // quota.input_token_limit,
        (account["output_token_limit"] - account["output_tokens_committed"])
        // quota.output_token_limit,
        available // quota.cost_limit_micro,
    )
    if not account["enabled"] or account["blocked"] or account["breached"]:
        status = "blocked"
    elif now < account["valid_from"]:
        status = "pending"
    elif now >= account["expires_at"]:
        status = "expired"
    elif remaining < 1:
        status = "exhausted"
    else:
        status = "available"
    return {
        "status": status,
        "remaining": remaining if status == "available" else 0,
        "request_limit": account["request_limit"],
        "per_request_micro": quota.cost_limit_micro,
        "held_cost_micro": account["held_cost_micro"],
        "cost_limit_micro": account["cost_limit_micro"],
        "expires_at": account["expires_at"].isoformat(),
    }
