"""Administrator policy and local API contracts, without network model calls."""

import base64
import json
import os
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from cr_api.main import create_app
from cr_core.model_credentials import save_provider_credential
from cr_core.preparation_model_policy import (
    load_effective_preparation_model_policy,
    load_preparation_model_policy,
    preparation_policy_status,
)
from cr_core.research.ledger_json import canonical_sha256
from cr_core.research.model_planning import ConsentConfig
from cr_core.research.model_plans import ModelPlanError
from cr_core.research.model_providers import active_route
from cr_core.research.model_v2_runtime import _generation_config
from cr_core.research.preparation_batch_adapter import (
    ADAPTER_VERSION as BATCH_ADAPTER_VERSION,
)
from cr_core.research.preparation_batch_adapter import (
    PAYLOAD_VERSION as BATCH_PAYLOAD_VERSION,
)
from cr_core.research.preparation_batch_adapter import (
    answer_batch_artifact_hashes,
)
from cr_core.tenancy import WorkspaceContext, workspace_session
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from test_api import local_headers as local_headers
from test_api import research_settings
from test_database import db as db
from test_model_plan_consent import PRICE, quota
from test_preparation_model_conversion import answer_config, config, synthetic_config
from test_source_publication import artifact as artifact


def policy_file(tmp_path, model_config=config):
    value = dict(
        account_id=str(uuid4()), config=model_config().model_dump(), quota=quota().model_dump()
    )
    path = tmp_path / "synthetic-policy.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    return path, value


def install_policy(monkeypatch, path):
    """Point the policy reader at a temporary policy document."""
    from cr_core import preparation_model_policy

    monkeypatch.setattr(preparation_model_policy, "PREPARATION_MODEL_POLICY_FILE", str(path))


def batch_config():
    value = synthetic_config().model_dump()
    value.update(
        adapter_version=BATCH_ADAPTER_VERSION,
        payload_version=BATCH_PAYLOAD_VERSION,
        **answer_batch_artifact_hashes(),
    )
    return ConsentConfig.model_validate(value)


ACTIVE = active_route(None)
OTHER_THINKING = "medium" if ACTIVE.thinking == "disabled" else "disabled"


def route_config(factory=batch_config, route=ACTIVE):
    return ConsentConfig.model_validate(
        factory().model_dump()
        | dict(provider=route.provider, model=route.model, thinking=route.thinking)
    )


def active_config(factory=batch_config):
    return route_config(factory)


def test_policy_rejects_retired_deepseek_route(tmp_path, monkeypatch):
    path, _ = policy_file(tmp_path, config)
    install_policy(monkeypatch, path)
    with pytest.raises(ModelPlanError, match="^preparation_model_unavailable$"):
        load_preparation_model_policy(research_settings())


def test_active_policy_selects_only_the_active_provider_key(tmp_path, monkeypatch):
    path, value = policy_file(tmp_path, batch_config)
    install_policy(monkeypatch, path)
    value["config"].update(
        provider=ACTIVE.provider,
        model=ACTIVE.model,
        thinking=ACTIVE.thinking,
        allow_network=True,
    )
    path.write_text(json.dumps(value), encoding="utf-8")
    settings = research_settings()
    config = load_preparation_model_policy(settings).config
    monkeypatch.setattr("cr_core.research.model_v2_runtime.get_settings", lambda: settings)
    assert _generation_config(config.model_dump()).api_key is None
    keyed = settings.model_copy(
        update={"chat_api_key": SecretStr("synthetic-siliconflow-test-key")}
    )
    monkeypatch.setattr("cr_core.research.model_v2_runtime.get_settings", lambda: keyed)
    generation = _generation_config(config.model_dump())
    key = generation.api_key
    assert key is not None and key.get_secret_value() == "synthetic-siliconflow-test-key"
    assert "synthetic-siliconflow-test-key" not in repr(generation)
    assert "api_key" not in generation.model_dump()
    for change in ({"model": "deepseek-flash"}, {"thinking": OTHER_THINKING}):
        path.write_text(json.dumps({**value, "config": value["config"] | change}), encoding="utf-8")
        with pytest.raises(ModelPlanError, match="^preparation_model_unavailable$"):
            load_preparation_model_policy(settings)


