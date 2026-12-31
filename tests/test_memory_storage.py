"""Real PostgreSQL Memory compatibility, lifecycle, API and race verification."""

from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from cr_core.database import BASELINE_REVISION, database_health
from cr_core.memory.service import (
    CorrectFact,
    CreateFact,
    FactDecision,
    FactReference,
    MemoryError,
    Selection,
    correct_fact,
    create_fact,
    decide_fact,
    list_facts,
    select_facts,
)
from cr_core.memory.tables import facts, metadata
from cr_core.models import Base
from cr_core.preferences import SaveMemoryReuse, get_memory_reuse, save_memory_reuse
from cr_core.tenancy import WorkspaceContext, workspace_session
from sqlalchemy import create_engine, insert, text
from sqlalchemy.exc import DBAPIError
from test_database import db  # noqa: F401

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parents[1]


def memory_upgrade(connection):
    config = Config(str(ROOT / "memory-alembic.ini"))
    config.attributes["connection"] = connection
    command.upgrade(config, "head")


def core_manifest(connection):
    return connection.execute(
        text("""
        SELECT 'function:'||p.oid::text,
            jsonb_build_array(pg_get_functiondef(p.oid),p.proowner,p.proacl)::text
        FROM pg_proc p WHERE p.pronamespace='public'::regnamespace
            AND p.proname LIKE 'cr_%'
        UNION ALL SELECT 'relation:'||c.oid::text,
            jsonb_build_array(c.relname,c.relowner,c.relacl,c.relrowsecurity,
                c.relforcerowsecurity)::text
        FROM pg_class c WHERE c.relnamespace='public'::regnamespace
        UNION ALL SELECT 'constraint:'||c.oid::text,pg_get_constraintdef(c.oid)
        FROM pg_constraint c JOIN pg_class r ON r.oid=c.conrelid
        WHERE r.relnamespace='public'::regnamespace
        UNION ALL SELECT 'trigger:'||t.oid::text,pg_get_triggerdef(t.oid)
        FROM pg_trigger t JOIN pg_class r ON r.oid=t.tgrelid
        WHERE r.relnamespace='public'::regnamespace AND NOT t.tgisinternal
        UNION ALL SELECT 'policy:'||p.oid::text,
            jsonb_build_array(p.polname,p.polroles,pg_get_expr(p.polqual,p.polrelid),
                pg_get_expr(p.polwithcheck,p.polrelid))::text
        FROM pg_policy p JOIN pg_class r ON r.oid=p.polrelid
        WHERE r.relnamespace='public'::regnamespace
        ORDER BY 1
    """)
    ).all()


@pytest.fixture(scope="module")
def memory_db(db):  # noqa: F811 - shared real PostgreSQL fixture
    # Original image's health function must work before Memory exists.
    assert database_health(db.app)["migration"] == BASELINE_REVISION
    with db.owner.begin() as connection:
        assert connection.scalar(text("SELECT to_regnamespace('cr_memory')")) is None
        before = core_manifest(connection)
        memory_upgrade(connection)
        memory_upgrade(connection)
        assert core_manifest(connection) == before
        assert connection.scalar(text("SELECT version_num FROM public.alembic_version")) == (
            BASELINE_REVISION
        )
        assert connection.scalar(text("SELECT version_num FROM cr_memory.alembic_version")) == (
            "memory_0006"
        )
        assert connection.scalar(text("SELECT public.cr_model_resume_ready()")) is True
        assert connection.scalar(text("SELECT public.cr_model_consent_ready()")) is True
        # Same workspace, different active member: workspace RLS alone is insufficient.
        connection.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'member')"
            ),
            {"id": uuid4(), "w": db.a.w, "u": db.b.u},
        )
    assert database_health(db.app)["migration"] == BASELINE_REVISION
    yield db


def add_fact(database, identity=None, **overrides):
    identity = identity or database.a.context
    values = {
        "id": uuid4(),
        "workspace_id": identity.workspace_id,
        "owner_id": identity.actor_id,
        "statement": "合成事务练习 " + uuid4().hex,
        "provenance_kind": "user_entered",
        "evidence_status": "self_reported",
        "confirmed_by": identity.actor_id,
        "confirmed_at": text("now()"),
    }
    values.update(overrides)
    with workspace_session(database.app, identity) as session:
        session.execute(insert(facts).values(**values))
    return values["id"]


def test_independent_version_metadata_and_core_health(memory_db):
    assert metadata is not Base.metadata
    assert set(metadata.tables) == {"cr_memory.facts", "cr_memory.suggestion_dismissals"}
    assert "cr_memory.facts" not in Base.metadata.tables
    assert database_health(memory_db.app)["migration"] == BASELINE_REVISION
    with memory_db.app.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM cr_memory.alembic_version")) == (
            "memory_0006"
        )
        flags = connection.execute(
            text("""
            SELECT relrowsecurity,relforcerowsecurity,relowner<>
                (SELECT oid FROM pg_roles WHERE rolname='cr_app')
            FROM pg_class WHERE oid='cr_memory.facts'::regclass
        """)
        ).one()
        assert tuple(flags) == (True, True, True)
        assert connection.scalar(text("SELECT has_schema_privilege('cr_memory','CREATE')")) is False
        assert (
            connection.scalar(text("SELECT has_table_privilege('cr_memory.facts','TRUNCATE')"))
            is False
        )


