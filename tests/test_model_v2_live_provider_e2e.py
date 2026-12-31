"""P1-4 live-provider business acceptance: one explicit, bounded request.

Every node here is offline by default. The single live node is skipped unless
``RUN_REAL_MODEL=1`` and ``DEEPSEEK_API_KEY`` are both present in the process
environment; it never reads a key from disk, never prints it, and never replays.
"""

from __future__ import annotations

import ast
import asyncio
import hashlib
import inspect
import json
import os
import textwrap
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from cr_core.config import Settings
from cr_core.research import workflow
from cr_core.research.generation import GenerationConfig, GenerationError
from cr_core.research.ledger_json import canonical_sha256
from cr_core.research.model_http import DeepSeekHTTPTransport
from cr_core.research.model_planning import ModelQuota
from cr_core.research.model_plans import create_model_plan, decide_model_plan
from cr_core.research.model_providers import route_for_model
from cr_core.research.planning import ProfileInput
from cr_core.research.report import load_published_report
from cr_core.research.workflow import execute_claimed_run
from cr_core.sources.retrieval import EvidenceReference, read_evidence
from cr_core.sources.snapshot import load_snapshot
from sqlalchemy import text
from test_database import db as db
from test_model_planning import synthetic_config
from test_model_v2_real_snapshot_publication import make_running, publication_row, run_url
from test_model_v2_real_snapshot_worker_e2e import (
    E2E_ACTOR_ID,
    E2E_WORKSPACE_ID,
    _assert_publication_ledger_link,
    _readback_store,
)
from test_model_v2_real_snapshot_worker_e2e import (
    model_dir as model_dir,
)
from test_model_v2_real_snapshot_worker_e2e import (
    object_store as object_store,
)
from test_model_v2_real_snapshot_worker_e2e import (
    snapshot_dir as snapshot_dir,
)
from test_research_planning import profile_input

# Official DeepSeek V4.1 Flash peak prices bound to CNY through an
# ultra-conservative 50 CNY/USD ceiling and a 5x safety multiplier.
# `product_model_id` is the allowlist value written to the ledger; the official
# List Models page exposes the display name and the 2026-10-17 update names the
# served model version explicitly. Neither page is an immutable snapshot.
PRODUCT_MODEL_ID = "deepseek-flash"
OFFICIAL_MODEL_NAME = "DeepSeek-V4.1-Flash-1017"
MODEL_BINDING_BASIS = (
    "official List Models exposes id=deepseek-flash with name DeepSeek-V4.1-Flash; "
    "the 2026-10-17 update names the served version DeepSeek-V4.1-Flash-1017"
)
MAX_REQUEST_BYTES = 125_000
# One byte per token is the coarsest possible bound, so 125000 request bytes
# yield at most 125000 tokens. This is a deliberately conservative ceiling,
# not a measured token count for any real payload.
INPUT_CEILING_TOKENS_BYTE_DERIVED = MAX_REQUEST_BYTES

