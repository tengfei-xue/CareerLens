"""Exercise the offline staging and integrity manifest without downloads."""

import hashlib
import importlib.util
import json
import os
from pathlib import Path

import pytest


def load_offline():
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "prepare_offline", root / "scripts/prepare_offline.py"
    )
    offline = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(offline)
    return offline


def test_offline_bundle_stages_all_migration_configs(tmp_path, monkeypatch):
    offline = load_offline()
    source = tmp_path / "source"
    dest = tmp_path / "offline"
    for folder in (
        "packages",
        "apps/api",
        "apps/worker",
        "apps/web",
        "scripts",
        "migrations",
        "infra",
    ):
        (source / folder).mkdir(parents=True)
    (source / "apps/web/package-lock.json").write_text('{"packages": {}}')
    (source / "apps/web/.env.local").write_text("synthetic secret")
    for name in (
        "pyproject.toml",
        "uv.lock",
        ".python-version",
        "alembic.ini",
        "memory-alembic.ini",
        "diagnostic-alembic.ini",
        "infra/Dockerfile.python.offline",
        "infra/Dockerfile.web.offline",
    ):
        (source / name).write_text(name)
    monkeypatch.setattr(offline, "ROOT", source)
    monkeypatch.setattr(offline, "OUT", dest)
    monkeypatch.setattr(offline, "run", lambda _: None)

    offline.main()

    manifest = json.loads((dest / "sha256.json").read_text())
    for name in ("alembic.ini", "memory-alembic.ini", "diagnostic-alembic.ini"):
        staged = dest / "python" / name
        assert staged.read_bytes() == (source / name).read_bytes()
        assert manifest[f"python/{name}"] == hashlib.sha256(staged.read_bytes()).hexdigest()
    assert not (dest / "web/.env.local").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows long path regression")
def test_manifest_includes_npm_cache_packages_on_long_windows_paths(tmp_path):
    offline = load_offline()
    name = "web/npm-cache/_cacache/content-v2/sha512/67/3f/" + "a" * 124
    base = tmp_path / ("release-" + "a" * 90)
    path = base / name
    assert len(str(path)) > 260
    native = Path("\\\\?\\" + str(path))
    native.parent.mkdir(parents=True)
    native.write_bytes(b"synthetic npm tarball")

    manifest = offline.artifact_manifest(base)

    assert manifest[name] == hashlib.sha256(native.read_bytes()).hexdigest()
