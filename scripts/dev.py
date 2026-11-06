"""Cross-platform local entry point. Requires Python 3.13, uv, Node/npm and Docker."""

from __future__ import annotations

import argparse
import os
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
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


def initialize():
    target = ROOT / ".env"
    if target.exists():
        print("Existing .env preserved.")
        return
    db, app_db, redis = (secrets.token_hex(24) for _ in range(3))
    values = {
        "CR_POSTGRES_PASSWORD": db,
        "CR_APP_DATABASE_PASSWORD": app_db,
        "CR_REDIS_PASSWORD": redis,
        "CR_DATABASE_URL": f"postgresql://cr_app:{app_db}@127.0.0.1:55433/cr_local",
        "CR_MIGRATION_DATABASE_URL": f"postgresql://cr_local:{db}@127.0.0.1:55433/cr_local",
        "CR_REDIS_URL": f"redis://:{redis}@127.0.0.1:56379/0",
        "CR_S3_ENDPOINT": "",
        "CR_S3_ENDPOINT_INTERNAL": "",
        "CR_S3_ACCESS_KEY": "",
        "CR_S3_SECRET_KEY": "",
        "CR_S3_BUCKET": "cr-local-example",
        "CR_S3_REGION": "us-east-1",
    }
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:
        out.write("".join(f"{key}={value}\n" for key, value in values.items()))
    print(
        "Created ignored .env; configure existing server MinIO endpoints and restricted credentials."
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=[
            "init",
            "install",
            "up",
            "down",
            "status",
            "health",
            "migrate",
            "verify",
            "test",
            "api",
            "web",
            "build",
            "regression",
            "database-test",
        ],
    )
    parser.add_argument(
        "--offline", action="store_true", help="Use verified, prebuilt local images"
    )
    parser.add_argument(
        "--external-storage",
        action="store_true",
        help="Compatibility flag; existing server MinIO is always used",
    )
    args = parser.parse_args()
    compose = list(COMPOSE)
    if args.offline:
        compose += ["-f", str(ROOT / "infra/compose.offline.yaml")]
    if args.external_storage:
        compose += ["-f", str(ROOT / "infra/compose.external-storage.yaml")]
    os.chdir(ROOT)
    os.environ.setdefault("NEXT_TELEMETRY_DISABLED", "1")
    if args.action == "init":
        initialize()
    elif args.action == "install":
        run(["uv", "sync", "--locked"])
        run(["npm", "ci"], ROOT / "apps/web")
    elif args.action == "up":
        initialize()
        if args.offline:
            run([sys.executable, "scripts/verify_images.py"])
        build_flags = ["--no-build", "--pull", "never"] if args.offline else ["--build"]
        run([*compose, "up", *build_flags, "--detach", "--wait", "--wait-timeout", "180"])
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
    elif args.action == "test":
        run(["uv", "run", "--locked", "ruff", "check"])
        run(["uv", "run", "--locked", "ruff", "format", "--check"])
        run(["uv", "run", "--locked", "python", "-m", "pytest", "-m", "not integration", "-q"])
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
    elif args.action == "regression":
        run(["uv", "run", "--locked", "python", "scripts/regression.py"])
    elif args.action == "database-test":
        if not os.environ.get("CR_DB_TEST_ADMIN_URL") or not os.environ.get(
            "CR_DB_TEST_APP_PASSWORD"
        ):
            raise RuntimeError("Set CR_DB_TEST_ADMIN_URL and CR_DB_TEST_APP_PASSWORD explicitly")
        run(
            [
                "uv",
                "run",
                "--locked",
                "python",
                "-m",
                "pytest",
                "tests/test_database.py",
                "-q",
                "--tb=no",
            ]
        )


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
