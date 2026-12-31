"""Explicit Developer boundary checks; not an external agent sandbox or scheduler."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "docs" / "execution_plan.json"
RECEIPT = Path(".local/execution-contract.json")
TASK_KINDS = {"MUTATION", "READ_ONLY", "VALIDATION", "EXTERNAL_WAIT", "FINAL_ACCEPTANCE"}
METADATA_KEYS = {
    "id",
    "kind",
    "dependencies",
    "optional_dependencies",
    "max_duration_seconds",
    "resources",
}
COAUTHOR_TRAILER = "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"


def validate_commit_message(message: str, *, require_coauthor: bool = False) -> None:
    """Check section 8 syntax; authorship necessity remains a session judgment."""
    lines = message.splitlines()
    if not lines or not re.fullmatch(r"[a-z][a-z0-9-]*(?:\([^()\s]+\))?!?: [^\s].*", lines[0]):
        raise ValueError("conventional_commit_required")
    if len(lines) > 1 and lines[1].strip():
        raise ValueError("commit_body_blank_separator_required")
    footer = message.strip().rsplit("\n\n", 1)[-1].splitlines()
    if any(
        line.casefold() == COAUTHOR_TRAILER.casefold() and line != COAUTHOR_TRAILER
        for line in footer
    ):
        raise ValueError("coauthor_trailer_case_mismatch")
    if require_coauthor and COAUTHOR_TRAILER not in footer:
        raise ValueError("declared_coauthor_trailer_required")


def check_commit(root: Path, *, require_coauthor: bool = False) -> dict[str, Any]:
    message = git(root, "log", "-1", "--format=%B", "HEAD")
    validate_commit_message(message, require_coauthor=require_coauthor)
    return {
        "head": git(root, "rev-parse", "HEAD"),
        "conventional_commit": "PASS",
        "coauthor": "DECLARED_REQUIRED_VERIFIED" if require_coauthor else "NOT_ASSESSED",
    }


def check_sensitive_paths(root: Path, *, staged: bool = False) -> dict[str, Any]:
    """Check known sensitive paths, not file contents or semantic private data."""
    paths = (
        git(root, "ls-files", "-z")
        if staged
        else git(root, "ls-tree", "-rz", "--name-only", "HEAD")
    ).split(chr(0))
    blocked = 0
    for value in filter(None, paths):
        path = PurePosixPath(value.casefold())
        name = path.name
        if (
            any(
                part in {".local", "private", "user-data", "secrets", "credentials"}
                for part in path.parts[:-1]
            )
            or "tests/sensitive/" in path.as_posix()
            or (name.startswith(".env") and name != ".env.example")
            or name.endswith((".local", ".pem", ".key"))
            or (
                path.stem in {"secrets", "credentials", "token", "tokens"}
                and path.as_posix() != "apps/web/src/styles/tokens.css"
            )
        ):
            blocked += 1
    if blocked:
        # Neither contents nor potentially sensitive path names are echoed.
        raise ValueError(f"sensitive_paths_present:{blocked}")
    return {
        "target": "index" if staged else "HEAD",
        "known_sensitive_paths": "PASS",
        "contents_and_private_data": "NOT_ASSESSED",
    }


def validate_plan_metadata(document: Any) -> None:
    """Reject policy fields; metadata does not authorize or schedule execution."""
    if not isinstance(document, Mapping) or set(document) != {"version", "slices"}:
        raise ValueError("execution_plan_metadata_keys_invalid")
    if type(document["version"]) is not int or document["version"] != 1:
        raise ValueError("execution_plan_version_invalid")
    slices = document["slices"]
    if not isinstance(slices, list) or not slices:
        raise ValueError("execution_plan_slices_required")
    ids: set[str] = set()
    for item in slices:
        if not isinstance(item, Mapping) or set(item) != METADATA_KEYS:
            raise ValueError("execution_plan_slice_metadata_keys_invalid")
        task_id = item["id"]
        if not isinstance(task_id, str) or not task_id.strip() or task_id in ids:
            raise ValueError("execution_plan_slice_id_invalid_or_duplicate")
        ids.add(task_id)
        if not isinstance(item["kind"], str) or item["kind"] not in TASK_KINDS:
            raise ValueError("execution_plan_kind_invalid")
        duration = item["max_duration_seconds"]
        if type(duration) is not int or duration <= 0:
            raise ValueError("execution_plan_duration_invalid")
        for key in ("dependencies", "optional_dependencies", "resources"):
            values = item[key]
            if not isinstance(values, list) or any(
                not isinstance(value, str) or not value.strip() for value in values
            ):
                raise ValueError(f"execution_plan_{key}_invalid")
            if len(values) != len(set(values)):
                raise ValueError(f"execution_plan_{key}_duplicate")
    for item in slices:
        for dependency in item["dependencies"] + item["optional_dependencies"]:
            if dependency not in ids or dependency == item["id"]:
                raise ValueError("execution_plan_dependency_invalid")


def git(root: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never"},
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"git_timeout:{args[0]}") from exc
    except subprocess.CalledProcessError as exc:
        # Do not expose remote URLs, credentials, or raw command output.
        raise RuntimeError(f"git_failed:{args[0]}") from exc
    return result.stdout.rstrip("\r\n")


def contract_state(root: Path, scopes: list[str]) -> tuple[list[str], dict[str, str]]:
    root = root.resolve()
    normalized: set[str] = set()
    files = {root / "AGENTS.md"}
    for scope in scopes or ["."]:
        target = (root / scope).resolve(strict=True)
        if not target.is_relative_to(root):
            raise ValueError("scope_outside_repository")
        normalized.add(target.relative_to(root).as_posix())
        directory = target if target.is_dir() else target.parent
        while True:
            for name in ("AGENTS.md", "AGENTS.override.md"):
                candidate = directory / name
                if candidate.is_file():
                    if not candidate.resolve().is_relative_to(root):
                        raise ValueError("contract_outside_repository")
                    files.add(candidate)
            if directory == root:
                break
            directory = directory.parent
    texts = {
        path.relative_to(root).as_posix(): path.read_bytes().decode("utf-8")
        for path in sorted(files)
    }
    return sorted(normalized), texts


def contract_hashes(texts: dict[str, str]) -> dict[str, str]:
    return {name: hashlib.sha256(text.encode("utf-8")).hexdigest() for name, text in texts.items()}


def receipt_path(root: Path) -> Path:
    path = root / RECEIPT
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("receipt_outside_repository")
    if git(root, "check-ignore", "--", RECEIPT.as_posix()) != RECEIPT.as_posix():
        raise RuntimeError("receipt_must_be_git_ignored")
    return path


def enter_slice(root: Path, slice_id: str, scopes: list[str]) -> dict[str, Any]:
    normalized, texts = contract_state(root, scopes)
    record = {
        "slice_id": slice_id,
        "scopes": normalized,
        "contracts": contract_hashes(texts),
        "read_at_utc": datetime.now(UTC).isoformat(),
        "head_at_read": git(root, "rev-parse", "HEAD"),
    }
    path = receipt_path(root)
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"receipt": record, "contract_texts": texts}


def require_clean_and_pushed(root: Path) -> dict[str, str]:
    status = git(root, "status", "--porcelain=v1", "--untracked-files=all")
    if status:
        raise RuntimeError("working_tree_not_closed")
    head = git(root, "rev-parse", "HEAD")
    branch = git(root, "symbolic-ref", "--quiet", "HEAD")
    tracking = git(
        root, "for-each-ref", "--format=%(upstream:remotename)%00%(upstream:remoteref)", branch
    )
    remote, separator, ref = tracking.partition("\x00")
    if not separator or not remote or remote == "." or not ref.startswith("refs/heads/"):
        raise RuntimeError("remote_upstream_required")
    actual = git(root, "ls-remote", "--exit-code", remote, ref).split()
    if len(actual) != 2 or actual[1] != ref or actual[0] != head:
        raise RuntimeError("push_required_or_remote_diverged")
    return {
        "head": head,
        "branch": branch,
        "remote": remote,
        "remote_ref": ref,
        "remote_head": actual[0],
    }


def ready_for_followup(root: Path, slice_id: str, scopes: list[str]) -> dict[str, Any]:
    try:
        record = json.loads(receipt_path(root).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError("contract_receipt_missing_or_invalid") from exc
    normalized, texts = contract_state(root, scopes)
    if not isinstance(record, dict) or (
        record.get("slice_id") != slice_id
        or record.get("scopes") != normalized
        or record.get("contracts") != contract_hashes(texts)
        or not record.get("read_at_utc")
        or not record.get("head_at_read")
    ):
        raise RuntimeError("contract_receipt_stale_or_wrong_scope")
    return {
        "receipt": record,
        "git_boundary": require_clean_and_pushed(root),
        "commit_check": check_commit(root),
        "path_check": check_sensitive_paths(root),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("enter-slice", "ready-for-followup"):
        command = commands.add_parser(name)
        command.add_argument("--slice", required=True)
        command.add_argument("--scope", action="append", default=[])
    commands.add_parser("validate-plan")
    commit = commands.add_parser("check-commit", help="check a proposed message file or HEAD")
    commit.add_argument("--message-file", type=Path)
    commit.add_argument("--require-coauthor", action="store_true")
    paths = commands.add_parser("check-paths", help="check known sensitive paths in HEAD or index")
    paths.add_argument("--staged", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "validate-plan":
            validate_plan_metadata(json.loads(PLAN.read_text(encoding="utf-8")))
            print("PASS: execution plan metadata only; no agent enforcement claim")
        elif args.command == "check-paths":
            print(json.dumps(check_sensitive_paths(ROOT, staged=args.staged)))
        elif args.command == "check-commit":
            if args.message_file is not None:
                validate_commit_message(
                    args.message_file.read_text(encoding="utf-8"),
                    require_coauthor=args.require_coauthor,
                )
                print("PASS: proposed commit syntax; test and authorship necessity not assessed")
            else:
                print(json.dumps(check_commit(ROOT, require_coauthor=args.require_coauthor)))
        else:
            handler = enter_slice if args.command == "enter-slice" else ready_for_followup
            result = handler(ROOT, args.slice, args.scope)
            # ASCII JSON survives redirected Windows terminals; consumers decode Unicode.
            print(json.dumps(result, ensure_ascii=True, indent=2))
        return 0
    except (OSError, RuntimeError, ValueError, TypeError) as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
