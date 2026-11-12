"""Controlled local entry point for the single-job diagnostic vertical slice."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError

from cr_core.config import get_settings
from cr_core.database import create_db_engine
from cr_core.diagnostic import DiagnosticInput, DiagnosticJob, PersonalFact
from cr_core.diagnostic_persistence import (
    DiagnosticPersistenceError,
    confirm_persisted_review,
    execute_persisted_diagnostic,
    inspect_review,
    mark_reviewed,
    read_result,
    revise_review,
    submit_input,
)
from cr_core.tenancy import WorkspaceContext


def _identity() -> WorkspaceContext:
    try:
        return WorkspaceContext(
            UUID(os.environ["CR_RESEARCH_WORKSPACE_ID"]),
            UUID(os.environ["CR_RESEARCH_ACTOR_ID"]),
        )
    except (KeyError, ValueError):
        raise DiagnosticPersistenceError("controlled_identity_required") from None


def _request(path: Path) -> DiagnosticInput:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict) or set(value) != {"job", "facts"}:
            raise ValueError("raw_input_fields_only")
        job_value = value["job"]
        facts = tuple(PersonalFact.model_validate(item) for item in value["facts"])
        return DiagnosticInput(
            job=DiagnosticJob.model_validate(job_value),
            facts=facts,
        )
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise DiagnosticPersistenceError("invalid_raw_diagnostic_input") from exc


def _json_output(value) -> None:
    print(json.dumps(value, ensure_ascii=True, default=str, separators=(",", ":")))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="受控本地单岗位诊断入口")
    commands = parser.add_subparsers(dest="command", required=True)
    submit = commands.add_parser("submit", help="从原始 JD/facts 创建冻结输入和 draft review")
    submit.add_argument("input", type=Path)
    review = commands.add_parser("review", help="记录 Requirement Review 的 reviewed 状态")
    review.add_argument("session_id", type=UUID)
    review.add_argument("--digest", required=True)
    confirm = commands.add_parser("confirm", help="确认当前 reviewed revision")
    confirm.add_argument("session_id", type=UUID)
    confirm.add_argument("--digest", required=True)
    execute = commands.add_parser("execute", help="执行已确认的诊断并持久化结果")
    execute.add_argument("session_id", type=UUID)
    execute.add_argument("--digest", required=True)
    read = commands.add_parser("read", help="只读回读不可变诊断结果")
    read.add_argument("session_id", type=UUID)
    show = commands.add_parser("show", help="展示冻结输入和待审查要求，包括 digest")
    show.add_argument("session_id", type=UUID)
    revise = commands.add_parser("revise", help="提交用户修改并使旧确认失效")
    revise.add_argument("session_id", type=UUID)
    revise.add_argument("changes", type=Path)
    revise.add_argument("--digest", required=True)
    args = parser.parse_args(argv)
    engine = None
    try:
        identity = _identity()
        engine = create_db_engine(get_settings())
        if args.command == "submit":
            result = submit_input(engine, identity, _request(args.input))
        elif args.command == "review":
            result = mark_reviewed(engine, identity, args.session_id, expected_digest=args.digest)
        elif args.command == "confirm":
            result = confirm_persisted_review(
                engine, identity, args.session_id, expected_digest=args.digest
            )
        elif args.command == "execute":
            result = execute_persisted_diagnostic(
                engine, identity, args.session_id, expected_digest=args.digest
            ).model_dump(mode="json")
        elif args.command == "read":
            result = read_result(engine, identity, args.session_id).model_dump(mode="json")
        elif args.command == "show":
            result = inspect_review(engine, identity, args.session_id)
        else:
            changes = json.loads(args.changes.read_text(encoding="utf-8"))
            result = revise_review(
                engine, identity, args.session_id, expected_digest=args.digest, changes=changes
            )
        _json_output({"success": True, "result": result})
        return 0
    except (DiagnosticPersistenceError, RuntimeError, ValueError, OSError, SQLAlchemyError) as exc:
        _json_output({"success": False, "error": getattr(exc, "code", "diagnostic_cli_failed")})
        return 1
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
