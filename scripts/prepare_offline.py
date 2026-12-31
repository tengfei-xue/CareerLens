"""Prepare credential-free Linux/amd64 build contexts from the Python and npm locks."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / ".local/s1/offline"


def run(args, cwd=ROOT):
    subprocess.run(
        [shutil.which(args[0]) or args[0], *args[1:]],
        cwd=cwd,
        check=True,
        stdout=subprocess.DEVNULL,
    )


def artifact_manifest(root: Path) -> dict[str, str]:
    if os.name == "nt":
        absolute = str(root.absolute())
        if not absolute.startswith("\\\\?\\"):
            # npm's content-addressed cache can exceed Windows' legacy path limit.
            prefix = "\\\\?\\UNC\\" if absolute.startswith("\\\\") else "\\\\?\\"
            root = Path(prefix + (absolute[2:] if prefix.endswith("UNC\\") else absolute))
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for name in ("python", "web")
        for path in (root / name).rglob("*")
        if path.is_file()
    }


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    python = OUT / "python"
    web = OUT / "web"
    python.mkdir(exist_ok=True)
    web.mkdir(exist_ok=True)
    wheels = python / "wheels"
    wheels.mkdir(exist_ok=True)
    requirements = python / "requirements.txt"
    run(
        [
            "uv",
            "export",
            "--locked",
            "--no-dev",
            "--no-emit-workspace",
            "--format",
            "requirements-txt",
            "--output-file",
            str(requirements),
        ]
    )
    # Use the invoking interpreter's pip; keep this helper outside the runtime dependencies.
    download = [
        sys.executable,
        "-m",
        "pip",
        "download",
        "--disable-pip-version-check",
        "--only-binary=:all:",
        "--python-version",
        "3.13",
        "--implementation",
        "cp",
        "--abi",
        "cp313",
        "--abi",
        "abi3",
        "--abi",
        "none",
    ]
    for platform in (
        "manylinux2014_x86_64",
        "manylinux_2_17_x86_64",
        "manylinux_2_28_x86_64",
        "manylinux_2_34_x86_64",
        "linux_x86_64",
    ):
        download += ["--platform", platform]
    # The export already pins transitive dependencies. Jieba has only a source archive.
    run(
        [
            *download,
            "--no-deps",
            "--no-binary=jieba",
            "--require-hashes",
            "-r",
            str(requirements),
            "-d",
            str(wheels),
        ]
    )
    run(
        [
            *download,
            "uv==0.11.14",
            "hatchling==1.32.4",
            "setuptools==84.2.1",
            "pathspec==1.1.1",
            "pluggy==1.7.0",
            "tomlkit==0.15.2",
            "trove-classifiers==2026.9.21.13",
            "-d",
            str(wheels),
        ]
    )
    ignore = shutil.ignore_patterns(
        "__pycache__",
        ".venv",
        ".pytest_cache",
        ".ruff_cache",
        ".env*",
        "*.local",
        "node_modules",
        ".next",
        "*.tsbuildinfo",
    )
    for folder in ("packages", "apps/api", "apps/worker", "scripts", "migrations"):
        shutil.copytree(ROOT / folder, python / folder, dirs_exist_ok=True, ignore=ignore)
    for name in (
        "pyproject.toml",
        "uv.lock",
        ".python-version",
        "alembic.ini",
        "memory-alembic.ini",
        "diagnostic-alembic.ini",
    ):
        shutil.copy2(ROOT / name, python / name)
    shutil.copy2(ROOT / "infra/Dockerfile.python.offline", python / "Dockerfile")
    shutil.copytree(ROOT / "apps/web", web, dirs_exist_ok=True, ignore=ignore)
    shutil.copy2(ROOT / "infra/Dockerfile.web.offline", web / "Dockerfile")
    cache = web / "npm-cache"
    lock = json.loads((web / "package-lock.json").read_text())
    urls = []
    for name, package in lock["packages"].items():
        if not name or not package.get("resolved"):
            continue
        if any(
            package.get(key) and value not in package[key]
            for key, value in (("os", "linux"), ("cpu", "x64"), ("libc", "glibc"))
        ):
            continue
        urls.append(package["resolved"])
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda url: run(["npm", "cache", "add", url, "--cache", str(cache)]), urls))
    manifest = artifact_manifest(OUT)
    (OUT / "sha256.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print("Prepared .local/s1/offline/{python,web}; transfer with verified base image archives.")


if __name__ == "__main__":
    os.environ.setdefault("NEXT_TELEMETRY_DISABLED", "1")
    main()