def test_owner_workspace_read_write_denial(memory_db):
    database = memory_db
    identifier = add_fact(database)
    for identity in (database.b.context, WorkspaceContext(database.a.w, database.b.u)):
        with workspace_session(database.app, identity) as session:
            assert session.scalar(text("SELECT count(*) FROM cr_memory.facts")) == 0
            assert (
                session.execute(
                    text("UPDATE cr_memory.facts SET revision=revision+1 WHERE id=:id"),
                    {"id": identifier},
                ).rowcount
                == 0
            )
        with pytest.raises(DBAPIError) as denied:
            add_fact(
                database,
                identity,
                workspace_id=database.a.w,
                owner_id=database.a.u,
                confirmed_by=database.a.u,
            )
        assert denied.value.orig.sqlstate == "42501"
    with workspace_session(database.app, database.a.context) as session:
        assert (
            session.scalar(
                text("SELECT count(*) FROM cr_memory.facts WHERE id=:id"), {"id": identifier}
            )
            == 1
        )


def test_missing_context_and_pool_reuse_fail_closed(memory_db):
    add_fact(memory_db)
    with memory_db.app.begin() as connection:
        assert connection.scalar(text("SELECT count(*) FROM cr_memory.facts")) == 0
        with pytest.raises(DBAPIError):
            connection.execute(
                insert(facts).values(
                    id=uuid4(),
                    workspace_id=memory_db.a.w,
                    owner_id=memory_db.a.u,
                    statement="synthetic",
                    provenance_kind="user_entered",
                    evidence_status="self_reported",
                    confirmed_by=memory_db.a.u,
                    confirmed_at=text("now()"),
                )
            )
    with workspace_session(memory_db.app, memory_db.a.context) as session:
        assert session.scalar(text("SELECT count(*) FROM cr_memory.facts")) > 0
    with memory_db.app.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM cr_memory.facts")) == 0


def test_revoked_member_cannot_read_memory(memory_db):
    database = memory_db
    add_fact(database, WorkspaceContext(database.a.w, database.b.u))
    with database.owner.begin() as connection:
        connection.execute(
            text("UPDATE memberships SET status='revoked' WHERE workspace_id=:w AND user_id=:u"),
            {"w": database.a.w, "u": database.b.u},
        )
    try:
        with pytest.raises(PermissionError):
            with workspace_session(database.app, WorkspaceContext(database.a.w, database.b.u)):
                pytest.fail("Revoked member entered Memory transaction")
    finally:
        with database.owner.begin() as connection:
            connection.execute(
                text("UPDATE memberships SET status='active' WHERE workspace_id=:w AND user_id=:u"),
                {"w": database.a.w, "u": database.b.u},
            )


def test_confirmed_content_and_deleted_tombstone_constraints(memory_db):
    for overrides in (
        {"statement": " "},
        {"excerpt": "unrelated"},
        {"confirmed_at": None},
        {"confirmed_by": memory_db.b.u},
        {"evidence_status": "verified"},
    ):
        with pytest.raises(DBAPIError):
            add_fact(memory_db, **overrides)
    identifier = add_fact(memory_db)
    with workspace_session(memory_db.app, memory_db.a.context) as session:
        session.execute(
            text("""
            UPDATE cr_memory.facts SET status='deleted',revision=revision+1,
                statement=NULL,excerpt=NULL,provenance_kind=NULL,evidence_status=NULL,
                confirmed_by=NULL,confirmed_at=NULL,expires_at=NULL,deleted_at=now() WHERE id=:id
        """),
            {"id": identifier},
        )
    with pytest.raises(DBAPIError):
        with workspace_session(memory_db.app, memory_db.a.context) as session:
            session.execute(
                text("UPDATE cr_memory.facts SET revision=revision+1 WHERE id=:id"),
                {"id": identifier},
            )


@pytest.mark.parametrize("memory_visible", [True, False])
def test_original_api_ready_and_plan_confirmation_without_memory_dependency(
    memory_db, memory_visible, authenticate_as
):
    from cr_api.main import create_app
    from cr_core.config import Settings
    from fastapi.testclient import TestClient
    from test_research_planning import profile_input

    database = memory_db
    settings = Settings(
        _env_file=None,
        database_url=database.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        research_workspace_id=str(database.a.w),
        research_actor_id=str(database.a.u),
    )
    headers = {
        "Origin": "http://127.0.0.1:3000",
        "Sec-Fetch-Site": "same-site",
        **authenticate_as(database.a.context),
    }
    if not memory_visible:
        with database.owner.begin() as connection:
            connection.exec_driver_sql("ALTER SCHEMA cr_memory RENAME TO memory_unavailable")
    try:
        with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
            assert client.get("/health/ready").status_code == 200
            task = str(uuid4())
            response = client.post(
                "/v1/research-plans",
                json={"task_id": task, "input": profile_input()},
                headers=headers,
            )
            assert response.status_code == 201, response.text
            plan = response.json()
            decision = client.post(
                f"/v1/research-tasks/{task}/plan/decision",
                json={"revision": 1, "digest": plan["digest"], "decision": "confirmed"},
                headers=headers,
            )
            assert decision.status_code == 200, decision.text
            assert decision.json()["snapshot"]["plan"]["status"] == "confirmed"
        with workspace_session(database.app, database.a.context) as session:
            assert (
                session.scalar(
                    text(
                        "SELECT count(*) FROM research_outbox_events WHERE task_id=CAST(:id AS uuid)"
                    ),
                    {"id": task},
                )
                == 1
            )
    finally:
        if not memory_visible:
            with database.owner.begin() as connection:
                connection.exec_driver_sql("ALTER SCHEMA memory_unavailable RENAME TO cr_memory")
    assert database_health(database.app)["migration"] == BASELINE_REVISION


