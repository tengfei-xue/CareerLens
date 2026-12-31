"""Opt-in actual Memory API/PG/queue/object-store acceptance; synthetic data only.

Run inside the dedicated Memory Compose API environment. Never targets cr-s1.
External operator owns restart and temporary Memory schema outage/restoration.
"""

import argparse
import hashlib
import json
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import UUID, uuid4

from cr_core.config import get_settings
from cr_core.database import create_db_engine
from cr_core.sources.publication import SnapshotObjects
from cr_core.sources.retrieval import EvidenceReference, read_evidence
from cr_core.storage import storage_client
from cr_core.tenancy import WorkspaceContext, workspace_session
from sqlalchemy import text

SOURCE = "https://raw.githubusercontent.com/langchain-ai/langgraph/a24fc97778fca67cfac4cd3fc63e508ee1d29f59/README.md"


def api(path, body=None, *, method=None):
    headers = {"Origin": "http://127.0.0.1:3000", "Sec-Fetch-Site": "same-site"}
    data = None if body is None else json.dumps(body).encode()
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = Request("http://127.0.0.1:18480" + path, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=15) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, json.load(error)


def require(path, expected=200, body=None, *, method=None):
    status, value = api(path, body, method=method)
    assert status == expected, (path, status, value)
    return value


def prepare(state):
    reuse = require("/v1/memory/reuse")
    assert require(
        "/v1/memory/reuse",
        body={
            "enabled": True,
            "expected_revision": reuse["revision"],
        },
        method="PUT",
    )["enabled"]
    identifier = str(uuid4())
    statement = "合成跨重启事务练习 " + identifier
    fact = require(
        "/v1/memory/facts",
        201,
        {
            "id": identifier,
            "statement": statement,
            "excerpt": "合成自述：" + statement,
            "evidence_status": "self_reported",
            "confirmed": True,
        },
    )
    state.update(fact=fact, runs=[])


def report_fingerprint(report):
    # Includes full body and citation identities/content, not merely their count.
    canonical = json.dumps(report, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def report_proof(task, handle, expected_profile):
    end = time.monotonic() + 240
    while time.monotonic() < end:
        status = require("/v1/research-tasks/" + task)
        if status["status"] in {"succeeded", "failed", "cancelled", "paused"}:
            break
        time.sleep(2)
    assert status["status"] == "succeeded", status
    report = require("/v1/research-tasks/" + task + "/report")
    assert report["run_id"] == handle["run_id"] == status["current_run_id"]
    assert report["body_json"]["adapter"] == "deterministic-copy-v1"
    assert report["citations"] and report["body_json"]["claims"]
    settings = get_settings()
    identity = WorkspaceContext(
        UUID(settings.research_workspace_id), UUID(settings.research_actor_id)
    )
    engine = create_db_engine(settings)
    objects = SnapshotObjects(storage_client(settings), settings.minio_bucket)
    try:
        with workspace_session(engine, identity, read_only=True) as session:
            snapshot = session.scalar(
                text("SELECT input_snapshot FROM research_runs WHERE id=CAST(:id AS uuid)"),
                {"id": handle["run_id"]},
            )
            assert snapshot["request"]["profile"] == expected_profile
            assert (
                session.scalar(
                    text("SELECT count(*) FROM research_reports WHERE run_id=CAST(:id AS uuid)"),
                    {"id": handle["run_id"]},
                )
                == 1
            )
        for citation in report["citations"]:
            reference = EvidenceReference.model_validate_json(
                json.dumps(
                    {
                        "source_id": citation["source_id"],
                        "source_version_id": citation["source_version_id"],
                        "chunk_id": citation["chunk_id"],
                        "text": citation["quote"],
                        "locator": citation["locator_json"],
                    }
                )
            )
            assert read_evidence(engine, identity, objects, reference) == citation["quote"]
        return {
            "task": task,
            "run": handle["run_id"],
            "report": report["id"] if "id" in report else report.get("report_id"),
            "citations": len(report["citations"]),
            "snapshot": snapshot,
            "report_sha256": report_fingerprint(report),
        }
    finally:
        engine.dispose()


def research(state, *, memory):
    manual = {
        "statement": "合成手工经历：学习 LangGraph",
        "excerpt": None,
        "evidence_status": "self_reported",
    }
    profile = [manual]
    if memory:
        fact = state["fact"]
        listed = require("/v1/memory/facts")["facts"]
        assert any(item == fact for item in listed), "restart changed saved fact"
        reference = {"facts": [{"id": fact["id"], "revision": fact["revision"]}]}
        profile += require("/v1/memory/facts/selection", body=reference)["profile"]
    else:
        assert require("/v1/memory/facts", 503)["error"]["code"] == "MEMORY_UNAVAILABLE"
    require("/health/ready")
    task = str(uuid4())
    plan = require(
        "/v1/research-plans",
        201,
        {
            "task_id": task,
            "input": {
                "goal": "LangGraph durable execution",
                "profile": profile,
                "job": {
                    "title": "合成研究岗位",
                    "text": "研究 LangGraph 持久执行",
                    "origin": "user_pasted_text",
                },
                "source_urls": [SOURCE],
            },
        },
    )
    handle = require(
        "/v1/research-tasks/" + task + "/plan/decision",
        body={
            "revision": 1,
            "digest": plan["digest"],
            "decision": "confirmed",
        },
    )
    # Persist these handles even when a later assertion fails. They identify the
    # actual failed task; a retry must use a fresh acceptance state.
    state.setdefault("attempts", []).append(
        {"task": task, "run": handle["run_id"], "memory": memory}
    )
    if memory:
        # Post-confirm changes must not affect the run's ordinary snapshot.
        fact = state["fact"]
        path = "/v1/memory/facts/" + fact["id"]
        require(path + "/invalidation", body={"expected_revision": 1})
        require("/v1/memory/facts/selection", 409, reference)
        require(path + "/deletion", body={"expected_revision": 2})
        assert not any(item["id"] == fact["id"] for item in require("/v1/memory/facts")["facts"])
    proof = report_proof(task, handle, profile)
    assert require("/v1/research-tasks/" + task + "/plan")["snapshot"] == proof["snapshot"]
    proof["mode"] = "selected_memory" if memory else "memory_schema_unavailable_manual"
    state["runs"].append(proof)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["prepare", "selected", "fault", "readback"])
    parser.add_argument("state", type=Path)
    args = parser.parse_args()
    state = json.loads(args.state.read_text()) if args.state.exists() else {}
    try:
        if args.phase == "prepare":
            assert not state, "state must be new"
            prepare(state)
        elif args.phase in {"selected", "fault"}:
            research(state, memory=args.phase == "selected")
        else:
            assert len(state["runs"]) == 2
            for proof in state["runs"]:
                assert report_proof(
                    proof["task"],
                    {"run_id": proof["run"]},
                    proof["snapshot"]["request"]["profile"],
                ) == {key: value for key, value in proof.items() if key != "mode"}
                assert (
                    require("/v1/research-tasks/" + proof["task"] + "/plan")["snapshot"]
                    == proof["snapshot"]
                )
                assert (
                    require("/v1/research-tasks/" + proof["task"] + "/report")["run_id"]
                    == proof["run"]
                )
            require("/health/ready")
    except Exception as error:
        state.setdefault("failures", []).append(
            {"phase": args.phase, "error_type": type(error).__name__, "message": str(error)}
        )
        raise
    finally:
        args.state.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "phase": args.phase,
                "status": "PASS",
                "runs": [
                    {k: v for k, v in p.items() if k != "snapshot"} for p in state.get("runs", [])
                ],
            },
            ensure_ascii=False,
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
