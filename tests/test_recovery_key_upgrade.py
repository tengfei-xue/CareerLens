"""Historical 0111 accounts retain their legacy recovery-key identifier."""

import os
from uuid import uuid4

import pytest
from cr_api.recovery_keys import LEGACY_KEY_ID, LocalRecoveryKeys
from cr_core.database import BASELINE_REVISION, database_health
from cr_core.local_auth import read_local_auth
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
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
        keyring = LocalRecoveryKeys(app, tmp_path / "recovery-keys.json", lambda: legacy)
        keyring.ensure_ready()
        restarted = LocalRecoveryKeys(
            app,
            tmp_path / "recovery-keys.json",
            lambda: pytest.fail("persisted legacy key must survive Redis loss"),
        )
        assert restarted.key(LEGACY_KEY_ID).secret == legacy
        assert read_local_auth(app, "legacyuser").recovery_key_id == "legacy-redis-v1"
        assert database_health(app)["migration"] == BASELINE_REVISION
    finally:
        app.dispose()
        owner.dispose()