PRICE_EVIDENCE = {
    "pricing_source": "https://api-docs.deepseek.com/quick_start/pricing/",
    "pricing_source_sha256": ("579412351262de19f1b067420542d042dc9433f389be6d252d0f4c41b82f515b"),
    "list_models_source": "https://api-docs.deepseek.com/api/list-models/",
    "list_models_source_sha256": (
        "3122073aace944448ddf77234d594df44683d4cce7f1a1154197f05fcfdf7c1b"
    ),
    "updates_source": "https://api-docs.deepseek.com/updates/",
    "updates_source_sha256": ("cebed7147f68c2fbbba2f1c80cf86a7a7a0efe160326760bc99588ec9246a7ee"),
    "fetched_utc": "2026-11-03T04:25:21Z",
    "evidence_kind": "fetched_page_digest_not_immutable_snapshot",
    "price_variability": "official page states prices may change",
    "product_model_id": PRODUCT_MODEL_ID,
    "official_model_name": OFFICIAL_MODEL_NAME,
    "list_models_display_name": "DeepSeek-V4.1-Flash",
    "pricing_table_model_version": "DeepSeek-V4.1-Flash-1017",
    "model_binding_basis": MODEL_BINDING_BASIS,
    "peak_input_cache_miss_usd_micro_per_million": 300_000,
    "peak_output_usd_micro_per_million": 1_200_000,
    "off_peak_input_cache_miss_usd_micro_per_million": 150_000,
    "off_peak_output_usd_micro_per_million": 600_000,
    "off_peak_rule": "off-peak rates are half of peak rates",
    "billing_basis": "peak rates used for worst-case hold",
    "peak_hours_utc": "01:00-04:00,06:00-10:00 Mon-Fri excluding CN public holidays",
    "cny_per_usd_ceiling": 50,
    "safety_multiplier": 5,
    "input_rate_micro_per_million": 75_000_000,
    "output_rate_micro_per_million": 300_000_000,
    "input_ceiling_tokens_byte_derived": INPUT_CEILING_TOKENS_BYTE_DERIVED,
    "output_ceiling_tokens": 2048,
    "cost_limit_micro": 10_000_000,
    "recorded_utc": "2026-11-03",
}
PRICE_EVIDENCE_SHA256 = "1e4f1f4359786261a5c215043756b816dbe4211f6fecf7afd0869a86853cb509"

LIVE_PRICE = {
    "input_ceiling": INPUT_CEILING_TOKENS_BYTE_DERIVED,
    "output_ceiling": 2048,
    "input_rate_micro": 75_000_000,
    "output_rate_micro": 300_000_000,
    "fixed_micro": 0,
    "rounding": "ceil_total_v1",
    "bounds_evidence_sha256": PRICE_EVIDENCE_SHA256,
}
LIVE_QUOTA = ModelQuota(
    request_limit=1,
    input_token_limit=125_000,
    output_token_limit=2048,
    cost_limit_micro=10_000_000,
)
EXPECTED_HOLD_MICRO = 9_989_400  # ceil((125000*75e6 + 2048*300e6) / 1e6) = 9.9894 CNY

LIVE_OPT_IN = os.environ.get("RUN_REAL_MODEL") == "1"
LIVE_KEY_PRESENT = bool(os.environ.get("DEEPSEEK_API_KEY"))


def _live_config():
    """Single source of truth for the live consent limits."""

    return synthetic_config().model_copy(
        update={
            "allow_network": True,
            "max_tokens": 2048,
            "max_output_tokens": 2048,
            "max_requests": 1,
            # ConsentConfig.check_limits requires these two to match.
            "max_input_bytes": MAX_REQUEST_BYTES,
            "max_request_bytes": MAX_REQUEST_BYTES,
        }
    )


@pytest.fixture
def pinned_workspace(db):
    """Provision the same pinned workspace used by the P1-3 harness.

    Kept local (non-autouse) so the offline nodes above stay database-free.
    """

    from cr_core.tenancy import WorkspaceContext

    saved = db.a
    workspace, actor = E2E_WORKSPACE_ID, E2E_ACTOR_ID
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users(id,issuer,external_subject) "
                "VALUES (:u,'https://synthetic.invalid',:subject) "
                "ON CONFLICT (id) DO NOTHING"
            ),
            {"u": actor, "subject": str(actor)},
        )
        conn.execute(
            text(
                "INSERT INTO workspaces(id,name) VALUES (:w,'live provider fixture') "
                "ON CONFLICT (id) DO NOTHING"
            ),
            {"w": workspace},
        )
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) "
                "SELECT :id,:w,:u,'owner' "
                "WHERE NOT EXISTS (SELECT 1 FROM memberships "
                "WHERE workspace_id=:w AND user_id=:u)"
            ),
            {"id": uuid4(), "w": workspace, "u": actor},
        )
    db.a = SimpleNamespace(w=workspace, u=actor, context=WorkspaceContext(workspace, actor))
    try:
        yield
    finally:
        db.a = saved


