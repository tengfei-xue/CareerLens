"""Real isolated PostgreSQL checks for the v2 evidence seal and adapter dispatch."""

import hashlib
import json
from types import SimpleNamespace
from urllib.parse import quote
from uuid import uuid4

import pytest
from cr_core.research.ledger_coordinator import prepare_operation
from cr_core.research.ledger_json import canonical_sha256
from cr_core.research.model_plans import create_model_plan, decide_model_plan
from cr_core.research.model_v2 import (
    evidence_items,
    read_evidence_seal,
    seal_evidence,
    seal_manifest_sha256,
)
from cr_core.research.planning import ProfileInput
from cr_core.research.tasks import RunLease
from cr_core.sources.acquire import validate_url
from cr_core.sources.markdown import MarkdownLocator
from cr_core.sources.retrieval import EvidenceReference
from cr_core.tenancy import workspace_session
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_model_plan_consent import add_account, quota
from test_model_planning import synthetic_config
from test_research_planning import profile_input

pytestmark = pytest.mark.integration

BASE_URL = "https://raw.githubusercontent.com/langchain-ai/langgraph/"
OWNER = "v2-adapter-worker"


def make_url(path, commit="a" * 40):
    return BASE_URL + commit + "/" + path


def confirmed_run(db, paths=None):
    paths = paths or ["evidence-" + uuid4().hex + ".md"]
    urls = [make_url(path) for path in paths]
    request_data = profile_input()
    request_data["source_urls"] = urls
    request = ProfileInput.model_validate(request_data)
    account_id = add_account(db)
    task_id = uuid4()
    draft = create_model_plan(
        db.app,
        db.a.context,
        task_id,
        request,
        account_id,
        synthetic_config(),
        quota(),
    )
    confirmed = decide_model_plan(
        db.app,
        db.a.context,
        task_id,
        draft["revision"],
        draft["digest"],
        "confirmed",
        synthetic_config(),
    )
    lease = make_running(db, task_id, draft, confirmed)
    return SimpleNamespace(
        task_id=task_id,
        account_id=account_id,
        run_id=lease.run_id,
        revision=draft["revision"],
        digest=draft["digest"],
        goal=lease.goal,
        urls=urls,
        lease=lease,
    )


def make_running(db, task_id, draft, confirmed):
    with workspace_session(db.app, db.a.context) as session:
        row = (
            session.execute(
                text("""
                UPDATE research_runs
                SET status='running', lease_owner=:owner,
                    lease_until=now()+interval '5 minutes',
                    fencing_token=fencing_token+1,
                    started_at=coalesce(started_at,now())
                WHERE workspace_id=:workspace AND id=:run
                RETURNING task_id,id,generation,fencing_token,input_snapshot,budget
                """),
                {
                    "workspace": db.a.w,
                    "run": confirmed["run_id"],
                    "owner": OWNER,
                },
            )
            .mappings()
            .one()
        )
        session.execute(
            text("""
            UPDATE research_tasks
            SET status='running',version=version+1,updated_at=now()
            WHERE workspace_id=:workspace AND id=:task
            """),
            {"workspace": db.a.w, "task": task_id},
        )
        goal = session.scalar(
            text("SELECT goal FROM research_tasks WHERE workspace_id=:workspace AND id=:task"),
            {"workspace": db.a.w, "task": task_id},
        )
    return RunLease(
        row["task_id"],
        row["id"],
        row["generation"],
        row["fencing_token"],
        goal,
        row["input_snapshot"],
        row["budget"],
        OWNER,
    )


