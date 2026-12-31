"""Runner bookkeeping tests; these are not Runtime acceptance evidence."""

import copy
import importlib.util
import json
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("failed", [False, True])
def test_phase_retains_progress_and_failure(tmp_path, monkeypatch, capsys, failed):
    spec = importlib.util.spec_from_file_location(
        "memory_acceptance", Path(__file__).with_name("memory_runtime_acceptance.py")
    )
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"runs": []}), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["acceptance", "selected", str(path)])

    def research(state, *, memory):
        assert memory
        state["attempts"] = [{"task": "synthetic-task", "run": "synthetic-run"}]
        if failed:
            raise AssertionError("synthetic product failure")

    monkeypatch.setattr(runner, "research", research)
    if failed:
        with pytest.raises(AssertionError, match="synthetic product failure"):
            runner.main()
        assert not capsys.readouterr().out
    else:
        runner.main()
        assert json.loads(capsys.readouterr().out)["status"] == "PASS"
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["attempts"][0]["task"] == "synthetic-task"
    assert bool(saved.get("failures")) == failed
    if failed:
        assert saved["failures"] == [
            {
                "phase": "selected",
                "error_type": "AssertionError",
                "message": "synthetic product failure",
            }
        ]


def test_report_fingerprint_covers_body_and_citation_content():
    spec = importlib.util.spec_from_file_location(
        "memory_acceptance", Path(__file__).with_name("memory_runtime_acceptance.py")
    )
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    report = {
        "run_id": "synthetic-run",
        "body_json": {"claims": ["original"]},
        "citations": [{"quote": "original", "chunk_id": "chunk-a"}],
    }
    baseline = runner.report_fingerprint(report)
    assert runner.report_fingerprint(dict(reversed(list(report.items())))) == baseline
    for field in ("body_json", "citations"):
        changed = copy.deepcopy(report)
        changed[field] = {"replacement": True}
        assert runner.report_fingerprint(changed) != baseline


@pytest.mark.parametrize("changed", [False, True])
def test_readback_requires_full_proof_for_each_run(tmp_path, monkeypatch, capsys, changed):
    spec = importlib.util.spec_from_file_location(
        "memory_acceptance", Path(__file__).with_name("memory_runtime_acceptance.py")
    )
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    proofs = [
        {
            "task": str(i),
            "run": str(i),
            "report_sha256": "original",
            "snapshot": {"request": {"profile": []}},
            "mode": "synthetic",
        }
        for i in range(2)
    ]
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"runs": proofs}), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["acceptance", "readback", str(path)])
    verified = []

    def report_proof(task, handle, profile):
        assert handle == {"run_id": task}
        assert profile == []
        verified.append(task)
        result = {k: v for k, v in proofs[int(task)].items() if k != "mode"}
        if changed and task == "1":
            result["report_sha256"] = "different"
        return result

    def require(endpoint, *args):
        if endpoint.endswith("/plan"):
            return {"snapshot": proofs[int(endpoint.split("/")[-2])]["snapshot"]}
        if endpoint.endswith("/report"):
            return {"run_id": endpoint.split("/")[-2]}
        assert endpoint == "/health/ready"

    monkeypatch.setattr(runner, "report_proof", report_proof)
    monkeypatch.setattr(runner, "require", require)
    if changed:
        with pytest.raises(AssertionError):
            runner.main()
        assert not capsys.readouterr().out
    else:
        runner.main()
        assert json.loads(capsys.readouterr().out)["status"] == "PASS"
    assert verified == ["0", "1"]
