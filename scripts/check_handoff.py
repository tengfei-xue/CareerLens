"""Verify the small, machine-readable handoff state before a new session starts."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[1]
HANDOFF = ROOT / "docs" / "DEVELOPMENT_HANDOFF.md"
BEGIN = "<!-- CR_HANDOFF_STATE"
END = "-->"


def run_git(*args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return result.stdout.rstrip("\r\n")


def read_state() -> dict[str, str]:
    text = HANDOFF.read_text(encoding="utf-8")
    start = text.find(BEGIN)
    if start < 0:
        raise RuntimeError("handoff state block is missing")
    start += len(BEGIN)
    end = text.find(END, start)
    if end < 0:
        raise RuntimeError("handoff state block is not closed")
    state: dict[str, str] = {}
    for line in text[start:end].splitlines():
        if not line.strip() or ":" not in line:
            continue
        key, value = line.split(":", 1)
        state[key.strip()] = value.strip()
    required = {
        "task_id",
        "task_title",
        "phase",
        "task_owner",
        "task_status",
        "recorded_head",
        "recorded_remote_head",
        "expected_dirty_files",
        "next_task",
    }
    missing = sorted(required - state.keys())
    if missing:
        raise RuntimeError(f"handoff state missing fields: {', '.join(missing)}")
    return state


def dirty_files() -> list[str]:
    paths: list[str] = []
    for line in run_git("status", "--porcelain=v1").splitlines():
        if len(line) < 4:
            raise RuntimeError(f"unparseable git status line: {line!r}")
        path = line[3:]
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        paths.append(path)
    return sorted(paths)


def status_buckets(lines: Iterable[str]) -> dict[str, list[str]]:
    """Classify porcelain paths so handoff evidence preserves index/worktree state."""
    buckets = {"staged": [], "unstaged": [], "untracked": []}
    for line in lines:
        if len(line) < 3:
            raise RuntimeError(f"unparseable git status line: {line!r}")
        index_status, worktree_status = line[0], line[1]
        path = line[3:]
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        if index_status == "?" and worktree_status == "?":
            buckets["untracked"].append(path)
            continue
        if index_status not in {" ", "?"}:
            buckets["staged"].append(path)
        if worktree_status not in {" ", "?"}:
            buckets["unstaged"].append(path)
    return {key: sorted(value) for key, value in buckets.items()}


def evidence_conflicts(state: dict[str, str], actual_head: str) -> list[str]:
    """Validate the optional closeout evidence fields without changing legacy mode."""
    if state.get("task_status", "").lower() not in {
        "completed",
        "completed_with_follow_up",
        "done",
        "verifying",
    }:
        return []
    required = {"qa_status", "evidence_commit", "evidence_command", "evidence_exit_code"}
    missing = sorted(field for field in required if not state.get(field))
    if missing:
        return [f"closeout evidence missing: {', '.join(missing)}"]
    conflicts: list[str] = []
    evidence_commit = state["evidence_commit"]
    try:
        resolved = run_git("rev-parse", evidence_commit)
    except subprocess.CalledProcessError:
        resolved = ""
    if not resolved:
        conflicts.append(f"evidence commit does not resolve: {evidence_commit}")
    elif resolved != actual_head:
        conflicts.append(
            f"evidence commit differs: recorded={evidence_commit} actual={actual_head}"
        )
    if state["qa_status"] not in {"PASS", "PASS_WITH_FOLLOW_UP", "FAIL", "NOT_RUN"}:
        conflicts.append(f"invalid qa_status: {state['qa_status']}")
    if state["evidence_exit_code"] != "0":
        conflicts.append(f"evidence exit code is not zero: {state['evidence_exit_code']}")
    return conflicts


def metadata_only_since(recorded_head: str, actual_head: str) -> bool:
    """Allow the handoff file to record the code baseline before its own commit."""
    try:
        changed = run_git("diff", "--name-only", f"{recorded_head}..{actual_head}").splitlines()
    except subprocess.CalledProcessError:
        return False
    return bool(changed) and set(changed) <= {
        "docs/DEVELOPMENT_HANDOFF.md",
        "scripts/check_handoff.py",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--skip-remote",
        action="store_true",
        help="skip origin/master verification when the remote is unavailable",
    )
    parser.add_argument(
        "--strict-evidence",
        action="store_true",
        help="require closeout QA/evidence fields for completed or verifying tasks",
    )
    args = parser.parse_args()

    try:
        state = read_state()
        actual_head = run_git("rev-parse", "HEAD")
        actual_dirty = dirty_files()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"HANDOFF CHECK ERROR: {exc}", file=sys.stderr)
        return 2

    conflicts: list[str] = []
    if actual_head != state["recorded_head"] and not metadata_only_since(
        state["recorded_head"], actual_head
    ):
        conflicts.append(f"HEAD differs: recorded={state['recorded_head']} actual={actual_head}")

    expected_dirty = sorted(
        item for item in re.split(r"[,;]", state["expected_dirty_files"]) if item
    )
    if actual_dirty != expected_dirty:
        conflicts.append(f"dirty files differ: recorded={expected_dirty} actual={actual_dirty}")

    buckets = status_buckets(run_git("status", "--porcelain=v1").splitlines())
    if args.strict_evidence:
        conflicts.extend(evidence_conflicts(state, actual_head))

    remote_head = None
    if not args.skip_remote:
        try:
            remote_line = run_git("ls-remote", "origin", "refs/heads/master")
            remote_head = remote_line.split()[0] if remote_line else ""
            if remote_head != state["recorded_remote_head"] and not metadata_only_since(
                state["recorded_remote_head"], remote_head
            ):
                conflicts.append(
                    "origin/master differs: "
                    f"recorded={state['recorded_remote_head']} actual={remote_head}"
                )
        except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
            conflicts.append(f"origin/master could not be verified: {exc}")

    print(f"task_id: {state['task_id']}")
    print(f"task_title: {state['task_title']}")
    print(f"phase: {state['phase']}")
    print(f"task_owner: {state['task_owner']}")
    print(f"task_status: {state['task_status']}")
    print(f"next_task: {state['next_task']}")
    print(f"head: {actual_head}")
    print(f"dirty_files: {', '.join(actual_dirty) if actual_dirty else '(clean)'}")
    print(f"staged_files: {', '.join(buckets['staged']) if buckets['staged'] else '(none)'}")
    print(f"unstaged_files: {', '.join(buckets['unstaged']) if buckets['unstaged'] else '(none)'}")
    print(
        f"untracked_files: {', '.join(buckets['untracked']) if buckets['untracked'] else '(none)'}"
    )
    if remote_head is not None:
        print(f"origin/master: {remote_head}")

    if conflicts:
        print("CONFLICT:")
        for conflict in conflicts:
            print(f"- {conflict}")
        return 1

    print("HANDOFF_OK: recorded state matches the current Git checkout")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