def _hold_micro(price: dict) -> int:
    """Mirror of migration 0014's reservation formula (integer ceil)."""

    numerator = (
        price["input_ceiling"] * price["input_rate_micro"]
        + price["output_ceiling"] * price["output_rate_micro"]
    )
    return -(-numerator // 1_000_000) + price["fixed_micro"]


def _add_live_account(db):
    """Persist the dedicated budget account for this single live run."""

    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC)
    values = {
        "workspace_id": db.a.w,
        "id": uuid4(),
        "authorization_version": uuid4().hex,
        "owner_actor_id": db.a.u,
        "authorized_by": db.a.u,
        "authorization_evidence_sha256": PRICE_EVIDENCE_SHA256,
        "provider": "deepseek",
        "model": PRODUCT_MODEL_ID,
        "currency": "CNY",
        "pricing_version": uuid4().hex,
        "pricing_json": LIVE_PRICE,
        "pricing_sha256": canonical_sha256(LIVE_PRICE),
        "enabled": True,
        "blocked": False,
        "breached": False,
        "valid_from": now - timedelta(days=1),
        "expires_at": now + timedelta(days=1),
        "authorized_at": now,
        "request_limit": LIVE_QUOTA.request_limit,
        "input_token_limit": LIVE_QUOTA.input_token_limit,
        "output_token_limit": LIVE_QUOTA.output_token_limit,
        "cost_limit_micro": LIVE_QUOTA.cost_limit_micro,
    }
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO model_budget_accounts("
                "workspace_id,id,authorization_version,owner_actor_id,authorized_by,"
                "authorization_evidence_sha256,provider,model,currency,pricing_version,"
                "pricing_json,pricing_sha256,enabled,blocked,breached,valid_from,expires_at,"
                "authorized_at,request_limit,input_token_limit,output_token_limit,"
                "cost_limit_micro) "
                "VALUES (:workspace_id,:id,:authorization_version,:owner_actor_id,:authorized_by,"
                ":authorization_evidence_sha256,:provider,:model,:currency,:pricing_version,"
                "CAST(:pricing_json AS jsonb),:pricing_sha256,:enabled,:blocked,:breached,"
                ":valid_from,:expires_at,:authorized_at,:request_limit,:input_token_limit,"
                ":output_token_limit,:cost_limit_micro)"
            ),
            {
                **values,
                "pricing_json": json.dumps(LIVE_PRICE, separators=(",", ":")),
            },
        )
    return values["id"]


def test_price_evidence_digest_is_bound():
    assert canonical_sha256(PRICE_EVIDENCE) == PRICE_EVIDENCE_SHA256
    assert PRICE_EVIDENCE["product_model_id"] == PRODUCT_MODEL_ID == "deepseek-flash"
    assert PRICE_EVIDENCE["official_model_name"] == OFFICIAL_MODEL_NAME
    assert (
        PRICE_EVIDENCE["input_ceiling_tokens_byte_derived"]
        == LIVE_PRICE["input_ceiling"]
        == MAX_REQUEST_BYTES
    )
    factor = PRICE_EVIDENCE["cny_per_usd_ceiling"] * PRICE_EVIDENCE["safety_multiplier"]
    assert (
        PRICE_EVIDENCE["peak_input_cache_miss_usd_micro_per_million"] * factor
        == PRICE_EVIDENCE["input_rate_micro_per_million"]
    )
    assert (
        PRICE_EVIDENCE["peak_output_usd_micro_per_million"] * factor
        == PRICE_EVIDENCE["output_rate_micro_per_million"]
    )
    # Off-peak is exactly half of peak on the official page.
    assert (
        PRICE_EVIDENCE["off_peak_input_cache_miss_usd_micro_per_million"] * 2
        == PRICE_EVIDENCE["peak_input_cache_miss_usd_micro_per_million"]
    )
    assert (
        PRICE_EVIDENCE["off_peak_output_usd_micro_per_million"] * 2
        == PRICE_EVIDENCE["peak_output_usd_micro_per_million"]
    )


