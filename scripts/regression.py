"""Run preserved S0 recovery probes in a disposable copy and dedicated fresh database."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

ROOT = Path(__file__).resolve().parents[1]


def main():
    # Must be an explicitly selected dedicated test administrator, never automatic S1 credentials.
    dsn = os.environ.get("CR_REGRESSION_ADMIN_URL")
    if not dsn:
        raise RuntimeError("Set CR_REGRESSION_ADMIN_URL to a dedicated PostgreSQL test admin URL")
    target = ROOT / ".local" / "s1" / ("s0-regression-" + uuid4().hex[:12])
    source = ROOT / "spikes/s0"
    target.mkdir(parents=True)
    for name in ("s0_probe", "tests", "migrations", "fixtures"):
        shutil.copytree(
            source / name,
            target / name,
            ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"),
        )
    for name in ("pyproject.toml", "alembic.ini", "probe_migrations.py"):
        shutil.copy2(source / name, target / name)
    (target / "results").mkdir()
    settings = conninfo_to_dict(dsn)
    database = "cr_regression_" + uuid4().hex[:12]
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
    settings["dbname"] = database
    env = os.environ.copy()
    env.update(
        CR_S0_DATABASE_URL=make_conninfo(**settings),
        CR_S0_REQUIRE_DB="1",
        CR_S0_ALLOW_LIVE_LLM="0",
        LANGCHAIN_TRACING_V2="false",
        LANGSMITH_TRACING="false",
    )
    # Framework child processes use the same interpreter and the copied probe working directory.
    commands = [
        [
            sys.executable,
            "-m",
            "pytest",
            "tests/test_graph.py",
            "tests/test_remote.py",
            "-q",
            "--tb=no",
            f"--junitxml={target / 'recovery.xml'}",
        ],
        [sys.executable, "probe_migrations.py"],
    ]
    records = []
    try:
        for command in commands:
            run = subprocess.run(
                command,
                cwd=target,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=600,
            )
            # Preserve no arbitrary traceback/DSN; JUnit has no traceback via --tb=no.
            records.append({"entry": Path(command[1]).name, "exit_code": run.returncode})
            print(f"{records[-1]['entry']}: exit {run.returncode}")
            if run.returncode:
                raise RuntimeError("S0 regression failed; inspect dedicated test service health")
    finally:
        (target / "regression.json").write_text(json.dumps(records, indent=2), encoding="utf-8")
        # Probe_migrations creates another database. Retain both for diagnosis; never auto-drop.
        print("Regression evidence and dedicated test databases retained under ignored .local/s1")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Regression failed: {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(1)