def test_preexisting_schema_application_create_privilege_is_rejected(memory_db):
    with memory_db.owner.begin() as connection:
        connection.exec_driver_sql("GRANT CREATE ON SCHEMA cr_memory TO cr_app")
    try:
        with pytest.raises(RuntimeError, match="without application CREATE"):
            with memory_db.owner.begin() as connection:
                memory_upgrade(connection)
    finally:
        with memory_db.owner.begin() as connection:
            connection.exec_driver_sql("REVOKE CREATE ON SCHEMA cr_memory FROM cr_app")
    assert database_health(memory_db.app)["migration"] == BASELINE_REVISION


def test_fact_confirmation_provenance_revision_and_delete_lifecycle(memory_db):
    database = memory_db
    fact_id = uuid4()
    with pytest.raises(ValueError):
        CreateFact.model_validate(
            {
                "id": fact_id,
                "statement": "合成事实",
                "evidence_status": "self_reported",
                "excerpt": "完全不同的原文",
                "confirmed": True,
            }
        )
    with pytest.raises(ValueError):
        CreateFact.model_validate(
            {
                "id": fact_id,
                "statement": "合成事实",
                "evidence_status": "self_reported",
                "confirmed": False,
            }
        )
    request = CreateFact.model_validate(
        {
            "id": fact_id,
            "statement": "练习过 PostgreSQL 事务",
            "excerpt": "个人自述：练习过 PostgreSQL 事务。",
            "evidence_status": "self_reported",
            "confirmed": True,
        }
    )
    saved = create_fact(database.app, database.a.context, request)
    assert saved["provenance_kind"] == "user_entered"
    assert saved["evidence_status"] == "self_reported" and saved["revision"] == 1
    assert create_fact(database.app, database.a.context, request) == saved
    listed = list_facts(database.app, database.a.context)["facts"]
    assert sum(row["id"] == fact_id for row in listed) == 1
    correction = CorrectFact.model_validate(
        {
            "expected_revision": 1,
            "statement": "完成过 PostgreSQL 事务练习",
            "excerpt": "个人自述：完成过 PostgreSQL 事务练习。",
            "evidence_status": "self_reported",
            "confirmed": True,
        }
    )
    updated = correct_fact(database.app, database.a.context, fact_id, correction)
    assert updated["revision"] == 2 and updated["statement"] == correction.statement
    assert correct_fact(database.app, database.a.context, fact_id, correction) == updated
    with pytest.raises(MemoryError, match="memory_revision_conflict"):
        correct_fact(
            database.app,
            database.a.context,
            fact_id,
            correction.model_copy(update={"statement": "另一个不同的事实", "excerpt": None}),
        )
    invalidated = decide_fact(
        database.app, database.a.context, fact_id, FactDecision(expected_revision=2)
    )
    assert invalidated["status"] == "invalidated" and invalidated["revision"] == 3
    deleted = decide_fact(
        database.app, database.a.context, fact_id, FactDecision(expected_revision=3), delete=True
    )
    assert deleted["status"] == "deleted" and deleted["revision"] == 4
    assert "statement" not in deleted
    with database.owner.connect() as connection:
        assert connection.execute(
            text("SELECT statement,excerpt FROM cr_memory.facts WHERE id=:id"),
            {"id": fact_id},
        ).one() == (None, None)
    with pytest.raises(MemoryError, match="memory_not_found"):
        decide_fact(database.app, database.a.context, fact_id, FactDecision(expected_revision=4))


def test_selection_filters_expiry_status_revision_and_character_budgets(memory_db):
    database = memory_db
    identifier = uuid4()
    request = CreateFact.model_validate(
        {
            "id": identifier,
            "statement": "合成研究背景",
            "evidence_status": "insufficient",
            "confirmed": True,
        }
    )
    create_fact(database.app, database.a.context, request)
    selection = Selection(facts=[FactReference(id=identifier, revision=1)])
    for identity in (database.a.context, database.b.context):
        revision = get_memory_reuse(database.app, identity)["revision"]
        save_memory_reuse(
            database.app, identity, SaveMemoryReuse(enabled=True, expected_revision=revision)
        )
    assert select_facts(database.app, database.a.context, selection)["profile"] == [
        {
            "statement": "合成研究背景",
            "excerpt": None,
            "evidence_status": "insufficient",
        }
    ]
    with pytest.raises(MemoryError, match="memory_selection_stale"):
        select_facts(database.app, database.b.context, selection)
    with pytest.raises(MemoryError, match="memory_selection_stale"):
        select_facts(
            database.app,
            database.a.context,
            Selection(facts=[FactReference(id=identifier, revision=2)]),
        )