def test_live_budget_is_hard_bounded():
    hold = _hold_micro(LIVE_PRICE)
    assert hold == EXPECTED_HOLD_MICRO
    assert hold == 9_989_400
    assert hold / 1_000_000 == pytest.approx(9.9894)
    assert hold + LIVE_PRICE["fixed_micro"] <= LIVE_QUOTA.cost_limit_micro
    assert LIVE_QUOTA.request_limit == 1
    assert LIVE_QUOTA.input_token_limit >= LIVE_PRICE["input_ceiling"]
    assert LIVE_QUOTA.output_token_limit >= LIVE_PRICE["output_ceiling"]

    config = _live_config()
    assert config.check_limits() is config
    assert config.allow_network is True
    assert config.max_requests == 1
    assert config.max_tokens == config.max_output_tokens == 2048
    assert config.max_request_bytes == config.max_input_bytes == MAX_REQUEST_BYTES


def test_transport_refuses_without_explicit_consent():
    transport = DeepSeekHTTPTransport()
    config = GenerationConfig(allow_network=False, api_key=None, max_tokens=100)
    with pytest.raises(GenerationError) as refused:
        asyncio.run(transport.send(b"{}", config))
    assert refused.value.code == "model_network_disabled"
    assert refused.value.outcome == "not_sent"


def test_transport_has_no_retry_loop():
    source = textwrap.dedent(inspect.getsource(DeepSeekHTTPTransport.send))
    tree = ast.parse(source)
    sync_loops = [node for node in ast.walk(tree) if isinstance(node, (ast.For, ast.While))]
    assert sync_loops == []
    streams = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "stream"
    ]
    assert len(streams) == 1, "exactly one request is issued per send()"
    assert "retries=0" in source
    assert "follow_redirects=False" in source
    assert "model_timeout_unknown" in source
    assert route_for_model("deepseek-flash").url == "https://api.deepseek.com/beta/chat/completions"


def _drive_workflow_failure(monkeypatch, exc, captured=None):
    """Call the real public entry and its real failure except with fake deps."""

    import cr_core.research.workflow as wf

    lease = SimpleNamespace(
        task_id=UUID("11111111-2222-4333-8444-555555555555"),
        run_id=UUID("66666666-7777-4888-9999-aaaaaaaaaaaa"),
    )
    monkeypatch.setattr("cr_core.config.get_settings", lambda: object())
    monkeypatch.setattr(wf, "database_health", lambda _engine: None)
    monkeypatch.setattr(wf, "is_model_v2_run", lambda *_args: True)

    def finish(_e, _i, _l, _s, code, **kwargs):
        if captured is not None:
            captured.update(kwargs)
        return code

    monkeypatch.setattr(wf, "mark_run_finished", finish)
    monkeypatch.setattr(wf, "_project_committed_unknown", lambda *_args: None)

    def boom(*_args):
        raise exc

    monkeypatch.setattr(wf, "_execute_model_v2_claimed_run", boom)
    return wf.execute_claimed_run(object(), object(), lease)


def test_workflow_failure_dict_carries_length_reason(monkeypatch):
    exc = GenerationError(
        "model_output_rejected",
        outcome="rejected",
        safe_failure_stage="finish_reason",
        safe_failure_value="length",
    )
    out = _drive_workflow_failure(monkeypatch, exc)

    assert out["error"] == "model_output_rejected"
    assert out["failure_stage"] == "finish_reason"
    assert out["failure_value"] == "length"


def test_workflow_failure_dict_carries_schema_fingerprint(monkeypatch):
    fingerprint = "2|claims.0.text:string_too_long|unknowns.0:string_too_short"
    exc = GenerationError(
        "model_output_rejected",
        outcome="rejected",
        safe_failure_stage="report_schema",
        safe_failure_value=fingerprint,
    )
    out = _drive_workflow_failure(monkeypatch, exc)

    assert out["error"] == "model_output_rejected"
    assert out["failure_stage"] == "report_schema"
    assert out["failure_value"] == fingerprint

    invalid = GenerationError(
        "model_output_rejected",
        outcome="rejected",
        safe_failure_stage="report_schema",
        safe_failure_value="1|PRIVATE_PROVIDER_TEXT:extra_forbidden",
    )
    filtered = _drive_workflow_failure(monkeypatch, invalid)
    assert filtered["failure_stage"] == "report_schema"
    assert "failure_value" not in filtered


