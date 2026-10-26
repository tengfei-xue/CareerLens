"""Controlled local research task interface; no user identity is accepted as an argument."""

from __future__ import annotations

import argparse
import json
import os
import sys
from uuid import UUID, uuid4

from sqlalchemy.exc import SQLAlchemyError

from cr_core.config import get_settings
from cr_core.database import create_db_engine
from cr_core.research.model_inspection import inspect_model_run
from cr_core.research.report import ReportError, load_report
from cr_core.research.tasks import (
    ResearchTaskError,
    create_task,
    dispatch_one,
    get_task,
    request_cancel,
    request_pause,
    resume_task,
)
from cr_core.tenancy import WorkspaceContext


def _identity() -> WorkspaceContext:
    try:
        return WorkspaceContext(
            UUID(os.environ["CR_RESEARCH_WORKSPACE_ID"]),
            UUID(os.environ["CR_RESEARCH_ACTOR_ID"]),
        )
    except (KeyError, ValueError):
        raise ResearchTaskError("controlled_identity_required") from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="受控本地研究任务入口")
    commands = parser.add_subparsers(dest="command", required=True)
    submit = commands.add_parser("submit")
    submit.add_argument("goal")
    submit.add_argument("--task-id", type=UUID, help="请求重试时复用同一 UUID")
    submit.add_argument(
        "--source-url",
        action="append",
        required=True,
        help="固定 commit 的白名单 Markdown URL；可重复 1–3 次",
    )
    status = commands.add_parser("status")
    status.add_argument("task_id", type=UUID)
    inspect_model = commands.add_parser(
        "inspect-model", help="只读查看模型结果和费用状态，不结算或恢复"
    )
    inspect_model.add_argument("task_id", type=UUID)
    report = commands.add_parser("report")
    report.add_argument("task_id", type=UUID)
    cancel = commands.add_parser("cancel")
    cancel.add_argument("task_id", type=UUID)
    pause = commands.add_parser("pause")
    pause.add_argument("task_id", type=UUID)
    resume = commands.add_parser("resume")
    resume.add_argument("task_id", type=UUID)
    resume.add_argument("--resume-key", help="重试同一次恢复时必须复用的稳定 key")
    dispatch = commands.add_parser("dispatch")
    dispatch.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)
    engine = None
    try:
        identity = _identity()
        settings = get_settings()
        engine = create_db_engine(settings)
        if args.command == "submit":
            task_id = args.task_id or uuid4()
            handle = create_task(
                engine,
                identity,
                args.goal,
                task_id=task_id,
                input_snapshot={"goal": args.goal, "source_urls": args.source_url},
            )
            result = {"success": True, "task_id": str(handle.task_id), "run_id": str(handle.run_id)}
        elif args.command == "status":
            result = {"success": True, "task": get_task(engine, identity, args.task_id)}
        elif args.command == "inspect-model":
            result = {
                "success": True,
                "inspection": inspect_model_run(engine, identity, args.task_id),
            }
        elif args.command == "report":
            result = {"success": True, "report": load_report(engine, identity, args.task_id)}
        elif args.command == "cancel":
            request_cancel(engine, identity, args.task_id)
            result = {"success": True, "cancel_requested": True}
        elif args.command == "pause":
            request_pause(engine, identity, args.task_id)
            result = {"success": True, "pause_requested": True}
        elif args.command == "resume":
            resume_task(engine, identity, args.task_id, resume_key=args.resume_key)
            result = {"success": True, "resumed": True}
        else:
            from cr_worker.app import app

            def send(payload):
                app.send_task("cr.research.run", args=[payload])

            sent = dispatch_one(engine, identity, send, owner=f"local-dispatcher:{uuid4()}")
            result = {"success": True, "dispatched": sent}
        print(json.dumps(result, ensure_ascii=True, default=str, separators=(",", ":")))
        return 0
    except (
        ResearchTaskError,
        ReportError,
        SQLAlchemyError,
        RuntimeError,
        ValueError,
        OSError,
    ) as exc:
        code = (
            exc.code if isinstance(exc, (ResearchTaskError, ReportError)) else "research_cli_failed"
        )
        print(json.dumps({"success": False, "error": code}), file=sys.stderr)
        return 1
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