def add_source(db, url, *, chunks=1):
    identity = validate_url(url)
    source_id, version_id = uuid4(), uuid4()
    canonical_uri = identity.repository_uri + "#" + quote(identity.path, safe="/-._~")
    texts = [f"synthetic evidence {identity.path} {ordinal}" for ordinal in range(chunks)]
    locators = []
    for ordinal, value in enumerate(texts):
        locators.append(
            MarkdownLocator(
                source=identity,
                snapshot_sha256=hashlib.sha256((url + "snapshot").encode()).hexdigest(),
                chunk_sha256=hashlib.sha256(value.encode()).hexdigest(),
                line_start=1,
                line_end=1,
                char_start=0,
                char_end=len(value),
                byte_start=0,
                byte_end=len(value.encode()),
            )
        )
    content_hash = hashlib.sha256((url + "content").encode()).hexdigest()
    manifest_sha256 = hashlib.sha256((url + "manifest").encode()).hexdigest()
    chunk_ids = [uuid4() for _ in texts]
    with db.owner.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO sources(id,workspace_id,kind,status,canonical_uri,access_scope)
            VALUES (:source,:workspace,'repository','active',:uri,'workspace')
            """),
            {"source": source_id, "workspace": db.a.w, "uri": canonical_uri},
        )
        conn.execute(
            text("""
            INSERT INTO source_versions(
                id,workspace_id,source_id,content_hash,commit_sha,object_key,
                storage_format,manifest_sha256,parser_version,index_config_version,index_status)
            VALUES (:version,:workspace,:source,:content,:commit,:object_key,
                'sha256-v1',:manifest,'test-1','test-1','indexing')
            """),
            {
                "version": version_id,
                "workspace": db.a.w,
                "source": source_id,
                "content": content_hash,
                "commit": identity.commit_sha,
                "object_key": f"synthetic/{identity.path}/{identity.commit_sha}",
                "manifest": manifest_sha256,
            },
        )
        for ordinal, (chunk_id, value, locator) in enumerate(
            zip(chunk_ids, texts, locators, strict=True)
        ):
            conn.execute(
                text("""
                INSERT INTO chunks(
                    id,workspace_id,source_version_id,ordinal,text,locator_json,content_hash)
                VALUES (:chunk,:workspace,:version,:ordinal,:text,CAST(:locator AS jsonb),:hash)
                """),
                {
                    "chunk": chunk_id,
                    "workspace": db.a.w,
                    "version": version_id,
                    "ordinal": ordinal,
                    "text": value,
                    "locator": json.dumps(locator.model_dump(mode="json"), ensure_ascii=False),
                    "hash": locator.chunk_sha256,
                },
            )
        conn.execute(
            text(
                "UPDATE source_versions SET index_status='ready' WHERE workspace_id=:workspace AND id=:version"
            ),
            {"workspace": db.a.w, "version": version_id},
        )
        conn.execute(
            text(
                "UPDATE sources SET active_version_id=:version WHERE workspace_id=:workspace AND id=:source"
            ),
            {"workspace": db.a.w, "version": version_id, "source": source_id},
        )
    refs = tuple(
        EvidenceReference(
            source_id=source_id,
            source_version_id=version_id,
            chunk_id=chunk_id,
            text=value,
            locator=locator,
        )
        for chunk_id, value, locator in zip(chunk_ids, texts, locators, strict=True)
    )
    return SimpleNamespace(source_id=source_id, version_id=version_id, refs=refs)


def seal_sql(db, lease, scope, items):
    with workspace_session(db.app, db.a.context) as session:
        return session.scalar(
            text("""
            SELECT cr_model_seal_evidence(
                :run,:owner,:fence,CAST(:scope AS jsonb),:manifest,CAST(:items AS jsonb))
            """),
            {
                "run": lease.run_id,
                "owner": lease.owner,
                "fence": lease.fencing_token,
                "scope": json.dumps(scope, ensure_ascii=False, separators=(",", ":")),
                "manifest": seal_manifest_sha256(items),
                "items": json.dumps(items, ensure_ascii=False, separators=(",", ":")),
            },
        )


def count(db, sql, **params):
    with db.owner.connect() as conn:
        return conn.scalar(text(sql), params)


def binding_for(db, run, config, payload, items):
    return {
        "version": "model-binding-v1",
        "workspace_id": str(db.a.w),
        "task_id": str(run.task_id),
        "run_id": str(run.run_id),
        "account_id": str(run.account_id),
        "goal_sha256": hashlib.sha256(run.goal.encode()).hexdigest(),
        "plan_revision": run.revision,
        "plan_digest": run.digest,
        "config_sha256": canonical_sha256(config),
        "payload_sha256": hashlib.sha256(payload).hexdigest(),
        "evidence_sha256": canonical_sha256(items),
        "provider": "deepseek",
        "model": "deepseek-flash",
        "endpoint": "deepseek-beta-chat-completions",
        "graph_version": "research-model-v2",
    }


def prepare(db, run, items, payload=b'{"synthetic":true}'):
    config = synthetic_config().model_dump(mode="json")
    binding = binding_for(db, run, config, payload, items)
    return prepare_operation(
        db.app,
        db.a.context,
        run.run_id,
        config=config,
        binding=binding,
        payload=payload,
        evidence=tuple(items),
    )


def test_first_seal_succeeds_and_is_idempotent(db):
    run = confirmed_run(db)
    source = add_source(db, run.urls[0], chunks=2)
    scope, items = evidence_items(db.app, db.a.context, source.refs)
    first = seal_evidence(db.app, db.a.context, run.lease, source.refs)
    assert first == seal_sql(db, run.lease, scope, items)
    assert len(read_evidence_seal(db.app, db.a.context, first)) == 2
    assert (
        count(
            db,
            "SELECT count(*) FROM model_run_evidence_seals WHERE workspace_id=:workspace AND run_id=:run",
            workspace=db.a.w,
            run=run.run_id,
        )
        == 1
    )
    assert (
        count(
            db,
            "SELECT jsonb_array_length(source_scope_json) FROM model_run_evidence_seals WHERE workspace_id=:workspace AND id=:seal",
            workspace=db.a.w,
            seal=first,
        )
        == 1
    )
    with pytest.raises(DBAPIError) as err:
        seal_evidence(db.app, db.a.context, run.lease, source.refs[1:])
    assert err.value.orig.sqlstate == "23505"


def test_extra_source_scope_is_rejected_by_sql(db):
    run = confirmed_run(db, ["scope-a-" + uuid4().hex + ".md", "scope-b-" + uuid4().hex + ".md"])
    first, second = add_source(db, run.urls[0]), add_source(db, run.urls[1])
    first_scope, first_items = evidence_items(db.app, db.a.context, first.refs)
    second_scope, _ = evidence_items(db.app, db.a.context, second.refs)
    with pytest.raises(DBAPIError) as err:
        seal_sql(db, run.lease, first_scope + second_scope, first_items)
    assert err.value.orig.sqlstate == "23514"
    assert (
        count(
            db,
            "SELECT count(*) FROM model_run_evidence_seals WHERE workspace_id=:workspace AND run_id=:run",
            workspace=db.a.w,
            run=run.run_id,
        )
        == 0
    )


def test_duplicate_source_scope_is_rejected_by_sql(db):
    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    scope, items = evidence_items(db.app, db.a.context, source.refs)
    with pytest.raises(DBAPIError) as err:
        seal_sql(db, run.lease, scope + scope, items)
    assert err.value.orig.sqlstate == "23514"


def test_item_scope_mismatch_is_rejected_by_sql(db):
    run = confirmed_run(db, ["item-a-" + uuid4().hex + ".md", "item-b-" + uuid4().hex + ".md"])
    first, second = add_source(db, run.urls[0]), add_source(db, run.urls[1])
    first_scope, _ = evidence_items(db.app, db.a.context, first.refs)
    _, second_items = evidence_items(db.app, db.a.context, second.refs)
    with pytest.raises(DBAPIError) as err:
        seal_sql(db, run.lease, first_scope, second_items)
    assert err.value.orig.sqlstate == "23514"


def test_unconfirmed_source_is_rejected_by_sql(db):
    run = confirmed_run(db)
    unconfirmed = add_source(db, make_url("unconfirmed-" + uuid4().hex + ".md"))
    scope, items = evidence_items(db.app, db.a.context, unconfirmed.refs)
    with pytest.raises(DBAPIError) as err:
        seal_sql(db, run.lease, scope, items)
    assert err.value.orig.sqlstate == "23514"


def test_v2_prepare_requires_exact_sealed_evidence(db):
    run = confirmed_run(db)
    source = add_source(db, run.urls[0], chunks=2)
    first_scope, first_items = evidence_items(db.app, db.a.context, source.refs[:1])
    _, second_items = evidence_items(db.app, db.a.context, source.refs[1:])
    with pytest.raises(DBAPIError) as err:
        prepare(db, run, second_items)
    assert err.value.orig.sqlstate == "23514"
    assert (
        count(
            db,
            "SELECT count(*) FROM tool_operations WHERE workspace_id=:workspace AND run_id=:run",
            workspace=db.a.w,
            run=run.run_id,
        )
        == 0
    )
    seal_sql(db, run.lease, first_scope, first_items)
    with pytest.raises(DBAPIError) as err:
        prepare(db, run, second_items)
    assert err.value.orig.sqlstate == "23514"
    assert (
        count(
            db,
            "SELECT count(*) FROM tool_operations WHERE workspace_id=:workspace AND run_id=:run",
            workspace=db.a.w,
            run=run.run_id,
        )
        == 0
    )
    prepared = prepare(db, run, first_items)
    assert prepared.operation_id
    with db.owner.connect() as conn:
        row = (
            conn.execute(
                text("""
                SELECT adapter_version,report_schema,status,
                       operation_config_json->>'config_version',
                       operation_config_json->>'payload_version'
                FROM tool_operations
                WHERE workspace_id=:workspace AND run_id=:run
                """),
                {"workspace": db.a.w, "run": run.run_id},
            )
            .mappings()
            .one()
        )
    assert tuple(row.values()) == (
        "deepseek-strict-profile-report-v2",
        "research-report-v1",
        "PREPARED",
        "model-config-v3",
        "profile-report-payload-v2",
    )


def test_confirmed_plan_rejects_incomplete_prepared_operation(db):
    run = confirmed_run(db)
    config = synthetic_config().model_dump(mode="json")
    payload = b'{"synthetic":true}'
    # Empty evidence satisfies the older ledger binding checks but must be
    # rejected by the G1-B consent extension (no sealed evidence, no operation).
    binding = binding_for(db, run, config, payload, [])
    values = {
        "workspace_id": db.a.w,
        "id": uuid4(),
        "task_id": run.task_id,
        "run_id": run.run_id,
        "account_id": run.account_id,
        "operation_slot": "report.generate.v1",
        "classification": "paid_model",
        "status": "PREPARED",
        "plan_revision": run.revision,
        "plan_digest": run.digest,
        "binding_json": json.dumps(binding, ensure_ascii=False),
        "binding_sha256": canonical_sha256(binding),
        "payload_sha256": hashlib.sha256(payload).hexdigest(),
        "payload_bytes": len(payload),
        "provider": "deepseek",
        "model": "deepseek-flash",
        "adapter_version": "deepseek-strict-profile-report-v2",
        "report_schema": "research-report-v1",
        "config_sha256": canonical_sha256(config),
        "operation_config_json": json.dumps(config, ensure_ascii=False),
    }
    with pytest.raises(DBAPIError) as err, db.owner.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO tool_operations(
                workspace_id,id,task_id,run_id,account_id,operation_slot,classification,status,
                plan_revision,plan_digest,binding_json,binding_sha256,payload_sha256,payload_bytes,
                provider,model,adapter_version,report_schema,config_sha256,operation_config_json)
            VALUES (:workspace_id,:id,:task_id,:run_id,:account_id,:operation_slot,:classification,:status,
                :plan_revision,:plan_digest,CAST(:binding_json AS jsonb),:binding_sha256,:payload_sha256,
                :payload_bytes,:provider,:model,:adapter_version,:report_schema,:config_sha256,
                CAST(:operation_config_json AS jsonb))
            """),
            values,
        )
    assert err.value.orig.sqlstate == "23514"
    assert "confirmed profile plan mismatch" in str(err.value.orig)
    assert (
        count(
            db,
            "SELECT count(*) FROM tool_operations WHERE workspace_id=:workspace AND run_id=:run",
            workspace=db.a.w,
            run=run.run_id,
        )
        == 0
    )