def test_workflow_failure_dict_drops_sensitive_diagnostics(monkeypatch):
    exc = GenerationError(
        "model_output_rejected",
        outcome="rejected",
        safe_failure_stage="postgresql://u:SENTINEL_PW@h/db",
        safe_failure_value="sk-SENTINEL_SECRET",
    )
    out = _drive_workflow_failure(monkeypatch, exc)

    assert out["error"] == "model_output_rejected"
    assert "failure_stage" not in out
    assert "failure_value" not in out
    rendered = repr(out)
    assert "SENTINEL_PW" not in rendered
    assert "SENTINEL_SECRET" not in rendered


def test_workflow_failure_dict_drops_valid_value_for_unknown_stage(monkeypatch):
    exc = GenerationError(
        "model_output_rejected",
        outcome="rejected",
        safe_failure_stage="not_a_real_stage",
        safe_failure_value="length",
    )
    out = _drive_workflow_failure(monkeypatch, exc)

    assert out["error"] == "model_output_rejected"
    assert "failure_stage" not in out
    assert "failure_value" not in out


def test_workflow_failure_dict_rejects_hex_for_finish_reason(monkeypatch):
    exc = GenerationError(
        "model_output_rejected",
        outcome="rejected",
        safe_failure_stage="finish_reason",
        safe_failure_value="a" * 64,
    )
    out = _drive_workflow_failure(monkeypatch, exc)

    assert out["error"] == "model_output_rejected"
    assert out["failure_stage"] == "finish_reason"
    assert "failure_value" not in out


@pytest.mark.parametrize(
    "stage",
    [
        "unknown_evidence_id",
        "duplicate_evidence_id",
        "missing_citation",
        "extract_cardinality",
    ],
)
def test_workflow_failure_dict_carries_reference_reject_stage(monkeypatch, stage):
    exc = GenerationError(
        "model_reference_rejected",
        outcome="rejected",
        safe_failure_stage=stage,
    )
    out = _drive_workflow_failure(monkeypatch, exc)

    assert out["error"] == "model_reference_rejected"
    assert out["failure_stage"] == stage
    assert "failure_value" not in out
    rendered = repr(out)
    for marker in ("SENTINEL_PW", "sk-", "prompt", "response"):
        assert marker not in rendered


def test_workflow_failure_passes_safe_detail_to_persistence(monkeypatch):
    captured = {}
    exc = GenerationError(
        "model_reference_rejected",
        outcome="rejected",
        safe_failure_stage="extract_cardinality",
    )

    _drive_workflow_failure(monkeypatch, exc, captured)

    assert captured == {"failure_detail": {"failure_stage": "extract_cardinality"}}


def test_workflow_failure_passes_no_detail_when_diagnostics_are_unsafe(monkeypatch):
    captured = {}
    exc = GenerationError(
        "model_reference_rejected",
        outcome="rejected",
        safe_failure_stage="postgresql://u:SENTINEL_PW@h/db",
        safe_failure_value="sk-SENTINEL_SECRET",
    )

    _drive_workflow_failure(monkeypatch, exc, captured)

    assert captured == {"failure_detail": None}