def test_memory_api_persists_facts_and_enforces_origin(memory_db, monkeypatch, authenticate_as):
    from cr_api import main
    from cr_core.config import Settings
    from fastapi.testclient import TestClient

    database = memory_db
    settings = Settings(
        _env_file=None,
        database_url=database.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        research_workspace_id=str(database.a.w),
        research_actor_id=str(database.a.u),
    )
    monkeypatch.setattr(main, "create_db_engine", lambda *args, **kwargs: database.app)
    headers = {
        "Origin": "http://127.0.0.1:3000",
        "Sec-Fetch-Site": "same-site",
        **authenticate_as(database.a.context),
    }
    fact_id = uuid4()
    with TestClient(main.create_app(settings), base_url="http://127.0.0.1") as client:
        blocked = client.post(
            "/v1/memory/facts",
            json={
                "id": str(fact_id),
                "statement": "资料自述",
                "evidence_status": "self_reported",
                "confirmed": True,
            },
            headers={**headers, "Origin": "https://attacker.invalid"},
        )
        assert blocked.status_code == 403
        saved = client.post(
            "/v1/memory/facts",
            json={
                "id": str(fact_id),
                "statement": "资料自述",
                "evidence_status": "self_reported",
                "confirmed": True,
            },
            headers=headers,
        )
        assert saved.status_code == 201, saved.text
        assert saved.json()["provenance_kind"] == "user_entered"
        enable_memory_reuse(client, headers=headers)
        selected = client.post(
            "/v1/memory/facts/selection",
            json={"facts": [{"id": str(fact_id), "revision": 1}]},
            headers=headers,
        )
        assert selected.status_code == 200
        assert selected.json()["profile"][0]["statement"] == "资料自述"


@contextmanager
def memory_api(database, *, authenticate_as=None, as_identity=None, **overrides):
    from cr_api.main import create_app
    from cr_core.config import Settings
    from fastapi.testclient import TestClient

    values = {
        "database_url": database.app.url.render_as_string(hide_password=False),
        "redis_url": "redis://127.0.0.1:1",
        "minio_endpoint": "http://127.0.0.1:1",
        "minio_access_key": "synthetic",
        "minio_secret_key": "synthetic",
        "research_workspace_id": str(database.a.w),
        "research_actor_id": str(database.a.u),
        **overrides,
    }
    # Use actual separate API/core pools, not a patched engine or service.
    with TestClient(
        create_app(Settings(_env_file=None, **values)), base_url="http://127.0.0.1"
    ) as client:
        client.headers.update({"Origin": "http://127.0.0.1:3000", "Sec-Fetch-Site": "same-site"})
        if authenticate_as is not None:
            client.headers.update(authenticate_as(as_identity or database.a.context))
        yield client


def enable_memory_reuse(client, **kwargs):
    current = client.get("/v1/memory/reuse", **kwargs).json()
    result = client.put(
        "/v1/memory/reuse",
        json={
            "enabled": True,
            "expected_revision": current["revision"],
        },
        **kwargs,
    )
    assert result.status_code == 200 and result.json()["enabled"] is True
    return result.json()


def test_memory_reuse_default_off_revision_and_erasure(memory_db, authenticate_as):
    import json

    from cr_core.personal_deletion import erase_personal_data
    from cr_core.personal_export import export_personal_data
    from cr_core.preferences import SavePreferences, save_preferences
    from test_profile import new_identity

    owner, other = new_identity(memory_db), new_identity(memory_db)
    identifier = str(add_fact(memory_db, owner, statement="可复用的个人自述"))
    request = {"facts": [{"id": identifier, "revision": 1}]}
    with memory_api(
        memory_db,
        authenticate_as=authenticate_as,
        as_identity=owner,
        research_actor_id=str(owner.actor_id),
    ) as client:
        assert client.get("/v1/memory/reuse").json() == {"enabled": False, "revision": 0}
        denied = client.post("/v1/memory/facts/selection", json=request)
        assert denied.json()["error"]["code"] == "MEMORY_REUSE_DISABLED"
        assert enable_memory_reuse(client) == {"enabled": True, "revision": 1}
        assert client.post("/v1/memory/facts/selection", json=request).status_code == 200
        save_preferences(
            memory_db.app,
            owner,
            SavePreferences(
                expected_revision=1,
                time_budget_seconds=1200,
                timezone="UTC",
            ),
        )
        assert client.get("/v1/memory/reuse").json() == {"enabled": True, "revision": 2}
        assert get_memory_reuse(memory_db.app, other) == {"enabled": False, "revision": 0}
        exported = json.loads(export_personal_data(memory_db.app, owner))
        assert exported["sections"]["preferences"][0]["memory_reuse_enabled"] is True
        off = {"enabled": False, "expected_revision": 2}
        assert client.put("/v1/memory/reuse", json=off).json() == {"enabled": False, "revision": 3}
        assert client.put("/v1/memory/reuse", json=off).json() == {"enabled": False, "revision": 3}
        assert client.put("/v1/memory/reuse", json={**off, "enabled": True}).status_code == 409
        assert client.get("/v1/preferences").json()["timezone"] == "UTC"
        assert client.post("/v1/memory/facts/selection", json=request).status_code == 409
        enable_memory_reuse(client)
    erase_personal_data(memory_db.app, owner, uuid4())
    assert get_memory_reuse(memory_db.app, owner) == {"enabled": False, "revision": 0}


