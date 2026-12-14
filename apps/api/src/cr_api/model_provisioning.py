"""Provision a local OIDC workspace with the reviewed model authorization.

OIDC auto-provisioning creates one workspace per subject, but the preparation
model registry is intentionally administrator-owned. In local development the
API also has the migration credential and can clone the reviewed account
template into the new workspace, then append the same policy binding. This
module is disabled outside local development and never runs when no migration
credential is configured.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from cr_core.config import Settings
from cr_core.research.model_providers import active_route
from cr_core.tenancy import WorkspaceContext
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

LOGGER = logging.getLogger(__name__)

SCHEMA_VERSION = "preparation-model-registry-v1"
_LOCK = threading.Lock()


def _read_registry(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        return None
    entries = data.get("entries")
    if not isinstance(entries, list):
        return None
    return data


def _has_binding(registry: dict[str, Any], identity: WorkspaceContext) -> bool:
    workspace = str(identity.workspace_id)
    actor = str(identity.actor_id)
    return any(
        isinstance(entry, dict)
        and str(entry.get("workspace_id")) == workspace
        and str(entry.get("actor_id")) == actor
        for entry in registry.get("entries", [])
    )


def _template_entries(registry: dict[str, Any], provider: str, model: str) -> list[dict[str, Any]]:
    entries = []
    for entry in registry.get("entries", []):
        if not isinstance(entry, dict):
            continue
        policy = entry.get("policy")
        config = policy.get("config") if isinstance(policy, dict) else None
        if (
            isinstance(policy, dict)
            and isinstance(config, dict)
            and config.get("provider") == provider
            and config.get("model") == model
            and policy.get("account_id")
        ):
            entries.append(entry)
    return entries


def _template_entry(registry: dict[str, Any], provider: str, model: str) -> dict[str, Any] | None:
    entries = _template_entries(registry, provider, model)
    return entries[0] if entries else None


def _clone_account(
    settings: Settings, identity: WorkspaceContext, template: dict[str, Any]
) -> UUID | None:
    if settings.migration_database_url is None:
        return None
    template_workspace = template.get("workspace_id")
    template_account = template.get("policy", {}).get("account_id")
    if not template_workspace or not template_account:
        return None
    try:
        template_workspace_id = UUID(str(template_workspace))
        template_account_id = UUID(str(template_account))
    except ValueError:
        return None

    account_id = uuid4()
    now = datetime.now(UTC)
    url = make_url(settings.migration_database_url.get_secret_value()).set(
        drivername="postgresql+psycopg"
    )
    engine = create_engine(
        url,
        pool_pre_ping=True,
        pool_size=1,
        max_overflow=0,
        connect_args={"connect_timeout": settings.database_connect_timeout_seconds},
        hide_parameters=True,
    )
    try:
        with engine.begin() as connection:
            inserted = connection.execute(
                text(
                    """
                    INSERT INTO public.model_budget_accounts(
                        workspace_id,id,authorization_version,owner_actor_id,authorized_by,
                        authorization_evidence_sha256,provider,model,currency,pricing_version,
                        pricing_json,pricing_sha256,enabled,blocked,breached,valid_from,expires_at,
                        authorized_at,request_limit,input_token_limit,output_token_limit,
                        cost_limit_micro
                    )
                    SELECT :workspace,:id,:version,:actor,:actor,
                        authorization_evidence_sha256,provider,model,currency,pricing_version,
                        pricing_json,pricing_sha256,true,false,false,:valid_from,:expires_at,
                        :authorized_at,request_limit,input_token_limit,output_token_limit,
                        cost_limit_micro
                    FROM public.model_budget_accounts
                    WHERE workspace_id=:template_workspace AND id=:template_account
                    """
                ),
                {
                    "workspace": identity.workspace_id,
                    "id": account_id,
                    "version": f"oidc-auto-{account_id.hex}",
                    "actor": identity.actor_id,
                    "valid_from": now,
                    "expires_at": now + timedelta(days=30),
                    "authorized_at": now,
                    "template_workspace": template_workspace_id,
                    "template_account": template_account_id,
                },
            )
            if inserted.rowcount != 1:
                return None
    except Exception:
        LOGGER.exception("local model authorization provisioning failed")
        return None
    finally:
        engine.dispose()
    return account_id


def _write_registry(path: Path, registry: dict[str, Any]) -> None:
    temporary = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
    temporary.write_text(
        json.dumps(registry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(temporary, path)


def ensure_local_model_authorization(settings: Settings, identity: WorkspaceContext) -> None:
    """Add a policy binding for a newly provisioned local OIDC workspace."""
    if settings.environment != "local" or settings.migration_database_url is None:
        return
    if not settings.preparation_model_policy_file:
        return
    path = Path(settings.preparation_model_policy_file)
    try:
        route = active_route(settings.chat_model_provider)
    except ValueError:
        LOGGER.warning("local model authorization skipped: chat model provider invalid")
        return
    with _LOCK:
        registry = _read_registry(path)
        if registry is None or _has_binding(registry, identity):
            return
        templates = _template_entries(registry, route.provider, route.model)
        if not templates:
            return
        account_id = None
        template = None
        for candidate in templates:
            account_id = _clone_account(settings, identity, candidate)
            if account_id is not None:
                template = candidate
                break
        if account_id is None or template is None:
            return
        policy = json.loads(json.dumps(template["policy"]))
        policy["account_id"] = str(account_id)
        registry["entries"].append(
            {
                "workspace_id": str(identity.workspace_id),
                "actor_id": str(identity.actor_id),
                "policy": policy,
            }
        )
        try:
            _write_registry(path, registry)
        except OSError:
            LOGGER.exception("local model policy binding could not be written")
            return
        LOGGER.info(
            "provisioned local model authorization workspace=%s account=%s",
            identity.workspace_id,
            account_id,
        )
