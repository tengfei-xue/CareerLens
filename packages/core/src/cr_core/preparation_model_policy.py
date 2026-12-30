"""Load administrator supplied model policy; browser input never defines authorization."""

from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator
from sqlalchemy import text

from cr_core.config import Settings
from cr_core.model_provider_settings import active_model_provider
from cr_core.research.model_planning import ConsentConfig, ModelQuota
from cr_core.research.model_plans import ModelPlanError
from cr_core.research.model_providers import active_route, route_for, route_for_provider
from cr_core.research.preparation_adapter import ADAPTER_VERSION, preparation_artifact_hashes
from cr_core.research.preparation_answer_adapter import ADAPTER_VERSION as ANSWER_ADAPTER_VERSION
from cr_core.research.preparation_answer_adapter import answer_artifact_hashes
from cr_core.research.preparation_batch_adapter import (
    ADAPTER_VERSION as BATCH_ADAPTER_VERSION,
)
from cr_core.research.preparation_batch_adapter import (
    answer_batch_artifact_candidates,
    answer_batch_artifact_hashes,
)
from cr_core.tenancy import WorkspaceContext

PREPARATION_ADAPTER_ARTIFACTS = {
    ADAPTER_VERSION: preparation_artifact_hashes,
    ANSWER_ADAPTER_VERSION: answer_artifact_hashes,
    BATCH_ADAPTER_VERSION: answer_batch_artifact_hashes,
}


class PreparationModelPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    account_id: UUID = Field(strict=False)
    config: ConsentConfig
    quota: ModelQuota


class OwnerPreparationModelPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    workspace_id: UUID = Field(strict=False)
    actor_id: UUID = Field(strict=False)
    policy: PreparationModelPolicy