def test_memory_suggestions_use_latest_owner_profile_and_accept_once(memory_db, authenticate_as):
    from cr_core.profile import replace_profile
    from test_profile import new_identity, profile_request

    owner = new_identity(memory_db)
    other = new_identity(memory_db)
    replace_profile(
        memory_db.app, other, profile_request(0, content={"basics": {"target": "他人的目标"}})
    )
    replace_profile(
        memory_db.app, owner, profile_request(0, content={"basics": {"target": "旧目标"}})
    )
    with memory_api(
        memory_db,
        authenticate_as=authenticate_as,
        as_identity=owner,
        research_actor_id=str(owner.actor_id),
    ) as client:
        path = "/v1/memory/suggestions"
        original = client.get(path).json()["suggestions"]
        assert [item["statement"] for item in original] == ["求职方向：旧目标"]
        replace_profile(
            memory_db.app, owner, profile_request(1, content={"basics": {"target": "新目标"}})
        )
        assert (
            client.post(
                f"{path}/{original[0]['id']}/acceptance", json={"profile_revision": 1}
            ).status_code
            == 409
        )
        assert client.get("/v1/memory/facts").json()["facts"] == []
        suggestion = client.get(path).json()["suggestions"][0]
        response = client.post(
            f"{path}/{suggestion['id']}/acceptance", json={"profile_revision": 2}
        )
        assert response.status_code == 201
        assert response.json()["statement"] == "求职方向：新目标"
        assert response.json()["provenance_kind"] == "profile_target"
        assert response.json()["evidence_status"] == "self_reported"
        assert (
            client.post(
                f"{path}/{suggestion['id']}/acceptance", json={"profile_revision": 2}
            ).json()
            == response.json()
        )
        assert client.get(path).json() == {"profile_revision": 2, "suggestions": []}
        accepted = response.json()
        facts = client.get("/v1/memory/facts").json()["facts"]
        assert len(facts) == 1 and {key: facts[0][key] for key in accepted} == accepted
    with memory_api(
        memory_db,
        authenticate_as=authenticate_as,
        as_identity=other,
        research_actor_id=str(other.actor_id),
    ) as client:
        assert (
            client.post(
                f"{path}/{suggestion['id']}/acceptance", json={"profile_revision": 1}
            ).status_code
            == 409
        )
        assert client.get("/v1/memory/facts").json()["facts"] == []


def test_memory_dismissal_is_owner_bound_idempotent_and_erased(memory_db, authenticate_as):
    from cr_core.personal_deletion import erase_personal_data
    from cr_core.profile import replace_profile
    from test_profile import new_identity, profile_request

    owner, other = new_identity(memory_db), new_identity(memory_db)
    content = {"basics": {"target": "测试开发"}}
    for identity in (owner, other):
        replace_profile(memory_db.app, identity, profile_request(0, content=content))
    path = "/v1/memory/suggestions"
    with memory_api(
        memory_db,
        authenticate_as=authenticate_as,
        as_identity=owner,
        research_actor_id=str(owner.actor_id),
    ) as client:
        candidate = client.get(path).json()["suggestions"][0]["id"]
        for _ in range(2):
            response = client.post(f"{path}/{candidate}/dismissal", json={"profile_revision": 1})
            assert response.status_code == 204
        assert client.get(path).json()["suggestions"] == []
        assert client.get("/v1/memory/facts").json()["facts"] == []
        assert (
            client.post(f"{path}/{candidate}/acceptance", json={"profile_revision": 1}).status_code
            == 409
        )
        replace_profile(
            memory_db.app, owner, profile_request(1, content={"basics": {"target": "后端开发"}})
        )
        fresh = client.get(path).json()["suggestions"]
        assert [item["statement"] for item in fresh] == ["求职方向：后端开发"]
    with memory_api(
        memory_db,
        authenticate_as=authenticate_as,
        as_identity=other,
        research_actor_id=str(other.actor_id),
    ) as client:
        assert len(client.get(path).json()["suggestions"]) == 1
        assert (
            client.post(f"{path}/{candidate}/dismissal", json={"profile_revision": 1}).status_code
            == 409
        )
    with workspace_session(memory_db.app, owner, read_only=True) as session:
        assert session.scalar(text("SELECT count(*) FROM cr_memory.suggestion_dismissals")) == 1
    assert erase_personal_data(memory_db.app, owner, uuid4())["state"] == "completed"
    with workspace_session(memory_db.app, owner, read_only=True) as session:
        assert session.scalar(text("SELECT count(*) FROM cr_memory.suggestion_dismissals")) == 0


