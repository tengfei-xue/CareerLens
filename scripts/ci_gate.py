"""Run the fixed S4-4A local and CI quality gate."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

try:
    from scripts.execution_policy import validate_plan_metadata
except ModuleNotFoundError:  # Running this file directly from the scripts directory.
    from execution_policy import validate_plan_metadata

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "apps" / "web"
EXECUTION_PLAN = ROOT / "docs" / "execution_plan.json"
STEP_TIMEOUT_SECONDS = 15 * 60


def process_environment() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["FORCE_COLOR"] = "0"
    return env


def executable(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise RuntimeError(f"Missing executable: {name}")
    return path


def run(label: str, command: list[str], cwd: Path = ROOT) -> None:
    print(f"[s4-4a] {label}: {' '.join(command)}", flush=True)
    process = subprocess.Popen(
        command, cwd=cwd, env=process_environment(), start_new_session=os.name != "nt"
    )
    try:
        returncode = process.wait(timeout=STEP_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        # Keep the wrapper alive until its descendants have been terminated.
        if os.name == "nt":
            cleanup = subprocess.run(
                ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                capture_output=True,
                timeout=15,
                check=False,
            )
            if cleanup.returncode != 0:
                raise RuntimeError(f"{label}: process-tree cleanup failed") from None
        else:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        process.wait(timeout=15)
        raise
    if returncode:
        raise subprocess.CalledProcessError(returncode, command)


def validate_execution_plan() -> None:
    try:
        document = json.loads(EXECUTION_PLAN.read_text(encoding="utf-8"))
        validate_plan_metadata(document)
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        raise RuntimeError(f"invalid execution plan metadata: {exc}") from exc
    print(f"[s4-4a] execution plan metadata: PASS ({EXECUTION_PLAN})", flush=True)


def main() -> int:
    uv = executable("uv")
    npm = executable("npm")
    git = executable("git")

    validate_execution_plan()
    run(
        "commit format",
        [uv, "run", "--locked", "python", "scripts/execution_policy.py", "check-commit"],
    )
    run("ruff check", [uv, "run", "--locked", "ruff", "check"])
    run("ruff format", [uv, "run", "--locked", "ruff", "format", "--check"])
    run(
        "python offline tests",
        [
            uv,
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
    )
    run("web install", [npm, "ci", "--no-audit", "--no-fund"], WEB)
    run("web full test", [npm, "test"], WEB)
    run("web typecheck", [npm, "run", "typecheck", "--", "--incremental", "false"], WEB)
    run("web production build", [npm, "run", "build"], WEB)
    run("committed whitespace check", [git, "show", "--check", "--format=", "HEAD"])
    print("[s4-4a] PASS", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"[s4-4a] BLOCKED/FAIL: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