class PreparationModelRegistry(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    schema_version: Literal["preparation-model-registry-v1"]
    entries: list[OwnerPreparationModelPolicy] = Field(max_length=512)

    @model_validator(mode="after")
    def unique_bindings(self):
        if len({(entry.workspace_id, entry.actor_id) for entry in self.entries}) != len(
            self.entries
        ) or len({entry.policy.account_id for entry in self.entries}) != len(self.entries):
            raise ValueError("duplicate_policy_binding")
        return self


_POLICY_FILE = TypeAdapter(PreparationModelPolicy | PreparationModelRegistry)
_MAX_SINGLE_POLICY_BYTES = 65536
_MAX_REGISTRY_BYTES = 1024 * 1024
# 管理员审核的模型策略文件在容器内的固定路径（由部署挂载，不作为配置项暴露）。
PREPARATION_MODEL_POLICY_FILE = "/run/secrets/cr-preparation-model-policy.json"
# Mirrors cr_model_config_v3_valid: a consented preparation plan admits exactly one request.
PREPARATION_MAX_REQUESTS = 1


def _validate_policy(policy: PreparationModelPolicy, settings: Settings) -> None:
    active = active_route(settings.chat_provider)
    configured_model = settings.chat_model or active.model
    if (policy.config.provider, policy.config.model) != (active.provider, configured_model):
        raise ValueError("policy_provider_retired")
    if policy.config.max_requests != PREPARATION_MAX_REQUESTS:
        raise ValueError("policy_requests_invalid")
    artifact_hashes = PREPARATION_ADAPTER_ARTIFACTS.get(policy.config.adapter_version)
    if artifact_hashes is None:
        raise ValueError("policy_artifacts_changed")
    candidates = [artifact_hashes()]
    if policy.config.adapter_version == BATCH_ADAPTER_VERSION:
        candidates = list(answer_batch_artifact_candidates())
    if not any(
        all(getattr(policy.config, key) == digest for key, digest in candidate.items())
        for candidate in candidates
    ):
        raise ValueError("policy_artifacts_changed")


def _bounded_policy(policy: PreparationModelPolicy) -> PreparationModelPolicy:
    route = route_for_provider(policy.config.provider)
    if route is None or policy.config.max_tokens <= route.max_output_tokens:
        return policy
    config = policy.config.model_copy(
        update={
            "max_tokens": route.max_output_tokens,
            "max_output_tokens": route.max_output_tokens,
        }
    )
    return policy.model_copy(update={"config": config})


def _read_policy_document(settings: Settings):
    try:
        with Path(PREPARATION_MODEL_POLICY_FILE).open("rb") as source:
            content = source.read(_MAX_REGISTRY_BYTES + 1)
    except OSError:
        return None
    if len(content) > _MAX_REGISTRY_BYTES:
        raise ValueError("policy_too_large")
    return _POLICY_FILE.validate_json(content)


def load_preparation_model_policy(
    settings: Settings, identity: WorkspaceContext | None = None
) -> PreparationModelPolicy | None:
    try:
        loaded = _read_policy_document(settings)
        if loaded is None:
            return None
        if isinstance(loaded, PreparationModelRegistry):
            if identity is None:
                raise ValueError("policy_identity_required")
            policy = next(
                (
                    entry.policy
                    for entry in loaded.entries
                    if (entry.workspace_id, entry.actor_id)
                    == (identity.workspace_id, identity.actor_id)
                ),
                None,
            )
            if policy is None:
                return None
        else:
            if Path(PREPARATION_MODEL_POLICY_FILE).stat().st_size > (
                _MAX_SINGLE_POLICY_BYTES
            ):
                raise ValueError("policy_too_large")
            policy = loaded
        _validate_policy(policy, settings)
        return _bounded_policy(policy)
    except (OSError, ValueError):
        raise ModelPlanError("preparation_model_unavailable") from None


def load_template_preparation_model_policy(
    settings: Settings,
) -> tuple[PreparationModelPolicy, UUID] | None:
    """Return the reviewed template policy and its template workspace for BYOK cloning.

    Only a registry document carries a template binding. A single-policy file has no
    separate template workspace to clone pricing from, so it returns None.
    """
    try:
        loaded = _read_policy_document(settings)
        if not isinstance(loaded, PreparationModelRegistry) or not loaded.entries:
            return None
        template = loaded.entries[0]
        _validate_policy(template.policy, settings)
        return _bounded_policy(template.policy), template.workspace_id
    except (OSError, ValueError):
        raise ModelPlanError("preparation_model_unavailable") from None


def _ensure_model_account(
    engine, identity: WorkspaceContext, template: tuple, function_name: str
) -> UUID | None:
    """Provision or reuse the caller's reviewed model account through a SQL entry point."""
    from cr_core.tenancy import workspace_session

    template_workspace = template[1]
    template_account = template[0].account_id
    try:
        with workspace_session(engine, identity) as session:
            return session.execute(
                text(f"SELECT public.{function_name}(:template_workspace,:template_account)"),
                {
                    "template_workspace": template_workspace,
                    "template_account": template_account,
                },
            ).scalar_one_or_none()
    except Exception:
        return None


def load_effective_preparation_model_policy(
    engine, identity: WorkspaceContext, settings: Settings
) -> PreparationModelPolicy | None:
    """Use the user's enabled BYOK route for new plans; keep platform fallback unchanged."""
    base = load_preparation_model_policy(settings, identity)
    target = None
    if settings.model_credential_key is not None:
        try:
            target = active_model_provider(engine, identity, settings)
        except ValueError:
            raise ModelPlanError("preparation_model_unavailable") from None
    if target is not None and target["provider"] == "custom":
        template = load_template_preparation_model_policy(settings)
        if template is None:
            return base
        account_id = _ensure_model_account(
            engine, identity, template, "cr_ensure_byok_model_account"
        )
        if account_id is None:
            return base
        route = route_for("custom", "byok-openai-compatible")
        try:
            config = ConsentConfig.model_validate(
                {
                    **template[0].config.model_dump(),
                    "provider": "custom",
                    "model": "byok-openai-compatible",
                    "thinking": route.thinking,
                }
            )
        except ValueError:
            raise ModelPlanError("preparation_model_unavailable") from None
        return PreparationModelPolicy(
            account_id=account_id,
            config=config,
            quota=template[0].quota,
        )
    if base is not None:
        return base
    template = load_template_preparation_model_policy(settings)
    if template is None:
        return None
    account_id = _ensure_model_account(
        engine, identity, template, "cr_ensure_platform_model_account"
    )
    if account_id is None:
        return None
    return PreparationModelPolicy(
        account_id=account_id,
        config=template[0].config,
        quota=template[0].quota,
    )