@pytest.mark.integration
@pytest.mark.local_model
@pytest.mark.skipif(
    not LIVE_OPT_IN or not LIVE_KEY_PRESENT,
    reason=(
        "P1-4 live provider is opt-in: set RUN_REAL_MODEL=1 and DEEPSEEK_API_KEY "
        "to allow exactly one billed request"
    ),
)
def test_worker_publishes_report_with_real_provider(
    db, pinned_workspace, snapshot_dir, model_dir, object_store, monkeypatch
):
    """One real DeepSeek request through the production worker path."""

    # The production transport must still be wired in at this point.
    assert workflow.DeepSeekHTTPTransport is DeepSeekHTTPTransport

    snapshot = load_snapshot(snapshot_dir)
    choice = object_store
    store = choice.store

    account_id = _add_live_account(db)
    task_id = uuid4()
    request_data = profile_input()
    request_data["goal"] = "LangGraph"
    request_data["job"]["text"] = "LangGraph Pregel workflow and graph state"
    request_data["source_urls"] = [run_url(snapshot)]
    request = ProfileInput.model_validate(request_data)

    config = _live_config()
    draft = create_model_plan(
        db.app, db.a.context, task_id, request, account_id, config, LIVE_QUOTA
    )
    confirmed = decide_model_plan(
        db.app,
        db.a.context,
        task_id,
        draft["revision"],
        draft["digest"],
        "confirmed",
        config,
    )
    lease = make_running(db, task_id, confirmed)

    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        **choice.s3,
        local_research_api_enabled=True,
        research_workspace_id=str(db.a.w),
        research_actor_id=str(db.a.u),
    )
    monkeypatch.setenv("research_model_dir", str(model_dir))
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings)
    monkeypatch.setattr(workflow, "storage_client", lambda _: store.client)
    monkeypatch.setattr(workflow, "acquire_markdown", lambda _: snapshot)
    # Deliberately no patch of workflow.DeepSeekHTTPTransport.

    outcome = execute_claimed_run(db.app, db.a.context, lease)
    readback = _readback_store(choice, settings)
    try:
        if not outcome.get("report_id") or not outcome.get("operation_id"):
            safe_outcome = {
                key: outcome.get(key)
                for key in (
                    "task_id",
                    "run_id",
                    "error",
                    "failure_stage",
                    "failure_value",
                )
            }
            print("SAFE_OUTCOME=" + json.dumps(safe_outcome, separators=(",", ":")))
        assert outcome.get("report_id") and outcome.get("operation_id"), (
            "provider result incomplete; see SAFE_OUTCOME"
        )
        assert workflow.DeepSeekHTTPTransport is DeepSeekHTTPTransport

        publication = publication_row(db, lease)
        assert str(publication.report_id) == outcome["report_id"]
        assert str(publication.operation_id) == outcome["operation_id"]
        assert publication.readback_sha256 == publication.manifest_sha256

        _assert_publication_ledger_link(db, SimpleNamespace(run_id=lease.run_id))

        with db.owner.connect() as conn:
            attempts = conn.execute(
                text("SELECT count(*) FROM tool_attempts WHERE workspace_id=:w AND run_id=:r"),
                {"w": db.a.w, "r": lease.run_id},
            ).scalar_one()
            usage = conn.execute(
                text(
                    "SELECT u.cost_status,u.reported_input_tokens,u.reported_output_tokens "
                    "FROM usage_ledger u JOIN tool_operations o "
                    "ON o.workspace_id=u.workspace_id AND o.id=u.operation_id "
                    "WHERE o.workspace_id=:w AND o.run_id=:r"
                ),
                {"w": db.a.w, "r": lease.run_id},
            ).one()
            version = conn.execute(
                text(
                    "SELECT id,object_key,manifest_sha256 FROM source_versions "
                    "WHERE workspace_id=:w AND index_status='ready'"
                ),
                {"w": db.a.w},
            ).one()

        # A billed response must carry real usage; UNKNOWN is not a pass.
        assert usage.cost_status == "REPORTED", usage
        assert usage.reported_input_tokens > 0
        assert usage.reported_output_tokens > 0
        assert attempts == 1, "the live run must send exactly one attempt"

        # Re-read the published manifest with the separate readback client.
        manifest_body = readback.client.get_object(
            Bucket=choice.s3["minio_bucket"], Key=version.object_key
        )["Body"].read()
        assert hashlib.sha256(manifest_body).hexdigest() == version.manifest_sha256

        # Citations must resolve against sealed evidence through the same client.
        report = load_published_report(db.app, db.a.context, lease.run_id)
        assert report["citations"], "a real report must carry citations"
        for citation in report["citations"]:
            locator = citation["locator_json"]
            quote = citation["quote"]
            assert hashlib.sha256(quote.encode()).hexdigest() == locator["chunk_sha256"]
            assert str(citation["source_version_id"]) == str(version.id)
            assert (
                read_evidence(
                    db.app,
                    db.a.context,
                    readback,
                    EvidenceReference(
                        source_id=citation["source_id"],
                        source_version_id=citation["source_version_id"],
                        chunk_id=citation["chunk_id"],
                        text=quote,
                        locator=locator,
                    ),
                )
                == quote
            )
    finally:
        readback.client.close()
