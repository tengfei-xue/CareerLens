"""Local fetch/verify command. JSON output is data; no upstream text is executed."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from cr_core.sources.acquire import acquire_markdown
from cr_core.sources.markdown import ChunkBundle, MarkdownConfig, chunk_markdown, verify_bundle
from cr_core.sources.snapshot import SourceError, load_snapshot, save_snapshot


def _write_new(path: Path, value: dict) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)


def verify_run(run: Path) -> dict:
    snapshot = load_snapshot(run)
    # Chunk JSON repeats text and metadata; bound its size before allocating/parsing.
    with (run / "chunks.json").open("rb") as stream:
        document = stream.read(67_108_865)
    if len(document) > 67_108_864:
        raise SourceError("chunk_artifact_too_large")
    bundle = ChunkBundle.model_validate_json(document)
    count = verify_bundle(snapshot, bundle)
    return {
        "success": True,
        "verified_chunks": count,
        "snapshot_sha256": bundle.snapshot_sha256,
        "source": bundle.source.model_dump(),
        "run_dir": str(run.resolve()),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="公开固定 commit Markdown 的本地快照与定位验证")
    commands = parser.add_subparsers(dest="command", required=True)
    fetch = commands.add_parser("fetch", help="获取并保存；产物不代表正式入库")
    fetch.add_argument("url")
    fetch.add_argument("--output-root", type=Path, default=Path(".local/markdown"))
    fetch.add_argument("--max-chars", type=int, default=1600)
    verify = commands.add_parser("verify", help="离线重新校验已保存快照与全部 chunks")
    verify.add_argument("run_dir", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "fetch":
            config = MarkdownConfig(max_chars=args.max_chars)
            snapshot = acquire_markdown(args.url)
            run = save_snapshot(snapshot, args.output_root)
            bundle = chunk_markdown(snapshot, config)
            _write_new(run / "chunks.json", bundle.model_dump(mode="json"))
            result = verify_run(run)
            _write_new(run / "verification.json", result)
        else:
            result = verify_run(args.run_dir)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (SourceError, OSError, ValueError) as exc:
        code = (
            exc.code
            if isinstance(exc, SourceError)
            else ("local_io_failure" if isinstance(exc, OSError) else "invalid_artifact_or_config")
        )
        result = {"success": False, "error": code, "at": datetime.now(UTC).isoformat()}
        if args.command == "fetch":
            # Preserve a real network/policy failure without echoing untrusted URLs.
            try:
                args.output_root.mkdir(parents=True, exist_ok=True)
                path = args.output_root / f"failure-{uuid4().hex}.json"
                _write_new(path, result)
                result["failure_record"] = str(path.resolve())
            except OSError:
                pass  # Original failure is still returned on stderr with a nonzero exit.
        print(json.dumps(result, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