def test_only_the_configured_provider_admits_new_policies(tmp_path, monkeypatch):
    zhipu = active_route("zhipu")
    path, _ = policy_file(tmp_path, lambda: route_config(batch_config, zhipu))
    install_policy(monkeypatch, path)
    with pytest.raises(ModelPlanError, match="^preparation_model_unavailable$"):
        load_preparation_model_policy(research_settings())
    switched = research_settings(chat_provider=zhipu.provider)
    assert load_preparation_model_policy(switched).config.provider == zhipu.provider
    retired = research_settings(chat_provider="deepseek")
    with pytest.raises(ModelPlanError, match="^preparation_model_unavailable$"):
        load_preparation_model_policy(retired)


def test_policy_output_budget_is_bounded_by_the_reviewed_provider_route(tmp_path, monkeypatch):
    route = active_route(None)
    configured = active_config().model_copy(
        update={"max_tokens": 65536, "max_output_tokens": 65536}
    )
    path, _ = policy_file(tmp_path, lambda: configured)
    install_policy(monkeypatch, path)
    loaded = load_preparation_model_policy(research_settings())

    assert loaded.config.max_tokens == loaded.config.max_output_tokens
    assert loaded.config.max_tokens <= route.max_output_tokens


@pytest.mark.parametrize("model_config", [config, answer_config, batch_config])
def test_policy_loads_only_known_versioned_artifacts(tmp_path, model_config, monkeypatch):
    expected_config = active_config(model_config)
    path, value = policy_file(tmp_path, lambda: expected_config)
    install_policy(monkeypatch, path)
    settings = research_settings()
    loaded = load_preparation_model_policy(settings)
    assert loaded.account_id == UUID(value["account_id"])
    assert loaded.config == expected_config
    for change in ("prompt", "requests", "extra", "oversized"):
        document = json.loads(json.dumps(value))
        if change == "prompt":
            document["config"]["prompt_version"] = "0" * 64
        elif change == "requests":
            document["config"]["max_requests"] = 4
        elif change == "extra":
            document["api_key"] = "synthetic-private-value"
        path.write_text(json.dumps(document), encoding="utf-8")
        if change == "oversized":
            path.write_bytes(b" " * 65537)
        with pytest.raises(ModelPlanError, match="^preparation_model_unavailable$"):
            load_preparation_model_policy(settings)
    # 策略文件缺失时按“无策略”处理，由模板策略兜底，而不是报错。
    path.unlink()
    assert load_preparation_model_policy(settings) is None


