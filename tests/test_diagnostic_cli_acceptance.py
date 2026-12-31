"""V4: separate real CLI processes, raw input only, and real PostgreSQL readback."""

import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from test_database import db as db

pytestmark = pytest.mark.integration


def test_controlled_cli_vertical_acceptance_a_to_f(db, tmp_path):
    env = {
        **os.environ,
        "database_url": db.app.url.render_as_string(hide_password=False),
        "research_workspace_id": str(db.a.w),
        "research_actor_id": str(db.a.u),
        "redis_url": "redis://127.0.0.1:1",
        "minio_endpoint": "http://127.0.0.1:1",
        "minio_access_key": "synthetic",
        "minio_secret_key": "synthetic",
        "PYTHONIOENCODING": "utf-8",
    }
    transcript = []

    def cli(*args, expected_error=None):
        # Bounded local DB dependency; no queue, network model or intermediate JSON.
        result = subprocess.run(
            [sys.executable, "-m", "cr_core.diagnostic_cli", *map(str, args)],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        body = json.loads(result.stdout)
        transcript.append({"command": list(map(str, args)), "response": body})
        if expected_error:
            assert result.returncode == 1 and body["error"] == expected_error
            return body
        assert result.returncode == 0 and body["success"], body
        return body["result"]

    cases = [
        (
            "A",
            "Python experience required",
            "I built Python services in production",
            "direct_practice_claim",
            "relevant_practice_claim",
        ),
        (
            "B",
            "Python experience required",
            "I read Python tutorials",
            "learning_or_exposure_only",
            "learning_only",
        ),
        (
            "C",
            "Python experience required",
            "I built web pages",
            "no_relevant_fact",
            "evidence_gap",
        ),
        (
            "D",
            "Work with stakeholders",
            "I built Python services",
            "no_relevant_fact",
            "requirement_ambiguous",
        ),
        (
            "F",
            "Python required\nPostgreSQL required",
            None,
            "direct_practice_claim",
            "relevant_practice_claim",
        ),
    ]
    summary = []
    for case, jd, fact, relation, position in cases:
        facts = [fact] if fact else ["I built Python services", "I used PostgreSQL databases"]
        raw = {
            "job": {
                "job_id": f"cli-{case}-{uuid4().hex[:8]}",
                "title": "Synthetic backend role",
                "text": jd,
            },
            "facts": [
                {"fact_id": f"f-{i}", "statement": statement, "evidence_status": "self_reported"}
                for i, statement in enumerate(facts)
            ],
        }
        path = tmp_path / f"input-{case}.json"
        path.write_text(json.dumps(raw), encoding="utf-8")
        sid = cli("submit", path)["session_id"]
        shown = cli("show", sid)
        assert shown["state"] == "draft"
        assert shown["snapshot"]["request"]["job"]["text"] == jd
        assert shown["review"]["requirements"]
        digest = shown["review_digest"]
        cli("execute", sid, "--digest", digest, expected_error="confirmed_state_required")
        cli("confirm", sid, "--digest", digest, expected_error="reviewed_state_required")
        assert cli("review", sid, "--digest", digest)["state"] == "reviewed"
        assert cli("confirm", sid, "--digest", digest)["state"] == "confirmed"
        generated = cli("execute", sid, "--digest", digest)
        assert generated == cli("read", sid)
        assert generated == cli("execute", sid, "--digest", digest)
        assert generated["outcome"] == "complete"
        assert all(a["relation"] == relation for a in generated["assessments"])
        assert all(f["position"] == position for f in generated["findings"])
        if case in {"A", "F"}:
            assert generated["actions"] == []
        else:
            assert generated["actions"][0]["basis_evidence_ids"]
        summary.append(
            {
                "case": case,
                "session_id": sid,
                "outcome": generated["outcome"],
                "actions": len(generated["actions"]),
                "relation": relation,
                "position": position,
            }
        )
        if case == "A":
            changes = tmp_path / "changes.json"
            changes.write_text(json.dumps({"req-1": {"priority": "preferred"}}), encoding="utf-8")
            revised = cli("revise", sid, changes, "--digest", digest)
            cli("execute", sid, "--digest", digest, expected_error="stale_or_invalid_confirmation")
            cli("confirm", sid, "--digest", digest, expected_error="stale_or_invalid_confirmation")
            cli("read", sid, expected_error="diagnostic_result_not_found")
            digest2 = revised["review_digest"]
            cli("review", sid, "--digest", digest2)
            cli("confirm", sid, "--digest", digest2)
            cli("execute", sid, "--digest", digest2)
            raw["facts"][0]["statement"] = "I only read Python books"
            path.write_text(json.dumps(raw), encoding="utf-8")
            replacement = cli("submit", path)
            assert replacement["revision"] == 3
            cli("execute", sid, "--digest", digest2, expected_error="stale_or_invalid_confirmation")
            cli("read", sid, expected_error="diagnostic_result_not_found")
            shown = cli("show", sid)
            digest3 = shown["review_digest"]
            cli("review", sid, "--digest", digest3)
            cli("confirm", sid, "--digest", digest3)
            assert (
                cli("execute", sid, "--digest", digest3)["assessments"][0]["relation"]
                == "learning_or_exposure_only"
            )
            assert cli("read", sid)["review"]["revision"] == 3
            summary.append(
                {
                    "case": "E",
                    "input_invalidation": "PASS",
                    "review_invalidation": "PASS",
                    "reconfirmed_readback": "PASS",
                }
            )
    with db.owner.connect() as conn:
        counts = {
            name: conn.execute(text(f"SELECT count(*) FROM cr_diagnostic.{name}")).scalar_one()
            for name in ["input_snapshots", "sessions", "reviews", "results", "events"]
        }
        assert (
            conn.execute(
                text("SELECT count(*) FROM cr_diagnostic.events WHERE event_type='confirmed'")
            ).scalar_one()
            == 7
        )
    evidence = {
        "acceptance": "A real Single Job Diagnostic Vertical Slice exists.",
        "database": db.database,
        "cases": summary,
        "counts": counts,
        "transcript": transcript,
    }
    output = os.getenv("DIAGNOSTIC_ACCEPTANCE_EVIDENCE")
    if output:
        target = Path(output).resolve()
        root = Path(__file__).resolve().parents[1] / ".local"
        assert target.is_relative_to(root.resolve()), (
            "evidence contains synthetic input; keep ignored"
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"cases": summary, "counts": counts}))
