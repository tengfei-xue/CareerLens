"""Internal v2 consent contracts. No environment, credentials, HTTP or public entry point."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BeforeValidator, Field, model_validator

from cr_core.research.answer_batches import PreparationAnswerBatch, validate_answer_batches
from cr_core.research.answer_round import PreparationAnswerRound
from cr_core.research.ledger_json import canonical_bytes, canonical_sha256
from cr_core.research.planning import PlanContent, PlanningModel, PreparationBinding, ProfileInput

MAX_INT = 2**63 - 1
UInt = Annotated[int, Field(ge=0, le=MAX_INT)]
Positive = Annotated[int, Field(ge=1, le=MAX_INT)]
One = Annotated[int, Field(ge=1, le=1)]
Sha = Annotated[str, Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")]
UuidText = Annotated[
    str,
    Field(
        min_length=36,
        max_length=36,
        pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    ),
]
CATEGORIES = ["profile_facts", "job_description", "research_questions", "sealed_source_evidence"]
ModelProvider = Literal["deepseek", "siliconflow"]
ModelName = Literal["deepseek-flash", "deepseek-ai/DeepSeek-V4.1-Flash"]
ModelEndpoint = Literal["deepseek-beta-chat-completions", "siliconflow-chat-completions"]
_MODEL_ROUTES = {
    ("deepseek", "deepseek-flash"): ("deepseek-beta-chat-completions", "disabled"),
    ("siliconflow", "deepseek-ai/DeepSeek-V4.1-Flash"): ("siliconflow-chat-completions", "medium"),
}
PayloadVersion = Literal[
    "profile-report-payload-v2",
    "preparation-report-payload-v3",
    "preparation-report-payload-v4",
    "preparation-report-payload-v5",
]
AdapterVersion = Literal[
    "deepseek-strict-profile-report-v2",
    "deepseek-strict-preparation-report-v3",
    "deepseek-strict-preparation-report-v4",
    "deepseek-strict-preparation-report-v5",
]


def _adapter_pair(payload: str, adapter: str) -> bool:
    return (payload, adapter) in {
        ("profile-report-payload-v2", "deepseek-strict-profile-report-v2"),
        ("preparation-report-payload-v3", "deepseek-strict-preparation-report-v3"),
        ("preparation-report-payload-v4", "deepseek-strict-preparation-report-v4"),
        ("preparation-report-payload-v5", "deepseek-strict-preparation-report-v5"),
    }


def _version(value: str) -> str:
    if not value.strip() or value != value.strip() or "\x00" in value:
        raise ValueError("model_version_invalid")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise ValueError("model_version_invalid") from None
    return value


def _timestamp(value: str) -> str:
    try:
        datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("model_time_invalid") from None
    return value


Version = Annotated[str, Field(min_length=1, max_length=128), AfterValidator(_version)]
Timestamp = Annotated[
    str,
    Field(
        min_length=20,
        max_length=20,
        pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$",
    ),
    AfterValidator(_timestamp),
]


class ModelProcessing(PlanningModel):
    provider: ModelProvider
    model: ModelName
    endpoint_id: ModelEndpoint
    graph_version: Literal["research-model-v2"]
    payload_version: PayloadVersion
    adapter_version: AdapterVersion
    prompt_sha256: Sha
    tool_schema_sha256: Sha
    report_schema: Literal["research-report-v1"]

    @model_validator(mode="after")
    def check_adapter_pair(self):
        if (
            not _adapter_pair(self.payload_version, self.adapter_version)
            or (self.provider, self.model) not in _MODEL_ROUTES
            or self.endpoint_id != _MODEL_ROUTES[self.provider, self.model][0]
            or (
                self.provider == "siliconflow"
                and self.payload_version == "profile-report-payload-v2"
            )
        ):
            raise ValueError("model_config_invalid")
        return self


class ModelLimits(PlanningModel):
    request_limit: One
    input_ceiling: Positive
    output_ceiling: Annotated[int, Field(ge=1, le=8192)]
    payload_bytes: Annotated[int, Field(ge=1024, le=131072)]
    response_bytes: Annotated[int, Field(ge=1024, le=262144)]
    network_deadline_seconds: Annotated[int, Field(ge=1, le=600)]


class ModelPrice(PlanningModel):
    pricing_version: Version
    pricing_sha256: Sha
    currency: Literal["CNY"]
    input_micro_per_million: Positive
    output_micro_per_million: Positive
    fixed_micro: UInt
    rounding_rule: Literal["ceil_total_v1"]
    upper_bound_evidence_sha256: Sha
    billing_output_ceiling: Annotated[int, Field(ge=1, le=8192)]

    def ledger_price(self, limits: ModelLimits) -> dict[str, object]:
        """Rebuild the complete original price, preserving its supplier output ceiling."""
        return {
            "input_ceiling": limits.input_ceiling,
            "output_ceiling": self.billing_output_ceiling,
            "input_rate_micro": self.input_micro_per_million,
            "output_rate_micro": self.output_micro_per_million,
            "fixed_micro": self.fixed_micro,
            "rounding": self.rounding_rule,
            "bounds_evidence_sha256": self.upper_bound_evidence_sha256,
        }


class ModelAuthorization(PlanningModel):
    account_id: UuidText
    authorization_version: Version
    authorization_digest: Sha


class ModelQuota(PlanningModel):
    request_limit: One
    input_token_limit: Positive
    output_token_limit: Positive
    cost_limit_micro: Positive


def _explicit_network_consent(value: object) -> bool:
    # Consent may declare network use only through an explicit boolean. Anything
    # else (missing, non-bool, truthy strings) stays rejected; the default is False.
    if type(value) is not bool:
        raise ValueError("model_execution_disabled")
    return value


class ConsentConfig(PlanningModel):
    """Metadata only. Operation SQL still rejects this new adapter in G1-A."""

    config_version: Literal["model-config-v3"]
    provider: ModelProvider
    model: ModelName
    adapter_version: AdapterVersion
    report_schema: Literal["research-report-v1"]
    prompt_version: Sha
    schema_sha256: Sha
    thinking: Literal["disabled", "medium"]
    max_tokens: Annotated[int, Field(ge=1, le=8192)]
    max_request_bytes: Annotated[int, Field(ge=1024, le=131072)]
    max_response_bytes: Annotated[int, Field(ge=1024, le=262144)]
    total_timeout_ms: Annotated[int, Field(ge=1000, le=600000, multiple_of=1000)]
    connect_timeout_ms: Annotated[int, Field(ge=1, le=10000)]
    io_timeout_ms: Annotated[int, Field(ge=1, le=480000)]
    max_evidence: Annotated[int, Field(ge=1, le=20)]
    max_evidence_bytes: Annotated[int, Field(ge=1, le=16000)]
    max_total_evidence_bytes: Annotated[int, Field(ge=1, le=64000)]
    allow_network: Annotated[bool, BeforeValidator(_explicit_network_consent)]
    max_requests: One
    max_input_bytes: Annotated[int, Field(ge=1, le=131072)]
    max_output_tokens: Annotated[int, Field(ge=1, le=8192)]
    payload_version: PayloadVersion
    payload_builder_sha256: Sha
    consent_version: Literal["model-consent-v1"]
    data_categories: list[str]

    @model_validator(mode="after")
    def check_limits(self):
        if (
            not _adapter_pair(self.payload_version, self.adapter_version)
            or (self.provider, self.model) not in _MODEL_ROUTES
            or self.thinking != _MODEL_ROUTES[self.provider, self.model][1]
            or (
                self.provider == "siliconflow"
                and self.payload_version == "profile-report-payload-v2"
            )
            or self.data_categories != CATEGORIES
            or self.max_output_tokens != self.max_tokens
            or self.max_input_bytes != self.max_request_bytes
            or self.connect_timeout_ms > self.total_timeout_ms
            or self.io_timeout_ms > self.total_timeout_ms
        ):
            raise ValueError("model_config_invalid")
        return self

    @property
    def endpoint_id(self) -> str:
        return _MODEL_ROUTES[self.provider, self.model][0]


def reserved_cost(input_tokens: int, output_tokens: int, price: ModelPrice) -> int:
    if type(input_tokens) is not int or type(output_tokens) is not int:
        raise ValueError("model_limits_invalid")
    if not 0 <= input_tokens <= MAX_INT or not 0 <= output_tokens <= MAX_INT:
        raise ValueError("model_limits_invalid")
    price = ModelPrice.model_validate(price.model_dump())
    amount = (
        input_tokens * price.input_micro_per_million
        + output_tokens * price.output_micro_per_million
        + 999_999
    ) // 1_000_000 + price.fixed_micro
    if amount > MAX_INT:
        raise ValueError("model_cost_overflow")
    return amount


class ModelConsent(PlanningModel):
    consent_version: Literal["model-consent-v1"]
    purpose: Literal["bounded_job_report"]
    data_categories: list[str]
    processing: ModelProcessing
    limits: ModelLimits
    pricing: ModelPrice
    authorization: ModelAuthorization
    quota: ModelQuota
    valid_from: Timestamp
    expires_at: Timestamp
    config_digest: Sha

    @model_validator(mode="after")
    def check_binding(self):
        if (
            self.data_categories != CATEGORIES
            or datetime.fromisoformat(self.valid_from) >= datetime.fromisoformat(self.expires_at)
            or canonical_sha256(self.pricing.ledger_price(self.limits))
            != self.pricing.pricing_sha256
            or self.quota.input_token_limit < self.limits.input_ceiling
            or self.quota.output_token_limit < self.limits.output_ceiling
            or self.limits.output_ceiling > self.pricing.billing_output_ceiling
            or self.quota.cost_limit_micro
            < reserved_cost(self.limits.input_ceiling, self.limits.output_ceiling, self.pricing)
        ):
            raise ValueError("model_consent_invalid")
        return self


class ModelPlanRevision(PlanningModel):
    revision: Annotated[int, Field(ge=1, le=20)]
    status: Literal["pending_confirmation", "confirmed", "rejected"]
    content: PlanContent
    model_consent: ModelConsent


class ModelPlanSnapshot(PlanningModel):
    schema_version: Literal["profile-plan-v2"]
    request: ProfileInput
    plan: ModelPlanRevision
    preparation: PreparationBinding | None = Field(default=None, exclude_if=lambda v: v is None)
    answer_round: PreparationAnswerRound | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    answer_batches: list[PreparationAnswerBatch] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def bound_preparation(self):
        if (
            self.plan.model_consent.processing.adapter_version
            in {
                "deepseek-strict-preparation-report-v3",
                "deepseek-strict-preparation-report-v4",
                "deepseek-strict-preparation-report-v5",
            }
            and self.preparation is None
        ):
            raise ValueError("Preparation adapter requires a reviewed preparation binding")
        if self.answer_round is not None and (
            self.preparation is None
            or self.plan.model_consent.processing.adapter_version
            != "deepseek-strict-preparation-report-v4"
            or self.answer_batches is not None
        ):
            raise ValueError("Answer round requires the preparation v4 adapter")
        if self.answer_batches is not None:
            if (
                self.preparation is None
                or self.plan.model_consent.processing.adapter_version
                != "deepseek-strict-preparation-report-v5"
                or self.answer_round is not None
            ):
                raise ValueError("Answer batches require the preparation v5 adapter")
            try:
                validate_answer_batches(
                    tuple(self.answer_batches[0].questions), tuple(self.answer_batches)
                )
            except (IndexError, ValueError):
                raise ValueError("model_answer_batches_invalid") from None
        if self.preparation is not None and (
            self.request.budget != self.plan.content.budget
            or self.plan.content.budget.timeout_seconds != self.preparation.time_budget_seconds
            or self.request.source_urls != self.plan.content.source_urls
            or len(self.request.source_urls) != len(self.preparation.source_version_ids)
            or (
                self.preparation.background_fragments_total is not None
                and self.preparation.background_fragments_total < len(self.request.profile)
            )
        ):
            raise ValueError("Preparation choices must match the reviewed task")
        return self

    @model_validator(mode="after")
    def check_json(self):
        try:
            canonical_bytes(self.model_dump(mode="json"))
        except (ValueError, UnicodeError):
            raise ValueError("model_plan_invalid") from None
        return self


def model_plan_payload(snapshot: ModelPlanSnapshot) -> dict[str, object]:
    snapshot = ModelPlanSnapshot.model_validate(snapshot.model_dump())
    value = {
        "schema_version": snapshot.schema_version,
        "request": snapshot.request.model_dump(mode="json"),
        "revision": snapshot.plan.revision,
        "content": snapshot.plan.content.model_dump(mode="json"),
        "model_consent": snapshot.plan.model_consent.model_dump(mode="json"),
    }
    if snapshot.preparation is not None:
        value["preparation"] = snapshot.preparation.model_dump(mode="json")
    if snapshot.answer_round is not None:
        value["answer_round"] = snapshot.answer_round.model_dump(mode="json")
    if snapshot.answer_batches is not None:
        value["answer_batches"] = [
            batch.model_dump(mode="json") for batch in snapshot.answer_batches
        ]
    return value


def model_plan_digest(snapshot: ModelPlanSnapshot) -> str:
    return canonical_sha256(model_plan_payload(snapshot))


def _aware_datetime(value: object) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("model_time_invalid")
    try:
        return value.astimezone(UTC)
    except (ValueError, OverflowError):
        raise ValueError("model_time_invalid") from None


def _time(value: datetime) -> str:
    return _aware_datetime(value).isoformat(timespec="microseconds").replace("+00:00", "Z")


class _AuthorizationIdentity(PlanningModel):
    id: UuidText
    owner_actor_id: UuidText
    authorized_by: UuidText
    authorization_version: Version
    authorization_evidence_sha256: Sha
    provider: ModelProvider
    model: ModelName
    currency: Literal["CNY"]
    pricing_version: Version
    pricing_sha256: Sha
    request_limit: UInt
    input_token_limit: UInt
    output_token_limit: UInt
    cost_limit_micro: UInt
    valid_from: Annotated[datetime, BeforeValidator(_aware_datetime)]
    expires_at: Annotated[datetime, BeforeValidator(_aware_datetime)]
    authorized_at: Annotated[datetime, BeforeValidator(_aware_datetime)]

    @model_validator(mode="after")
    def check_window(self):
        if (self.provider, self.model) not in _MODEL_ROUTES:
            raise ValueError("model_authorization_invalid")
        if self.valid_from >= self.expires_at:
            raise ValueError("model_time_invalid")
        return self


def _identity(account: Mapping[str, object]) -> _AuthorizationIdentity:
    try:
        values = {key: account[key] for key in _AuthorizationIdentity.model_fields}
    except KeyError:
        raise ValueError("model_authorization_invalid") from None
    for key in ("id", "owner_actor_id", "authorized_by"):
        if isinstance(values[key], UUID):
            values[key] = str(values[key])
    return _AuthorizationIdentity.model_validate(values)


def authorization_digest(account: Mapping[str, object]) -> str:
    """Identity only; callers must recheck revocation/counters in authoritative SQL."""
    identity = _identity(account)
    value = identity.model_dump()
    for key in ("valid_from", "expires_at", "authorized_at"):
        value[key] = _time(value[key])
    return canonical_sha256(value)


def assemble_consent(
    account: Mapping[str, object], config: ConsentConfig, quota: ModelQuota
) -> ModelConsent:
    """Build trusted maintenance metadata; this is not a live authorization check."""
    config = ConsentConfig.model_validate(config.model_dump())
    quota = ModelQuota.model_validate(quota.model_dump())
    identity = _identity(account)
    if (config.provider, config.model) != (identity.provider, identity.model):
        raise ValueError("model_authorization_invalid")
    if any(getattr(quota, key) > getattr(identity, key) for key in ModelQuota.model_fields):
        raise ValueError("model_quota_invalid")
    price = account.get("pricing_json")
    price_keys = {
        "input_ceiling",
        "output_ceiling",
        "input_rate_micro",
        "output_rate_micro",
        "fixed_micro",
        "rounding",
        "bounds_evidence_sha256",
    }
    if not isinstance(price, dict) or set(price) != price_keys:
        raise ValueError("model_price_invalid")
    start = identity.valid_from
    if start.microsecond:
        try:
            start = start.replace(microsecond=0) + timedelta(seconds=1)
        except OverflowError:
            raise ValueError("model_time_invalid") from None
    end = identity.expires_at.replace(microsecond=0)
    return ModelConsent.model_validate(
        {
            "consent_version": "model-consent-v1",
            "purpose": "bounded_job_report",
            "data_categories": CATEGORIES,
            "processing": {
                "provider": account["provider"],
                "model": account["model"],
                "endpoint_id": config.endpoint_id,
                "graph_version": "research-model-v2",
                "payload_version": config.payload_version,
                "adapter_version": config.adapter_version,
                "prompt_sha256": config.prompt_version,
                "tool_schema_sha256": config.schema_sha256,
                "report_schema": config.report_schema,
            },
            "limits": {
                "request_limit": 1,
                "input_ceiling": price["input_ceiling"],
                "output_ceiling": config.max_tokens,
                "payload_bytes": config.max_request_bytes,
                "response_bytes": config.max_response_bytes,
                "network_deadline_seconds": config.total_timeout_ms // 1000,
            },
            "pricing": {
                "pricing_version": account["pricing_version"],
                "pricing_sha256": account["pricing_sha256"],
                "currency": account["currency"],
                "input_micro_per_million": price["input_rate_micro"],
                "output_micro_per_million": price["output_rate_micro"],
                "fixed_micro": price["fixed_micro"],
                "rounding_rule": price["rounding"],
                "upper_bound_evidence_sha256": price["bounds_evidence_sha256"],
                "billing_output_ceiling": price["output_ceiling"],
            },
            "authorization": {
                "account_id": str(account["id"]),
                "authorization_version": account["authorization_version"],
                "authorization_digest": authorization_digest(account),
            },
            "quota": quota.model_dump(),
            "valid_from": start.isoformat(timespec="seconds").replace("+00:00", "Z"),
            "expires_at": end.isoformat(timespec="seconds").replace("+00:00", "Z"),
            "config_digest": canonical_sha256(config.model_dump()),
        }
    )
