from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(shutil.which("git") is None, reason="git is unavailable")
@pytest.mark.parametrize(
    "path",
    [
        "tests/conftest.py",
        "tests/test_engineering_assets.py",
        ".github/workflows/integration.yml",
        "scripts/ci_gate.py",
        "scripts/test_services.ps1",
        "docs/DEPLOYMENT.md",
        "docs/ARCHITECTURE.md",
    ],
)
def test_required_engineering_assets_are_not_ignored(path: str) -> None:
    result = subprocess.run(
        ["git", "check-ignore", "--quiet", path],
        cwd=ROOT,
        check=False,
    )
    assert result.returncode == 1, f"{path} must be eligible for version control"


@pytest.mark.skipif(shutil.which("git") is None, reason="git is unavailable")
@pytest.mark.parametrize(
    "path", [".env", ".local/recovery-keys.json", "tests/sensitive/example.py"]
)
def test_private_and_runtime_assets_remain_ignored(path: str) -> None:
    result = subprocess.run(
        ["git", "check-ignore", "--quiet", path],
        cwd=ROOT,
        check=False,
    )
    assert result.returncode == 0, f"{path} must remain excluded from version control"
