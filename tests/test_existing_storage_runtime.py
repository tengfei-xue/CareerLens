"""Local CLI regression only; never connects to Docker or the existing MinIO."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[1]


def script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_default_startup_never_enables_local_storage(monkeypatch):
    dev = script("dev")
    commands = []
    monkeypatch.setattr(dev, "run", lambda args: commands.append(args))
    monkeypatch.setattr("sys.argv", ["dev.py", "up"])
    dev.main()
    startup = next(command for command in commands if "up" in command)
    assert "--profile" not in startup
    assert "minio" not in startup
    assert startup[startup.index("-f") + 1] == str(ROOT / "infra/compose.yaml")


@pytest.mark.parametrize("action", ["down", "status"])
def test_lifecycle_does_not_manage_old_or_external_storage(monkeypatch, action):
    dev = script("dev")
    commands = []
    monkeypatch.setattr(dev, "run", lambda args: commands.append(args))
    monkeypatch.setattr("sys.argv", ["dev.py", action])
    dev.main()
    assert len(commands) == 1
    assert "--profile" not in commands[0]
    assert "--remove-orphans" not in commands[0]


def test_environment_example_requires_explicit_external_storage_configuration():
    dev = script("dev")
    assert not hasattr(dev, "initialize")
    values = dict(
        line.split("=", 1)
        for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    )
    for key in (
        "minio_endpoint",
        "minio_access_key",
        "minio_secret_key",
    ):
        assert values[key] == ""
    assert values["minio_bucket"] == ""


@pytest.mark.parametrize("entrypoint", ["initialize_storage", "check_storage"])
def test_missing_bucket_fails_without_creating_or_modifying_storage(monkeypatch, entrypoint):
    checks = script("runtime_checks")
    client = Mock()
    client.head_bucket.side_effect = ClientError({"Error": {"Code": "404"}}, "HeadBucket")
    monkeypatch.setattr(checks, "storage_client", lambda settings: client)
    with pytest.raises(ClientError):
        getattr(checks, entrypoint)(SimpleNamespace(minio_bucket="synthetic-existing-bucket"))
    assert [call[0] for call in client.method_calls] == ["head_bucket"]


def test_compose_and_image_inventory_have_no_managed_minio():
    content = (ROOT / "infra/compose.yaml").read_text(encoding="utf-8")
    assert "\n  minio:" not in content
    assert "minio/minio:" not in content
    assert "local-storage" not in content
    assert '"check-storage"' in content
    assert '"init-storage"' not in content


@pytest.mark.parametrize("version", [None, "synthetic-version"])
def test_storage_probe_cleans_up_its_object_on_read_failure(version):
    client = Mock()
    client.put_object.return_value = {"VersionId": version}
    client.get_object.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        script("runtime_checks").storage_roundtrip(client, "test-bucket")
    target = {"Bucket": "test-bucket", "Key": client.put_object.call_args.kwargs["Key"]}
    if version:
        target["VersionId"] = version
    client.get_object.assert_called_once_with(**target)
    client.delete_object.assert_called_once_with(**target)
