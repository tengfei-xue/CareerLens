"""Load administrator supplied model policy; browser input never defines authorization."""

from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from cr_core.config import Settings
from cr_core.model_provider_settings import active_model_provider
from cr_core.research.model_planning import ConsentConfig, ModelQuota
from cr_core.research.model_plans import ModelPlanError
from cr_core.research.model_providers import active_route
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
# Mirrors cr_model_config_v3_valid: a consented preparation plan admits exactly one request.
PREPARATION_MAX_REQUESTS = 1


def load_preparation_model_policy(
    settings: Settings, identity: WorkspaceContext | None = None
) -> PreparationModelPolicy | None:
    if settings.preparation_model_policy_file is None:
        return None
    try:
        with Path(settings.preparation_model_policy_file).open("rb") as source:
            content = source.read(_MAX_REGISTRY_BYTES + 1)
        if len(content) > _MAX_REGISTRY_BYTES:
            raise ValueError("policy_too_large")
        loaded = _POLICY_FILE.validate_json(content)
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
            if len(content) > _MAX_SINGLE_POLICY_BYTES:
                raise ValueError("policy_too_large")
            policy = loaded
        active = active_route(settings.chat_model_provider)
        if (policy.config.provider, policy.config.model) != (active.provider, active.model):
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
        return policy
    except (OSError, ValueError):
        raise ModelPlanError("preparation_model_unavailable") from None


def load_effective_preparation_model_policy(
    engine, identity: WorkspaceContext, settings: Settings
) -> PreparationModelPolicy | None:
    """Use the user's enabled BYOK route for new plans; keep platform fallback unchanged."""
    base = load_preparation_model_policy(settings, identity)
    if base is None:
        return None
    if settings.model_credential_key is None:
        return base
    try:
        target = active_model_provider(engine, identity, settings)
    except ValueError:
        raise ModelPlanError("preparation_model_unavailable") from None
    if target is None:
        return base
    try:
        config = ConsentConfig.model_validate(
            {
                **base.config.model_dump(),
                "provider": "custom",
                "model": "byok-openai-compatible",
                "thinking": "disabled",
            }
        )
    except ValueError:
        raise ModelPlanError("preparation_model_unavailable") from None
    return PreparationModelPolicy(
        account_id=base.account_id,
        config=config,
        quota=base.quota,
    )