def test_memory_task_suggestions_require_opt_in_and_submitted_owner_answers(
    memory_db, authenticate_as
):
    import json

    from cr_core.personal_deletion import erase_personal_data
    from cr_core.research.tasks import claim_run, mark_run_finished
    from test_profile import new_identity
    from test_task_user_question_storage import insert_questions

    owner, other = new_identity(memory_db), new_identity(memory_db)
    task = insert_questions(memory_db, owner)
    path = "/v1/memory/suggestions"
    opted_in = {"include_task_answers": "true"}
    statement = "在测试项目里验证了任务恢复"
    answer = {"question_id": "a" * 24, "status": "has_experience", "detail": statement}
    with memory_api(
        memory_db,
        authenticate_as=authenticate_as,
        as_identity=owner,
        research_actor_id=str(owner.actor_id),
    ) as client:
        with workspace_session(memory_db.app, owner) as session:
            session.execute(
                text("""UPDATE task_user_questions SET revision=revision+1,
                answers_json=CAST(:answers AS jsonb) WHERE run_id=:run"""),
                {"answers": json.dumps([answer]), "run": task.run_id},
            )
        assert client.get(path, params=opted_in).json()["suggestions"] == []
        with workspace_session(memory_db.app, owner) as session:
            session.execute(
                text("""UPDATE task_user_questions SET revision=revision+1,
                submitted_request_id=:key,submitted_at=now() WHERE run_id=:run"""),
                {"key": uuid4(), "run": task.run_id},
            )
        assert client.get(path).json()["suggestions"] == []
        rows = client.get(path, params=opted_in).json()["suggestions"]
        assert len(rows) == 1
        candidate = rows[0]
        assert candidate == {
            "id": candidate["id"],
            "source": "task_answer",
            "statement": statement,
            "task_id": str(task.task_id),
        }
        assert client.get("/v1/memory/facts").json()["facts"] == []
        with memory_api(
            memory_db,
            authenticate_as=authenticate_as,
            as_identity=other,
            research_actor_id=str(other.actor_id),
        ) as outsider:
            assert outsider.get(path, params=opted_in).json()["suggestions"] == []
            assert (
                outsider.post(
                    f"{path}/{candidate['id']}/acceptance", json={"profile_revision": 0}
                ).status_code
                == 409
            )
        authenticate_as(owner)
        assert (
            client.post(
                f"{path}/{candidate['id']}/dismissal", json={"profile_revision": 0}
            ).status_code
            == 204
        )
        assert client.get(path, params=opted_in).json()["suggestions"] == []
        assert (
            client.post(
                f"{path}/{candidate['id']}/acceptance", json={"profile_revision": 0}
            ).status_code
            == 409
        )
        assert client.get("/v1/memory/facts").json()["facts"] == []
    lease = claim_run(memory_db.app, owner, task.run_id, "synthetic-memory")
    mark_run_finished(memory_db.app, owner, lease, "failed", "synthetic_stop")
    assert erase_personal_data(memory_db.app, owner, uuid4())["state"] == "completed"
    with workspace_session(memory_db.app, owner, read_only=True) as session:
        assert session.scalar(text("SELECT count(*) FROM cr_memory.suggestion_dismissals")) == 0


def test_selected_memory_is_plain_immutable_plan_snapshot(memory_db, authenticate_as):
    from test_research_planning import profile_input

    identifier, task = str(uuid4()), str(uuid4())
    original = "合成已选择事实 " + uuid4().hex
    with memory_api(memory_db, authenticate_as=authenticate_as) as client:
        enable_memory_reuse(client)
        saved = client.post(
            "/v1/memory/facts",
            json={
                "id": identifier,
                "statement": original,
                "evidence_status": "self_reported",
                "confirmed": True,
            },
        )
        assert saved.status_code == 201, saved.text
        references = {"facts": [{"id": identifier, "revision": 1}]}
        copied = client.post("/v1/memory/facts/selection", json=references)
        assert copied.status_code == 200, copied.text
        assert set(copied.json()["profile"][0]) == {"statement", "excerpt", "evidence_status"}
        mixed = [profile_input()["profile"][0], *copied.json()["profile"]]
        request = {**profile_input(), "profile": mixed}
        created = client.post("/v1/research-plans", json={"task_id": task, "input": request})
        assert created.status_code == 201, created.text
        plan = created.json()
        path = f"/v1/memory/facts/{identifier}"
        corrected = client.post(
            path + "/correction",
            json={
                "expected_revision": 1,
                "statement": original + " 已更改",
                "evidence_status": "insufficient",
                "confirmed": True,
            },
        )
        assert corrected.status_code == 200, corrected.text
        assert client.post("/v1/memory/facts/selection", json=references).status_code == 409
        confirmed = client.post(
            f"/v1/research-tasks/{task}/plan/decision",
            json={
                "revision": 1,
                "digest": plan["digest"],
                "decision": "confirmed",
            },
        )
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["snapshot"]["request"]["profile"] == mixed
        assert client.post(path + "/deletion", json={"expected_revision": 2}).status_code == 200
        reloaded = client.get(f"/v1/research-tasks/{task}/plan")
        assert reloaded.status_code == 200, reloaded.text
        assert reloaded.json()["snapshot"] == confirmed.json()["snapshot"]
        assert reloaded.json()["digest"] == confirmed.json()["digest"]
        assert client.post("/v1/memory/facts/selection", json=references).status_code == 409
    with workspace_session(memory_db.app, memory_db.a.context, read_only=True) as session:
        snapshot = session.scalar(
            text("SELECT input_snapshot FROM research_runs WHERE task_id=CAST(:id AS uuid)"),
            {"id": task},
        )
        assert snapshot == confirmed.json()["snapshot"]
        assert identifier not in str(snapshot)


