"""Historical 0111 accounts retain their legacy recovery-key identifier."""

import json
import os
from uuid import uuid4

import pytest
from cr_api.recovery_keys import (
    LEGACY_KEY_ID,
    RECOVERY_KEY_ID,
    LocalRecoveryKeys,
)
from cr_core.database import BASELINE_REVISION, database_health
from cr_core.local_auth import change_local_password, read_local_auth, reset_local_password
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_database import migration

pytestmark = pytest.mark.integration


def test_0111_accounts_keep_legacy_recovery_key_after_forward_upgrade(db, tmp_path):
    admin_url = make_url(os.environ["db_test_admin_url"]).set(drivername="postgresql+psycopg")
    database = "cr_recovery_upgrade_" + uuid4().hex[:12]
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT", hide_parameters=True)
    try:
        with admin.connect() as connection:
            connection.exec_driver_sql(f'CREATE DATABASE "{database}"')
    finally:
        admin.dispose()
    owner_url = admin_url.set(database=database)
    owner = create_engine(owner_url, hide_parameters=True)
    app = create_engine(
        owner_url.set(username="cr_app", password=os.environ["db_test_app_password"]),
        hide_parameters=True,
    )
    account, workspace = uuid4(), uuid4()
    password_hash = "scrypt$16384$8$1$" + "A" * 22 + "$" + "a" * 64
    recovery_hash = "b" * 64
    try:
        with owner.begin() as connection:
            migration(connection, "0111_dispatcher_work_discovery")
            connection.execute(
                text(
                    "INSERT INTO users(id,issuer,external_subject) "
                    "VALUES (:account,'urn:careerlens:local','legacyuser')"
                ),
                {"account": account},
            )
            connection.execute(
                text("INSERT INTO workspaces(id,name) VALUES (:workspace,'legacy workspace')"),
                {"workspace": workspace},
            )
            connection.execute(
                text(
                    "INSERT INTO memberships(id,workspace_id,user_id,role) "
                    "VALUES (:id,:workspace,:account,'owner')"
                ),
                {"id": uuid4(), "workspace": workspace, "account": account},
            )
            connection.execute(
                text(
                    "INSERT INTO local_auth_credentials("
                    "user_id,workspace_id,username,password_hash,recovery_code_hash) "
                    "VALUES (:account,:workspace,'legacyuser',:password_hash,:recovery_hash)"
                ),
                {
                    "account": account,
                    "workspace": workspace,
                    "password_hash": password_hash,
                    "recovery_hash": recovery_hash,
                },
            )
        with owner.begin() as connection:
            migration(connection)
            assert (
                connection.execute(
                    text(
                        "SELECT recovery_key_id FROM local_auth_credentials "
                        "WHERE username='legacyuser'"
                    )
                ).scalar_one()
                == "legacy-redis-v1"
            )
            assert (
                connection.scalar(
                    text(
                        "SELECT count(*) FROM local_auth_recovery_key_usage "
                        "WHERE key_id='legacy-redis-v1'"
                    )
                )
                == 1
            )
            assert connection.scalar(text("SELECT cr_model_consent_ready()")) is True
        legacy = b"synthetic-legacy-recovery-key-0001"
        path = tmp_path / "recovery-keys.json"
        keyring = LocalRecoveryKeys(app, path, lambda: legacy)
        keyring.ensure_ready()
        restarted = LocalRecoveryKeys(
            app,
            path,
            lambda: pytest.fail("persisted legacy key must survive Redis loss"),
        )
        assert restarted.key(LEGACY_KEY_ID).secret == legacy
        assert read_local_auth(app, "legacyuser").recovery_key_id == "legacy-redis-v1"
        assert keyring._referenced_key_ids() == frozenset({"legacy-redis-v1"})
        with owner.connect() as connection:
            assert (
                connection.scalar(
                    text(
                        "SELECT count(*) FROM local_auth_recovery_key_usage "
                        "WHERE key_id='legacy-redis-v1'"
                    )
                )
                == 1
            )
        with pytest.raises(DBAPIError) as caught:
            with app.connect() as connection:
                connection.execute(text("SELECT recovery_code_hash FROM local_auth_credentials"))
        assert caught.value.orig.sqlstate == "42501"

        reset_hash = password_hash[:-1] + "c"
        reset_args = (
            app,
            "legacyuser",
            recovery_hash,
            reset_hash,
            "d" * 64,
            LEGACY_KEY_ID,
            RECOVERY_KEY_ID,
        )
        assert reset_local_password(*reset_args) == ("updated", 2)
        assert reset_local_password(*reset_args) == ("invalid", None)
        updated = read_local_auth(app, "legacyuser")
        assert updated.password_hash == reset_hash and updated.auth_version == 2
        assert updated.recovery_key_id == RECOVERY_KEY_ID
        change_args = (app, "legacyuser", updated.identity)
        assert change_local_password(*change_args, 1, password_hash) == ("conflict", None)
        assert change_local_password(*change_args, 2, password_hash) == ("updated", 3)
        changed = read_local_auth(app, "legacyuser")
        assert changed.password_hash == password_hash and changed.auth_version == 3
        assert keyring._referenced_key_ids() == frozenset({RECOVERY_KEY_ID})
        document = json.loads(path.read_text(encoding="utf-8"))
        document["keys"].pop(LEGACY_KEY_ID)
        path.write_text(
            json.dumps(document, sort_keys=True, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )
        rotated = LocalRecoveryKeys(
            app,
            path,
            lambda: pytest.fail("rotated keyring must not require Redis"),
        )
        rotated.ensure_ready()
        assert rotated.active_key().key_id == RECOVERY_KEY_ID

        with owner.begin() as connection:
            connection.execute(
                text("DELETE FROM local_auth_credentials WHERE username='legacyuser'")
            )
        assert rotated._referenced_key_ids() == frozenset()
        assert database_health(app)["migration"] == BASELINE_REVISION
    finally:
        app.dispose()
        owner.dispose()