def test_confirmed_plan_rejects_operation_evidence_not_in_seal(db):
    run = confirmed_run(db)
    source = add_source(db, run.urls[0], chunks=2)
    first_scope, first_items = evidence_items(db.app, db.a.context, source.refs[:1])
    _, second_items = evidence_items(db.app, db.a.context, source.refs[1:])
    seal_sql(db, run.lease, first_scope, first_items)
    config = synthetic_config().model_dump(mode="json")
    payload = b'{"synthetic":true}'
    binding = binding_for(db, run, config, payload, second_items)
    operation_id = uuid4()
    values = {
        "workspace_id": db.a.w,
        "id": operation_id,
        "task_id": run.task_id,
        "run_id": run.run_id,
        "account_id": run.account_id,
        "operation_slot": "report.generate.v1",
        "classification": "paid_model",
        "status": "PREPARED",
        "plan_revision": run.revision,
        "plan_digest": run.digest,
        "binding_json": json.dumps(binding, ensure_ascii=False),
        "binding_sha256": canonical_sha256(binding),
        "payload_sha256": hashlib.sha256(payload).hexdigest(),
        "payload_bytes": len(payload),
        "provider": "deepseek",
        "model": "deepseek-flash",
        "adapter_version": "deepseek-strict-profile-report-v2",
        "report_schema": "research-report-v1",
        "config_sha256": canonical_sha256(config),
        "operation_config_json": json.dumps(config, ensure_ascii=False),
    }
    with pytest.raises(DBAPIError) as err, db.owner.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO tool_operations(
                workspace_id,id,task_id,run_id,account_id,operation_slot,classification,status,
                plan_revision,plan_digest,binding_json,binding_sha256,payload_sha256,payload_bytes,
                provider,model,adapter_version,report_schema,config_sha256,operation_config_json)
            VALUES (:workspace_id,:id,:task_id,:run_id,:account_id,:operation_slot,:classification,:status,
                :plan_revision,:plan_digest,CAST(:binding_json AS jsonb),:binding_sha256,:payload_sha256,
                :payload_bytes,:provider,:model,:adapter_version,:report_schema,:config_sha256,
                CAST(:operation_config_json AS jsonb))
            """),
            values,
        )
        for item in second_items:
            conn.execute(
                text("""
                INSERT INTO tool_operation_evidence(
                    workspace_id,operation_id,ordinal,evidence_id,source_id,source_version_id,
                    chunk_id,source_sha256,manifest_sha256,chunk_sha256,locator_sha256,locator_json)
                VALUES (:workspace_id,:operation_id,:ordinal,:evidence_id,:source_id,
                    :source_version_id,:chunk_id,:source_sha256,:manifest_sha256,:chunk_sha256,
                    :locator_sha256,CAST(:locator_json AS jsonb))
                """),
                {
                    "workspace_id": db.a.w,
                    "operation_id": operation_id,
                    **item,
                    "locator_json": json.dumps(item["locator_json"], ensure_ascii=False),
                },
            )
    assert err.value.orig.sqlstate == "23514"
    assert "confirmed profile plan mismatch" in str(err.value.orig)
    assert (
        count(
            db,
            "SELECT count(*) FROM tool_operations WHERE workspace_id=:workspace AND run_id=:run",
            workspace=db.a.w,
            run=run.run_id,
        )
        == 0
    )


def test_v3_config_with_wrong_adapter_or_payload_is_rejected(db):
    run = confirmed_run(db)
    config = synthetic_config().model_dump(mode="json")
    payload = b'{"synthetic":true}'
    binding = binding_for(db, run, config, payload, [])
    base = {
        "workspace_id": db.a.w,
        "id": uuid4(),
        "task_id": run.task_id,
        "run_id": run.run_id,
        "account_id": run.account_id,
        "operation_slot": "report.generate.v1",
        "classification": "paid_model",
        "status": "PREPARED",
        "plan_revision": run.revision,
        "plan_digest": run.digest,
        "binding_json": json.dumps(binding, ensure_ascii=False),
        "binding_sha256": canonical_sha256(binding),
        "payload_sha256": hashlib.sha256(payload).hexdigest(),
        "payload_bytes": len(payload),
        "provider": "deepseek",
        "model": "deepseek-flash",
        "report_schema": "research-report-v1",
    }
    for adapter, config_value in (
        ("deepseek-strict-report-v1", config),
        (
            "deepseek-strict-profile-report-v2",
            {**config, "payload_version": "profile-report-payload-v1"},
        ),
    ):
        values = {
            **base,
            "id": uuid4(),
            "adapter_version": adapter,
            "config_sha256": canonical_sha256(config_value),
            "operation_config_json": json.dumps(config_value, ensure_ascii=False),
        }
        with pytest.raises(DBAPIError) as err, db.owner.begin() as conn:
            conn.execute(
                text("""
                INSERT INTO tool_operations(
                    workspace_id,id,task_id,run_id,account_id,operation_slot,classification,status,
                    plan_revision,plan_digest,binding_json,binding_sha256,payload_sha256,payload_bytes,
                    provider,model,adapter_version,report_schema,config_sha256,operation_config_json)
                VALUES (:workspace_id,:id,:task_id,:run_id,:account_id,:operation_slot,:classification,:status,
                    :plan_revision,:plan_digest,CAST(:binding_json AS jsonb),:binding_sha256,:payload_sha256,
                    :payload_bytes,:provider,:model,:adapter_version,:report_schema,:config_sha256,
                    CAST(:operation_config_json AS jsonb))
                """),
                values,
            )
        assert err.value.orig.sqlstate == "23514"
    assert (
        count(
            db,
            "SELECT count(*) FROM tool_operations WHERE workspace_id=:workspace AND run_id=:run",
            workspace=db.a.w,
            run=run.run_id,
        )
        == 0
    )