def test_memory_api_lifecycle_revision_retry_and_expiry(memory_db, authenticate_as):
    from datetime import UTC, datetime, timedelta

    fact_id = str(uuid4())
    content = {
        "statement": "合成 API 生命周期事实",
        "evidence_status": "self_reported",
        "confirmed": True,
        "expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
    }
    with memory_api(memory_db, authenticate_as=authenticate_as) as client:
        path = f"/v1/memory/facts/{fact_id}"
        enable_memory_reuse(client)
        response = client.post("/v1/memory/facts", json={"id": fact_id, **content})
        assert response.status_code == 201, response.text
        assert response.json()["expires_at"] is not None
        assert client.post("/v1/memory/facts", json={"id": fact_id, **content}).json() == (
            response.json()
        )
        listed = client.get("/v1/memory/facts").json()["facts"]
        assert any(row["id"] == fact_id for row in listed)
        for page in ("-1", "100001", "nonsense"):
            assert client.get("/v1/memory/facts", params={"page": page}).status_code == 422
        invalid = client.post(
            "/v1/memory/facts", json={"id": str(uuid4()), **content, "confirmed": False}
        )
        assert invalid.status_code == 422
        corrected = {**content, "statement": "合成 API 纠正事实", "expected_revision": 1}
        updated = client.post(path + "/correction", json=corrected)
        assert updated.status_code == 200, updated.text
        assert updated.json()["revision"] == 2
        assert client.post(path + "/correction", json=corrected).json() == updated.json()
        conflict = client.post(path + "/correction", json={**corrected, "statement": "不同事实"})
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "MEMORY_REVISION_CONFLICT"
        stale = client.post(
            "/v1/memory/facts/selection", json={"facts": [{"id": fact_id, "revision": 1}]}
        )
        assert stale.status_code == 409
        invalidated = client.post(path + "/invalidation", json={"expected_revision": 2})
        assert invalidated.status_code == 200 and invalidated.json()["revision"] == 3
        assert (
            client.post(
                "/v1/memory/facts/selection", json={"facts": [{"id": fact_id, "revision": 3}]}
            ).status_code
            == 409
        )
        deleted = client.post(path + "/deletion", json={"expected_revision": 3})
        assert deleted.status_code == 200
        assert deleted.json() == {"id": fact_id, "revision": 4, "status": "deleted"}
        assert (
            client.post(path + "/deletion", json={"expected_revision": 3}).json() == deleted.json()
        )
        assert not any(
            row["id"] == fact_id for row in client.get("/v1/memory/facts").json()["facts"]
        )
    with memory_db.owner.connect() as connection:
        assert connection.execute(
            text("SELECT statement,excerpt,confirmed_by FROM cr_memory.facts WHERE id=:id"),
            {"id": fact_id},
        ).one() == (None, None, None)


def test_memory_api_uses_only_server_identity_and_rejects_foreign_owner(memory_db, authenticate_as):
    from test_profile import new_identity

    fact_id = uuid4()
    create_fact(
        memory_db.app,
        memory_db.a.context,
        CreateFact(
            id=fact_id, statement="owner A only", evidence_status="self_reported", confirmed=True
        ),
    )
    other = new_identity(memory_db)
    with memory_api(
        memory_db,
        authenticate_as=authenticate_as,
        as_identity=other,
        research_actor_id=str(other.actor_id),
    ) as client:
        assert not any(
            row["id"] == str(fact_id) for row in client.get("/v1/memory/facts").json()["facts"]
        )
        response = client.post(
            f"/v1/memory/facts/{fact_id}/deletion", json={"expected_revision": 1}
        )
        assert response.status_code == 404
        forged = client.post(
            "/v1/memory/facts",
            json={
                "id": str(uuid4()),
                "statement": "synthetic",
                "evidence_status": "self_reported",
                "confirmed": True,
                "owner_id": str(memory_db.a.u),
            },
        )
        assert forged.status_code == 422


def test_enabled_memory_schema_failure_preserves_manual_plan_and_ready(memory_db, authenticate_as):
    from test_research_planning import profile_input

    with memory_db.owner.begin() as connection:
        connection.exec_driver_sql("ALTER SCHEMA cr_memory RENAME TO memory_unavailable")
    try:
        with memory_api(memory_db, authenticate_as=authenticate_as) as client:
            unavailable = client.get("/v1/memory/facts")
            assert unavailable.status_code == 503
            assert unavailable.json()["error"]["code"] == "MEMORY_UNAVAILABLE"
            assert client.get("/health/ready").status_code == 200
            task = str(uuid4())
            response = client.post(
                "/v1/research-plans", json={"task_id": task, "input": profile_input()}
            )
            assert response.status_code == 201, response.text
            plan = response.json()
            response = client.post(
                f"/v1/research-tasks/{task}/plan/decision",
                json={"revision": 1, "digest": plan["digest"], "decision": "confirmed"},
            )
            assert response.status_code == 200, response.text
    finally:
        with memory_db.owner.begin() as connection:
            connection.exec_driver_sql("ALTER SCHEMA memory_unavailable RENAME TO cr_memory")


