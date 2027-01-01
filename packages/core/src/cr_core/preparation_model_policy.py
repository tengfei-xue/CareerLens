"""Load administrator supplied model policy; browser input never defines authorization."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from cr_core.config import Settings
from cr_core.model_provider_store import active_model_provider
from cr_core.preparation_budget import budget_summary
from cr_core.research.model_planning import ConsentConfig, ModelQuota, assemble_consent
from cr_core.research.model_plans import ModelPlanError
from cr_core.research.model_providers import configured_route, route_for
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
from cr_core.tenancy import WorkspaceContext, workspace_session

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
    # Existing registries use the first entry as a platform-wide template.
    provision_unlisted: bool = True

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
# 保留容器默认挂载路径。自定义路径仅由服务端配置指定。
PREPARATION_MODEL_POLICY_FILE = "/run/secrets/cr-preparation-model-policy.json"
# Mirrors cr_model_config_v3_valid: a consented preparation plan admits exactly one request.
PREPARATION_MAX_REQUESTS = 1


def _validate_policy(policy: PreparationModelPolicy, settings: Settings) -> None:
    active = configured_route(settings.chat_provider, settings.chat_model)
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


def _bounded_policy(policy: PreparationModelPolicy) -> PreparationModelPolicy:
    route = route_for(policy.config.provider, policy.config.model)
    if route is None or policy.config.max_tokens <= route.max_output_tokens:
        return policy
    config = policy.config.model_copy(
        update={
            "max_tokens": route.max_output_tokens,
            "max_output_tokens": route.max_output_tokens,
        }
    )
    return policy.model_copy(update={"config": config})


def write_policy_document(
    path: Path, policy: PreparationModelRegistry | PreparationModelPolicy
) -> None:
    data = (policy.model_dump_json() + "\n").encode("utf-8")
    limit = (
        _MAX_REGISTRY_BYTES
        if isinstance(policy, PreparationModelRegistry)
        else _MAX_SINGLE_POLICY_BYTES
    )
    if len(data) > limit:
        raise ValueError("policy_too_large")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with temp:
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def read_policy_document(
    settings: Settings,
) -> PreparationModelPolicy | PreparationModelRegistry | None:
    try:
        path = settings.preparation_model_policy_file or Path(PREPARATION_MODEL_POLICY_FILE)
        with path.open("rb") as source:
            content = source.read(_MAX_REGISTRY_BYTES + 1)
    except FileNotFoundError:
        return None
    if len(content) > _MAX_REGISTRY_BYTES:
        raise ValueError("policy_too_large")
    loaded = _POLICY_FILE.validate_json(content)
    if isinstance(loaded, PreparationModelPolicy) and len(content) > _MAX_SINGLE_POLICY_BYTES:
        raise ValueError("policy_too_large")
    return loaded


def _owner_policy(
    loaded: PreparationModelPolicy | PreparationModelRegistry | None,
    settings: Settings,
    identity: WorkspaceContext | None,
) -> PreparationModelPolicy | None:
    if isinstance(loaded, PreparationModelRegistry):
        if identity is None:
            raise ValueError("policy_identity_required")
        loaded = next(
            (
                entry.policy
                for entry in loaded.entries
                if (entry.workspace_id, entry.actor_id)
                == (identity.workspace_id, identity.actor_id)
            ),
            None,
        )
    if loaded is None:
        return None
    _validate_policy(loaded, settings)
    return _bounded_policy(loaded)


def preparation_policy_overview(
    settings: Settings, identity: WorkspaceContext, engine: Engine | None = None
) -> dict:
    """Read only the owner's platform account. Never provision on settings GET."""
    try:
        loaded = read_policy_document(settings)
        policy = _owner_policy(loaded, settings, identity)
        if policy is None:
            if (
                not isinstance(loaded, PreparationModelRegistry)
                or not loaded.provision_unlisted
                or not loaded.entries
            ):
                return {"preparation_policy": "missing"}
            policy = loaded.entries[0].policy
            _validate_policy(policy, settings)
            # A shared template may belong to a different workspace.
            engine = None
        if not policy.config.allow_network:
            return {"preparation_policy": "offline"}
        if engine is None:
            return {"preparation_policy": "configured"}
        with workspace_session(engine, identity, read_only=True) as session:
            account = (
                session.execute(
                    text("""
                SELECT a.*, now() AS current_time FROM model_budget_accounts a
                WHERE workspace_id=:workspace AND owner_actor_id=:actor AND id=:account
            """),
                    {
                        "workspace": identity.workspace_id,
                        "actor": identity.actor_id,
                        "account": policy.account_id,
                    },
                )
                .mappings()
                .one_or_none()
            )
        if account is None:
            return {"preparation_policy": "invalid"}
        assemble_consent(account, policy.config, policy.quota)
        return {
            "preparation_policy": "configured",
            "preparation_budget": budget_summary(account, policy.quota, account["current_time"]),
        }
    except (OSError, ValueError):
        return {"preparation_policy": "invalid"}


def preparation_policy_status(settings: Settings, identity: WorkspaceContext) -> str:
    return preparation_policy_overview(settings, identity)["preparation_policy"]


def load_preparation_model_policy(
    settings: Settings, identity: WorkspaceContext | None = None
) -> PreparationModelPolicy | None:
    try:
        return _owner_policy(read_policy_document(settings), settings, identity)
    except (OSError, ValueError):
        raise ModelPlanError("preparation_model_unavailable") from None


def _ensure_model_account(
    engine, identity: WorkspaceContext, template: tuple, function_name: str
) -> UUID | None:
    """Provision or reuse the caller's reviewed model account through a SQL entry point."""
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
    except SQLAlchemyError:
        raise ModelPlanError("preparation_model_unavailable") from None


def load_effective_preparation_model_policy(
    engine, identity: WorkspaceContext, settings: Settings
) -> PreparationModelPolicy | None:
    """Use the user's enabled BYOK route for new plans; keep platform fallback unchanged."""
    try:
        # Resolve owner and template from one document, even during file rotation.
        loaded = read_policy_document(settings)
        base = _owner_policy(loaded, settings, identity)
        if not isinstance(loaded, PreparationModelRegistry) or not loaded.entries:
            return base
        if base is None and not loaded.provision_unlisted:
            return None
        target = active_model_provider(engine, identity, settings)
        if target is None and base is not None:
            return base
        if base is not None:
            template = (base, identity.workspace_id)
        else:
            entry = loaded.entries[0]
            _validate_policy(entry.policy, settings)
            template = (_bounded_policy(entry.policy), entry.workspace_id)
    except (OSError, ValueError, SQLAlchemyError):
        raise ModelPlanError("preparation_model_unavailable") from None
    if target is not None:
        account_id = _ensure_model_account(
            engine, identity, template, "cr_ensure_byok_model_account"
        )
        if account_id is None:
            return None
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
