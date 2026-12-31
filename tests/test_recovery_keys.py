import os
import secrets

import pytest
from cr_api.local_auth import hash_recovery_code, read_legacy_recovery_secret
from cr_api.recovery_keys import (
    LEGACY_KEY_ID,
    RECOVERY_KEY_ID,
    LocalRecoveryKeys,
    RecoveryKeyUnavailable,
)
from redis import Redis


def test_legacy_recovery_key_is_imported_once_and_survives_without_redis(tmp_path):
    path = tmp_path / "recovery-keys.json"
    legacy = b"0123456789abcdef0123456789abcdef"
    calls = []
    store = LocalRecoveryKeys(object(), path, lambda: calls.append(True) or legacy)
    store._referenced_key_ids = lambda: frozenset({LEGACY_KEY_ID})

    store.ensure_ready()
    first = store.active_key()
    rebuilt = LocalRecoveryKeys(
        object(), path, lambda: pytest.fail("existing keyring must not depend on Redis")
    )
    rebuilt._referenced_key_ids = lambda: frozenset({LEGACY_KEY_ID})

    assert first.key_id == RECOVERY_KEY_ID
    assert rebuilt.key(RECOVERY_KEY_ID) == first
    assert rebuilt.key(LEGACY_KEY_ID).secret == legacy
    assert first.secret != legacy
    assert hash_recovery_code(rebuilt.key(LEGACY_KEY_ID).secret, "CLRS-AAAA-BBBB-CCCC") == (
        hash_recovery_code(legacy, "CLRS-AAAA-BBBB-CCCC")
    )
    assert calls == [True]
    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0


def test_readiness_rejects_a_keyring_missing_an_account_key_identifier(tmp_path):
    path = tmp_path / "recovery-keys.json"
    store = LocalRecoveryKeys(object(), path, lambda: b"unexpected" * 4)
    store._referenced_key_ids = lambda: frozenset()
    store.ensure_ready()

    store._referenced_key_ids = lambda: frozenset({LEGACY_KEY_ID})
    with pytest.raises(RecoveryKeyUnavailable, match="key material is missing"):
        store.ensure_ready()


def test_missing_durable_key_is_never_silently_regenerated(tmp_path):
    path = tmp_path / "recovery-keys.json"
    legacy_calls = []
    store = LocalRecoveryKeys(
        object(), path, lambda: legacy_calls.append(True) or b"unexpected" * 4
    )
    store._referenced_key_ids = lambda: frozenset({RECOVERY_KEY_ID})

    with pytest.raises(RecoveryKeyUnavailable):
        store.active_key()

    assert legacy_calls == []
    assert not path.exists()


@pytest.mark.skipif(os.name != "posix", reason="POSIX directory permissions are not available")
def test_writable_key_directory_is_rejected(tmp_path):
    path = tmp_path / "recovery-keys.json"
    tmp_path.chmod(0o777)
    store = LocalRecoveryKeys(object(), path, lambda: b"unexpected" * 4)
    store._referenced_key_ids = lambda: frozenset()
    try:
        with pytest.raises(RecoveryKeyUnavailable, match="permissions are too broad"):
            store.active_key()
        assert not path.exists()
    finally:
        tmp_path.chmod(0o700)


def test_legacy_bootstrap_requires_the_original_redis_key(tmp_path):
    path = tmp_path / "recovery-keys.json"
    store = LocalRecoveryKeys(
        object(), path, lambda: (_ for _ in ()).throw(RuntimeError("Redis unavailable"))
    )
    store._referenced_key_ids = lambda: frozenset({LEGACY_KEY_ID})

    with pytest.raises(RecoveryKeyUnavailable):
        store.active_key()

    assert not path.exists()


def test_imported_key_survives_real_redis_key_loss_and_process_restart(tmp_path):
    redis_url = os.getenv("CR_AUTH_TEST_REDIS_URL")
    if not redis_url:
        pytest.skip("Set CR_AUTH_TEST_REDIS_URL to a dedicated Redis test database")
    client = Redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)
    legacy = secrets.token_urlsafe(32).encode("ascii")
    path = tmp_path / "recovery-keys.json"
    try:
        client.set("cr:local-auth:secret", legacy)
        first_store = LocalRecoveryKeys(
            object(), path, lambda: read_legacy_recovery_secret(redis_url)
        )
        first_store._referenced_key_ids = lambda: frozenset({LEGACY_KEY_ID})
        first = first_store.active_key()

        client.delete("cr:local-auth:secret")
        restarted = LocalRecoveryKeys(
            object(),
            path,
            lambda: read_legacy_recovery_secret(redis_url),
        )
        restarted._referenced_key_ids = lambda: frozenset({LEGACY_KEY_ID})
        assert restarted.active_key() == first
        assert restarted.key(LEGACY_KEY_ID).secret == legacy
    finally:
        client.delete("cr:local-auth:secret")
        client.close()
