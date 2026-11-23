"""Load administrator supplied model policy; browser input never defines authorization."""

from pathlib import Path
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from cr_core.config import Settings
from cr_core.research.model_planning import ConsentConfig, ModelQuota
from cr_core.research.model_plans import ModelPlanError
from cr_core.research.preparation_adapter import ADAPTER_VERSION, preparation_artifact_hashes
from cr_core.research.preparation_answer_adapter import ADAPTER_VERSION as ANSWER_ADAPTER_VERSION
from cr_core.research.preparation_answer_adapter import answer_artifact_hashes
from cr_core.research.preparation_batch_adapter import (
    ADAPTER_VERSION as BATCH_ADAPTER_VERSION,
)
from cr_core.research.preparation_batch_adapter import (
    answer_batch_artifact_hashes,
)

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


def load_preparation_model_policy(settings: Settings) -> PreparationModelPolicy | None:
    if settings.preparation_model_policy_file is None:
        return None
    try:
        with Path(settings.preparation_model_policy_file).open("rb") as source:
            content = source.read(65537)
        if len(content) > 65536:
            raise ValueError("policy_too_large")
        policy = PreparationModelPolicy.model_validate_json(content)
        if policy.config.provider != "siliconflow":
            raise ValueError("policy_provider_retired")
        artifact_hashes = PREPARATION_ADAPTER_ARTIFACTS.get(policy.config.adapter_version)
        if artifact_hashes is None or any(
            getattr(policy.config, key) != digest for key, digest in artifact_hashes().items()
        ):
            raise ValueError("policy_artifacts_changed")
        return policy
    except (OSError, ValueError):
        raise ModelPlanError("preparation_model_unavailable") from None
