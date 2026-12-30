"""Cross-platform local entry point. Requires Python 3.13, uv, Node/npm and Docker."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# 本地 Compose 命令前缀
COMPOSE = [
    "docker",
    "compose",
    "--project-name",
    "cr-s1",
    "--env-file",
    str(ROOT / ".env"),
    "-f",
    str(ROOT / "infra/compose.yaml"),
]


def run(args, cwd=ROOT):
    executable = shutil.which(args[0])
    if executable is None:
        raise RuntimeError(f"Missing executable: {args[0]}")
    subprocess.run([executable, *args[1:]], cwd=cwd, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=[
            "install",
            "up",
            "down",
            "status",
            "health",
            "migrate",
            "verify",
            "api",
            "web",
            "build",
        ],
    )
    args = parser.parse_args()
    compose = list(COMPOSE)
    os.chdir(ROOT)
    os.environ.setdefault("NEXT_TELEMETRY_DISABLED", "1")
    if args.action == "install":
        run(["uv", "sync", "--locked"])
        run(["npm", "ci"], ROOT / "apps/web")
    elif args.action == "up":
        run([*compose, "up", "--build", "--detach", "--wait", "--wait-timeout", "180"])
        run([*compose, "exec", "-T", "api", "python", "scripts/runtime_checks.py", "verify"])
    elif args.action == "down":
        run([*compose, "down"])
    elif args.action == "status":
        run([*compose, "ps", "--all"])
    elif args.action == "migrate":
        run([*compose, "run", "--rm", "migrate"])
    elif args.action in {"health", "verify"}:
        run([*compose, "exec", "-T", "api", "python", "scripts/runtime_checks.py", args.action])
        if args.action == "health":
            run([*compose, "ps", "--all"])
    elif args.action == "api":
        run(
            [
                "uv",
                "run",
                "--locked",
                "uvicorn",
                "cr_api.main:create_app",
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                "8000",
                "--no-access-log",
            ]
        )
    elif args.action == "web":
        run(["npm", "run", "dev"], ROOT / "apps/web")
    elif args.action == "build":
        run(["npm", "run", "build"], ROOT / "apps/web")
        run(["npm", "run", "typecheck"], ROOT / "apps/web")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.CalledProcessError) as exc:
        print(
            str(exc)
            if isinstance(exc, RuntimeError)
            else f"Command failed with exit code {exc.returncode}",
            file=sys.stderr,
        )
        raise SystemExit(1)