@pytest.mark.parametrize("compete_with_delete", [False, True])
def test_memory_revision_races_have_one_winner_and_no_stale_commit(memory_db, compete_with_delete):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    database = memory_db
    identifier = uuid4()
    create_fact(
        database.app,
        database.a.context,
        CreateFact(
            id=identifier,
            statement=f"race original {identifier}",
            evidence_status="self_reported",
            confirmed=True,
        ),
    )
    barrier = Barrier(2, timeout=10)
    participants = create_engine(
        database.app.url,
        hide_parameters=True,
        pool_size=2,
        max_overflow=0,
        connect_args={"options": "-c statement_timeout=5000"},
    )

    def compete(index):
        barrier.wait()
        try:
            if index == 1 and compete_with_delete:
                return decide_fact(
                    participants,
                    database.a.context,
                    identifier,
                    FactDecision(expected_revision=1),
                    delete=True,
                )
            return correct_fact(
                participants,
                database.a.context,
                identifier,
                CorrectFact(
                    expected_revision=1,
                    statement=f"race correction {identifier} {index}",
                    evidence_status="self_reported",
                    confirmed=True,
                ),
            )
        except MemoryError as error:
            return error.code

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            pending = [executor.submit(compete, index) for index in range(2)]
            results = [future.result(timeout=20) for future in pending]
    finally:
        participants.dispose()
    winners = [result for result in results if isinstance(result, dict)]
    assert len(winners) == 1, results
    assert len([result for result in results if isinstance(result, str)]) == 1
    assert all(
        result in {"memory_revision_conflict", "memory_not_found"}
        for result in results
        if isinstance(result, str)
    )
    with database.owner.connect() as connection:
        row = (
            connection.execute(
                text("SELECT revision,status,statement,excerpt FROM cr_memory.facts WHERE id=:id"),
                {"id": identifier},
            )
            .mappings()
            .one()
        )
    assert row["revision"] == 2 and row["status"] == winners[0]["status"]
    if row["status"] == "deleted":
        assert row["statement"] is None and row["excerpt"] is None
    else:
        assert row["statement"] == winners[0]["statement"]


def test_memory_routes_require_authentication_before_body_validation(memory_db):
    with memory_api(memory_db) as client:
        assert client.get("/v1/memory/facts?page=invalid").status_code == 401
        for path in (
            "",
            "/selection",
            "/invalid/correction",
            "/invalid/deletion",
            "/invalid/invalidation",
        ):
            assert client.post("/v1/memory/facts" + path, json={}).status_code == 401
        client.headers.pop("Origin")
        assert client.post("/v1/memory/facts", json={}).status_code == 403


def test_revoked_memory_identity_returns_access_denied_not_degradation(memory_db, authenticate_as):
    database = memory_db
    with database.owner.begin() as connection:
        connection.execute(
            text("UPDATE memberships SET status='revoked' WHERE workspace_id=:w AND user_id=:u"),
            {"w": database.a.w, "u": database.b.u},
        )
    try:
        identity = WorkspaceContext(database.a.w, database.b.u)
        with memory_api(
            database,
            authenticate_as=authenticate_as,
            as_identity=identity,
            research_actor_id=str(database.b.u),
        ) as client:
            requests = [
                ("get", "/v1/memory/facts", None),
                (
                    "post",
                    "/v1/memory/facts",
                    {
                        "id": str(uuid4()),
                        "statement": "synthetic",
                        "evidence_status": "self_reported",
                        "confirmed": True,
                    },
                ),
                (
                    "post",
                    "/v1/memory/facts/selection",
                    {"facts": [{"id": str(uuid4()), "revision": 1}]},
                ),
            ]
            for method, path, body in requests:
                response = client.request(
                    method, path, **({"json": body} if body is not None else {})
                )
                assert response.status_code == 403, response.text
                assert response.json()["error"]["code"] == "ACCESS_DENIED"
    finally:
        with database.owner.begin() as connection:
            connection.execute(
                text("UPDATE memberships SET status='active' WHERE workspace_id=:w AND user_id=:u"),
                {"w": database.a.w, "u": database.b.u},
            )


def test_concurrent_identical_memory_creates_share_one_persisted_result(memory_db):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from sqlalchemy import event

    identifier = uuid4()
    request = CreateFact(
        id=identifier,
        statement=f"concurrent save {identifier}",
        evidence_status="self_reported",
        confirmed=True,
    )
    barrier = Barrier(2, timeout=10)
    participants = create_engine(
        memory_db.app.url,
        hide_parameters=True,
        pool_size=2,
        max_overflow=0,
        connect_args={"options": "-c statement_timeout=5000"},
    )

    def synchronize_insert(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO cr_memory.facts"):
            barrier.wait()

    event.listen(participants, "before_cursor_execute", synchronize_insert)
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            pending = [
                executor.submit(create_fact, participants, memory_db.a.context, request)
                for _ in range(2)
            ]
            results = [future.result(timeout=20) for future in pending]
    finally:
        event.remove(participants, "before_cursor_execute", synchronize_insert)
        participants.dispose()
    assert results[0] == results[1]
    assert results[0]["revision"] == 1
    with memory_db.owner.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT count(*) FROM cr_memory.facts WHERE id=:id"), {"id": identifier}
            )
            == 1
        )
    with pytest.raises(MemoryError, match="memory_id_conflict"):
        create_fact(
            memory_db.app,
            memory_db.a.context,
            request.model_copy(update={"statement": "different content"}),
        )