@pytest.mark.parametrize("registry", [False, True])
def test_api_uses_policy_and_rejects_browser_config(tmp_path, monkeypatch, local_headers, registry):
    from cr_api import main

    monkeypatch.setattr("cr_core.preparation_model_policy.active_model_provider", lambda *_: None)
    expected_config = active_config(config)
    path, value = policy_file(tmp_path, lambda: expected_config)
    install_policy(monkeypatch, path)
    if registry:
        path.write_text(
            json.dumps(
                {
                    "schema_version": "preparation-model-registry-v1",
                    "entries": [
                        {
                            "workspace_id": str(UUID(int=1)),
                            "actor_id": str(UUID(int=3)),
                            "policy": {**value, "account_id": str(uuid4())},
                        },
                        {
                            "workspace_id": str(UUID(int=1)),
                            "actor_id": str(UUID(int=2)),
                            "policy": value,
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
    calls = []

    def convert(*args, **kwargs):
        calls.append((args, kwargs))
        return {"task_id": str(args[2])}

    def decide(*args):
        calls.append((args, {}))
        return {"task_id": str(args[2])}

    monkeypatch.setattr(main, "convert_preparation_plan", convert)
    monkeypatch.setattr(main, "decide_model_plan", decide)
    task = uuid4()
    conversion = f"/v1/interview-preparation-plans/{task}/research-plan"
    decision = f"/v1/research-tasks/{task}/model-plan/decision"
    body = dict(revision=1, digest="a" * 64, decision="confirmed")
    with TestClient(create_app(research_settings())) as client:
        assert (
            client.post(conversion, json={"digest": "a" * 64}, headers=local_headers).status_code
            == 201
        )
        assert calls[0][1]["model_account_id"] == UUID(value["account_id"])
        assert client.post(decision, json=body, headers=local_headers).status_code == 200
        assert calls[1][0][-1] == expected_config
        assert calls[1][0][1].actor_id == UUID(int=2)
        assert (
            client.post(
                decision, json={**body, "config": value["config"]}, headers=local_headers
            ).status_code
            == 422
        )
        assert (
            client.post(
                decision, json=body, headers={**local_headers, "Origin": "http://evil.invalid"}
            ).status_code
            == 403
        )
        assert len(calls) == 2
        path.write_text("invalid policy", encoding="utf-8")
        assert client.post(decision, json=body, headers=local_headers).status_code == 503
        assert (
            client.post(
                decision, json={**body, "decision": "rejected"}, headers=local_headers
            ).status_code
            == 200
        )
        assert calls[-1][0][-2:] == ("rejected", None)
    with TestClient(create_app(research_settings())) as client:
        response = client.post(conversion, json={"digest": "a" * 64}, headers=local_headers)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "PREPARATION_MODEL_UNAVAILABLE"
        assert client.post(decision, json=body, headers=local_headers).status_code == 503


def test_registry_rejects_duplicate_bindings_and_accounts(tmp_path, monkeypatch):
    path, policy = policy_file(tmp_path, active_config)
    install_policy(monkeypatch, path)
    workspace, actor, other_actor = uuid4(), uuid4(), uuid4()
    binding = {"workspace_id": str(workspace), "actor_id": str(actor), "policy": policy}
    settings = research_settings()
    doc = {"schema_version": "preparation-model-registry-v1", "entries": [binding]}
    path.write_text(json.dumps(doc), encoding="utf-8")
    identity = WorkspaceContext(workspace, actor)
    assert load_preparation_model_policy(settings, identity).account_id == UUID(
        policy["account_id"]
    )
    assert load_preparation_model_policy(settings, WorkspaceContext(uuid4(), actor)) is None
    for duplicate in (
        {**binding, "policy": {**policy, "account_id": str(uuid4())}},
        {**binding, "actor_id": str(other_actor)},
    ):
        path.write_text(json.dumps({**doc, "entries": [binding, duplicate]}), encoding="utf-8")
        with pytest.raises(ModelPlanError, match="^preparation_model_unavailable$"):
            load_preparation_model_policy(settings, identity)


def _insert_template_account(db, workspace, actor, *, provider, model, blocked=False):
    now = datetime.now(UTC)
    account_id = uuid4()
    with db.owner.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO model_budget_accounts(
                    workspace_id,id,authorization_version,owner_actor_id,authorized_by,
                    authorization_evidence_sha256,provider,model,currency,pricing_version,
                    pricing_json,pricing_sha256,enabled,blocked,breached,valid_from,expires_at,
                    authorized_at,request_limit,input_token_limit,output_token_limit,
                    cost_limit_micro
                )
                VALUES (
                    :workspace,:id,:version,:actor,:actor,
                    :evidence,:provider,:model,'CNY',:pricing_version,
                    CAST(:pricing_json AS jsonb),:pricing_sha256,true,:blocked,false,
                    :valid_from,:expires_at,:authorized_at,1,1000,8192,10000
                )
                """
            ),
            {
                "workspace": workspace,
                "id": account_id,
                "version": uuid4().hex,
                "actor": actor,
                "evidence": "e" * 64,
                "provider": provider,
                "model": model,
                "pricing_version": uuid4().hex,
                "pricing_json": json.dumps(PRICE, separators=(",", ":")),
                "pricing_sha256": canonical_sha256(PRICE),
                "blocked": blocked,
                "valid_from": now - timedelta(days=1),
                "expires_at": now + timedelta(days=30),
                "authorized_at": now,
            },
        )
    return account_id


def _byok_settings(db, tmp_path, template_account, monkeypatch, *, model=ACTIVE.model):
    template_config = active_config(batch_config).model_dump()
    template_config["model"] = model
    registry = {
        "schema_version": "preparation-model-registry-v1",
        "entries": [
            {
                "workspace_id": str(db.b.w),
                "actor_id": str(db.b.u),
                "policy": {
                    "account_id": str(template_account),
                    "config": template_config,
                    "quota": quota().model_dump(),
                },
            }
        ],
    }
    path = tmp_path / "byok-policy.json"
    path.write_text(json.dumps(registry), encoding="utf-8")
    install_policy(monkeypatch, path)
    credential_key = base64.b64encode(os.urandom(32)).decode("ascii")
    return research_settings(model_credential_key=credential_key, chat_model=model)


def _enable_custom_provider(db, settings, identity):
    with workspace_session(db.app, identity) as session:
        session.execute(
            text(
                """
                INSERT INTO user_model_provider_settings(
                    workspace_id,owner_id,provider,enabled,base_url,models,active_model,
                    revision,created_at,updated_at
                ) VALUES (
                    :workspace,:actor,'custom',true,'https://api.example.com/v1',
                    CAST(:models AS jsonb),'gpt-test',1,now(),now())
                ON CONFLICT(workspace_id,owner_id,provider) DO UPDATE SET
                    enabled=true,
                    base_url=EXCLUDED.base_url,
                    models=EXCLUDED.models,
                    active_model=EXCLUDED.active_model,
                    revision=user_model_provider_settings.revision+1,
                    updated_at=now()
                """
            ),
            {
                "workspace": identity.workspace_id,
                "actor": identity.actor_id,
                "models": json.dumps(["gpt-test"]),
            },
        )
    save_provider_credential(db.app, identity, settings, "custom", "sk-test-byok-key-1234567890")


def _new_identity(db):
    user_id, workspace_id = uuid4(), uuid4()
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users(id,issuer,external_subject) "
                "VALUES (:u,'https://synthetic.invalid',:subject)"
            ),
            {"u": user_id, "subject": str(user_id)},
        )
        conn.execute(
            text("INSERT INTO workspaces(id,name) VALUES (:w,'synthetic')"),
            {"w": workspace_id},
        )
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'owner')"
            ),
            {"id": uuid4(), "w": workspace_id, "u": user_id},
        )
    return WorkspaceContext(workspace_id, user_id)


@pytest.mark.integration
@pytest.mark.parametrize("automatic_key", [False, True])
def test_effective_policy_provisions_and_reuses_byok_account(
    db, tmp_path, monkeypatch, automatic_key
):
    identity = _new_identity(db)
    template_account = _insert_template_account(
        db, db.b.w, db.b.u, provider="qiniu", model="deepseek/deepseek-v4.1-flash-1017"
    )
    settings = _byok_settings(db, tmp_path, template_account, monkeypatch)
    if automatic_key:
        monkeypatch.setattr("cr_core.model_credentials._key_file_path", lambda: tmp_path / "master")
        settings = settings.model_copy(update={"model_credential_key": None})
    _enable_custom_provider(db, settings, identity)

    policy = load_effective_preparation_model_policy(db.app, identity, settings)
    assert policy is not None
    assert policy.config.provider == "custom"
    assert policy.config.model == "byok-openai-compatible"
    assert policy.config.endpoint_id == "byok-openai-compatible-chat-completions"
    account_id = policy.account_id
    assert isinstance(account_id, UUID)

    with db.owner.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT provider,model,workspace_id,owner_actor_id,enabled,blocked,breached "
                    "FROM model_budget_accounts WHERE id=:id"
                ),
                {"id": account_id},
            )
            .mappings()
            .one()
        )
    assert row["provider"] == "custom"
    assert row["model"] == "byok-openai-compatible"
    assert row["workspace_id"] == identity.workspace_id
    assert row["owner_actor_id"] == identity.actor_id
    assert row["enabled"] is True
    assert row["blocked"] is False

    # A second resolution reuses the provisioned account instead of cloning again.
    again = load_effective_preparation_model_policy(db.app, identity, settings)
    assert again is not None
    assert again.account_id == account_id


@pytest.mark.integration
@pytest.mark.parametrize("model", [ACTIVE.model, "deepseek/deepseek-v4.1-flash-1214"])
def test_effective_policy_provisions_platform_default_for_unlisted_user(
    db, tmp_path, monkeypatch, model
):
    template_account = _insert_template_account(db, db.b.w, db.b.u, provider="qiniu", model=model)
    identity = _new_identity(db)
    settings = _byok_settings(db, tmp_path, template_account, monkeypatch, model=model)

    policy = load_effective_preparation_model_policy(db.app, identity, settings)
    assert policy is not None
    assert policy.config.provider == "qiniu"
    assert policy.config.model == model
    assert policy.account_id != template_account
    assert load_effective_preparation_model_policy(db.app, identity, settings).account_id == (
        policy.account_id
    )
    with db.owner.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT workspace_id,owner_actor_id,provider,model "
                    "FROM model_budget_accounts WHERE id=:id"
                ),
                {"id": policy.account_id},
            )
            .mappings()
            .one()
        )
    assert row["workspace_id"] == identity.workspace_id
    assert row["owner_actor_id"] == identity.actor_id
    assert row["provider"] == "qiniu"
    assert row["model"] == model


@pytest.mark.integration
def test_effective_policy_does_not_revive_a_blocked_byok_account(db, tmp_path, monkeypatch):
    template_account = _insert_template_account(
        db, db.b.w, db.b.u, provider="qiniu", model="deepseek/deepseek-v4.1-flash-1017"
    )
    identity = _new_identity(db)
    _insert_template_account(
        db,
        identity.workspace_id,
        identity.actor_id,
        provider="custom",
        model="byok-openai-compatible",
        blocked=True,
    )
    settings = _byok_settings(db, tmp_path, template_account, monkeypatch)
    _enable_custom_provider(db, settings, identity)

    policy = load_effective_preparation_model_policy(db.app, identity, settings)
    # The revoked account is never silently revived; with no platform binding for
    # this identity the effective policy falls back to None rather than fabricating one.
    assert policy is None
    with db.owner.connect() as conn:
        count = conn.execute(
            text(
                "SELECT count(*) FROM model_budget_accounts "
                "WHERE workspace_id=:w AND owner_actor_id=:a "
                "AND provider='custom' AND model='byok-openai-compatible'"
            ),
            {"w": identity.workspace_id, "a": identity.actor_id},
        ).scalar_one()
    assert count == 1


@pytest.mark.integration
def test_byok_destination_bound_to_each_plan_revision(db, tmp_path, monkeypatch, artifact):
    from cr_core.preparation_execution import convert_preparation_plan
    from cr_core.research import model_v2_runtime
    from cr_core.research.generation import GenerationError
    from cr_core.research.model_plans import decide_model_plan, get_model_plan, revise_model_plan
    from cr_core.research.planning import PlanContent
    from test_preparation_execution import preparation, source

    identity, draft = preparation(db, identity=_new_identity(db))
    source(db, identity, artifact)
    settings = research_settings(
        model_credential_key=base64.b64encode(os.urandom(32)).decode("ascii")
    )
    monkeypatch.setattr(model_v2_runtime, "get_settings", lambda: settings)
    _enable_custom_provider(db, settings, identity)
    account = _insert_template_account(
        db,
        identity.workspace_id,
        identity.actor_id,
        provider="custom",
        model="byok-openai-compatible",
    )
    custom = route_config(config, active_route("custom"))
    plan = convert_preparation_plan(
        db.app,
        identity,
        UUID(draft["id"]),
        draft["digest"],
        model_account_id=account,
        model_config=custom,
        model_quota=quota(),
    )
    task = UUID(plan["task_id"])
    assert plan["byok_target"] == {
        "provider": "custom",
        "host": "api.example.com",
        "model": "gpt-test",
    }
    content = PlanContent.model_validate(plan["snapshot"]["plan"]["content"])
    _enable_custom_provider(db, settings, identity)
    assert get_model_plan(db.app, identity, task)["byok_target"] is None
    with pytest.raises(ModelPlanError, match="model_consent_invalid"):
        decide_model_plan(db.app, identity, task, 1, plan["digest"], "confirmed", custom)
    revised = revise_model_plan(db.app, identity, task, 1, content, account, custom, quota())
    assert revised["revision"] == 2
    assert revised["byok_target"] == plan["byok_target"]
    confirmed = decide_model_plan(db.app, identity, task, 2, revised["digest"], "confirmed", custom)
    assert confirmed["task_status"] == "queued"

    def resolve():
        return model_v2_runtime._byok_target(
            db.app, identity, custom.model_dump(), task, revised["digest"]
        )

    assert resolve()["model"] == "gpt-test"
    with workspace_session(db.app, identity) as session:
        payloads = session.scalars(
            text("""
            SELECT payload FROM research_task_events WHERE workspace_id=:w AND task_id=:t
            AND event_type='byok_route_bound'
        """),
            {"w": identity.workspace_id, "t": task},
        ).all()
        assert len(payloads) == 2
        assert all(set(item) == {"plan_digest", "route_digest"} for item in payloads)
        session.execute(
            text("""
            UPDATE user_model_provider_settings SET base_url='https://other.example.com/v1'
            WHERE workspace_id=:w AND owner_id=:a AND enabled
        """),
            {"w": identity.workspace_id, "a": identity.actor_id},
        )
    with pytest.raises(GenerationError, match="model_provider_changed") as caught:
        resolve()
    assert caught.value.outcome == "not_sent"


def test_confirmed_qiniu_model_revision_cannot_change_at_dispatch(monkeypatch):
    from cr_core.research.generation import GenerationError

    model = "deepseek/deepseek-v4.1-flash-1214"
    settings = research_settings(chat_model=model)
    monkeypatch.setattr("cr_core.research.model_v2_runtime.get_settings", lambda: settings)
    config = active_config(batch_config).model_dump() | {"allow_network": True, "model": model}
    generated = _generation_config(config)
    assert generated.model == generated.route_model == model
    with pytest.raises(GenerationError, match="model_provider_changed") as error:
        _generation_config(config | {"model": ACTIVE.model})
    assert error.value.outcome == "not_sent"


@pytest.mark.parametrize("selected", [None, ACTIVE.model])
def test_confirmed_newer_revision_rejects_switch_to_default(monkeypatch, selected):
    from cr_core.research.generation import GenerationError

    settings = research_settings(chat_model=selected)
    monkeypatch.setattr("cr_core.research.model_v2_runtime.get_settings", lambda: settings)
    config = active_config(batch_config).model_dump() | {
        "allow_network": True,
        "model": "deepseek/deepseek-v4.1-flash-1214",
    }
    with pytest.raises(GenerationError, match="model_provider_changed") as error:
        _generation_config(config)
    assert error.value.outcome == "not_sent"


def test_policy_status_distinguishes_missing_offline_and_stale_policy(tmp_path):
    identity = WorkspaceContext(uuid4(), uuid4())
    path, value = policy_file(tmp_path, active_config)
    settings = research_settings(preparation_model_policy_file=path)
    assert preparation_policy_status(settings, identity) == "offline"
    value["config"]["allow_network"] = True
    path.write_text(json.dumps(value), encoding="utf-8")
    assert preparation_policy_status(settings, identity) == "configured"
    settings.chat_model = "deepseek/deepseek-v4.1-flash-1214"
    assert preparation_policy_status(settings, identity) == "invalid"
    path.unlink()
    assert preparation_policy_status(settings, identity) == "missing"
