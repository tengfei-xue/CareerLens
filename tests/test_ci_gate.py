"""Verify gate routing and failures without replacing the real acceptance run."""

from __future__ import annotations

import subprocess
import sys
import time

import pytest

from scripts import ci_gate


@pytest.fixture
def commands(monkeypatch):
    calls = []
    monkeypatch.setattr(ci_gate, "executable", lambda name: name)
    monkeypatch.setattr(ci_gate, "validate_execution_plan", lambda: None)

    def record(label, command, cwd=ci_gate.ROOT):
        calls.append((command, cwd))

    monkeypatch.setattr(ci_gate, "run", record)
    return calls


def test_gate_routes_fixed_commands(commands, capsys):
    assert ci_gate.main() == 0
    assert [command for command, _ in commands] == [
        ["uv", "run", "--locked", "python", "scripts/execution_policy.py", "check-commit"],
        ["uv", "run", "--locked", "ruff", "check"],
        ["uv", "run", "--locked", "ruff", "format", "--check"],
        [
            "uv",
            "run",
            "--locked",
            "python",
            "-m",
            "pytest",
            "-m",
            "not integration",
            "-q",
            "--tb=short",
            "-p",
            "no:cacheprovider",
        ],
        ["npm", "ci", "--no-audit", "--no-fund"],
        ["npm", "test"],
        ["npm", "run", "typecheck", "--", "--incremental", "false"],
        ["npm", "run", "build"],
        ["git", "show", "--check", "--format=", "HEAD"],
    ]
    for index, (_, cwd) in enumerate(commands):
        assert cwd == (ci_gate.WEB if 4 <= index <= 7 else ci_gate.ROOT)
    assert "[s4-4a] PASS" in capsys.readouterr().out


@pytest.mark.parametrize("failed_step", range(9))
def test_failure_stops_later_steps_and_never_prints_pass(
    commands, monkeypatch, capsys, failed_step
):
    def fail(label, command, cwd=ci_gate.ROOT):
        commands.append((command, cwd))
        if len(commands) == failed_step + 1:
            raise subprocess.CalledProcessError(23, command)

    monkeypatch.setattr(ci_gate, "run", fail)
    with pytest.raises(subprocess.CalledProcessError) as error:
        ci_gate.main()
    assert error.value.returncode == 23
    assert len(commands) == failed_step + 1
    assert "[s4-4a] PASS" not in capsys.readouterr().out


def test_timeout_stops_gate_without_automatic_retry(commands, monkeypatch, capsys):
    def expire(label, command, cwd=ci_gate.ROOT):
        commands.append((command, cwd))
        raise subprocess.TimeoutExpired(command, ci_gate.STEP_TIMEOUT_SECONDS)

    monkeypatch.setattr(ci_gate, "run", expire)
    with pytest.raises(subprocess.TimeoutExpired):
        ci_gate.main()
    assert len(commands) == 1
    assert "[s4-4a] PASS" not in capsys.readouterr().out


@pytest.mark.parametrize("name", ["uv", "npm", "git"])
def test_missing_tool_is_explicit(monkeypatch, name):
    monkeypatch.setattr(ci_gate.shutil, "which", lambda _: None)
    with pytest.raises(RuntimeError, match=f"Missing executable: {name}"):
        ci_gate.executable(name)


def test_invalid_metadata_prevents_command_execution(commands, monkeypatch, capsys):
    def invalid():
        raise RuntimeError("invalid execution plan metadata")

    monkeypatch.setattr(ci_gate, "validate_execution_plan", invalid)
    with pytest.raises(RuntimeError, match="invalid execution plan metadata"):
        ci_gate.main()
    assert not commands
    assert "[s4-4a] PASS" not in capsys.readouterr().out


def test_real_command_runs_in_requested_directory(tmp_path):
    ci_gate.run(
        "real success",
        [sys.executable, "-c", "from pathlib import Path; Path('result').write_text('ok')"],
        tmp_path,
    )
    assert (tmp_path / "result").read_text() == "ok"


def test_gate_sets_utf8_for_child_processes(monkeypatch):
    env = {"PATH": "controlled"}
    monkeypatch.setattr(ci_gate.os, "environ", env)
    result = ci_gate.process_environment()
    assert result["PYTHONUTF8"] == "1"
    assert result["PYTHONIOENCODING"] == "utf-8"
    assert result["FORCE_COLOR"] == "0"
    assert result["PATH"] == "controlled"


def test_real_nonzero_exit_propagates(tmp_path):
    with pytest.raises(subprocess.CalledProcessError) as error:
        ci_gate.run("real failure", [sys.executable, "-c", "raise SystemExit(23)"], tmp_path)
    assert error.value.returncode == 23


def test_committed_whitespace_is_rejected_in_clean_checkout(tmp_path):
    def git(*args):
        return subprocess.run(
            ["git", *args], cwd=tmp_path, capture_output=True, check=True, text=True
        )

    git("init")
    git("config", "user.name", "CI Test")
    git("config", "user.email", "ci@example.invalid")
    git("config", "commit.gpgsign", "false")
    (tmp_path / "source.txt").write_text("trailing space \n", encoding="utf-8")
    git("add", "source.txt")
    git("commit", "-m", "test: fixture")
    assert git("status", "--porcelain").stdout == ""
    # The old clean-checkout command misses whitespace in the commit.
    git("diff", "--check")
    with pytest.raises(subprocess.CalledProcessError):
        ci_gate.run(
            "committed whitespace check",
            ["git", "show", "--check", "--format=", "HEAD"],
            tmp_path,
        )


def test_real_timeout_kills_descendant_without_killing_unrelated_process(tmp_path, monkeypatch):
    monkeypatch.setattr(ci_gate, "STEP_TIMEOUT_SECONDS", 1)
    child = (
        "import time; from pathlib import Path; "
        "Path('child-started').touch(); time.sleep(3); Path('late-write').touch()"
    )
    parent = (
        "import subprocess, sys, time; "
        f"subprocess.Popen([sys.executable, '-c', {child!r}]); time.sleep(30)"
    )
    unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3)"], cwd=tmp_path)
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            ci_gate.run("real timeout", [sys.executable, "-c", parent], tmp_path)
        assert (tmp_path / "child-started").exists(), "descendant must actually have run"
        assert unrelated.wait(timeout=5) == 0
        time.sleep(0.5)
        assert not (tmp_path / "late-write").exists()
    finally:
        if unrelated.poll() is None:
            unrelated.kill()
        unrelated.wait(timeout=5)
