"""Direct historical 0025 upgrade against a dedicated real PostgreSQL database."""

import os
from uuid import uuid4

import pytest
from cr_core.database import BASELINE_REVISION, database_health
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from test_database import db as db
from test_database import migration

pytestmark = pytest.mark.integration


def test_upgrade_0025_preserves_published_outbox_and_refreshes_readiness(db):
    admin_url = make_url(os.environ["db_test_admin_url"]).set(drivername="postgresql+psycopg")
    database = "cr_delivery_upgrade_" + uuid4().hex[:12]
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT", hide_parameters=True)
    try:
        with admin.connect() as conn:
            conn.exec_driver_sql(f'CREATE DATABASE "{database}"')
    finally:
        admin.dispose()
    owner_url = admin_url.set(database=database)
    owner = create_engine(owner_url, hide_parameters=True)
    app = create_engine(
        owner_url.set(username="cr_app", password=os.environ["db_test_app_password"]),
        hide_parameters=True,
    )
    ids = dict(w=uuid4(), u=uuid4(), t=uuid4(), r=uuid4(), e=uuid4())
    try:
        # Frozen 0025 SQL fixture: no current task/claim/resume helper is used.
        with owner.begin() as conn:
            migration(conn, "0025_model_network_consent")
            conn.execute(
                text("INSERT INTO users(id,issuer,external_subject) VALUES (:u,'synthetic',:s)"),
                {**ids, "s": str(ids["u"])},
            )
            conn.execute(text("INSERT INTO workspaces(id,name) VALUES (:w,'synthetic')"), ids)
            conn.execute(
                text(
                    "INSERT INTO memberships(id,workspace_id,user_id,role) "
                    "VALUES (:id,:w,:u,'owner')"
                ),
                {**ids, "id": uuid4()},
            )
            conn.execute(
                text(
                    "INSERT INTO research_tasks(workspace_id,id,owner_id,goal,status) "
                    "VALUES (:w,:t,:u,'synthetic historical delivery','queued')"
                ),
                ids,
            )
            conn.execute(
                text(
                    "INSERT INTO research_runs(workspace_id,id,task_id,generation,status,"
                    "graph_version,input_snapshot,budget) "
                    "VALUES (:w,:r,:t,1,'queued','research-v1','{}','{}')"
                ),
                ids,
            )
            conn.execute(text("UPDATE research_tasks SET current_run_id=:r WHERE id=:t"), ids)
            conn.execute(
                text(
                    "INSERT INTO research_outbox_events(id,workspace_id,task_id,run_id,"
                    "event_type,payload,attempts,published_at) "
                    "VALUES (:e,:w,:t,:r,'research.run',jsonb_build_object("
                    "'workspace_id',CAST(:w AS uuid),'actor_id',CAST(:u AS uuid),"
                    "'task_id',CAST(:t AS uuid),'run_id',CAST(:r AS uuid),'generation',1),"
                    "2,now()-interval '6 minutes')"
                ),
                ids,
            )
            before = conn.scalar(text("SELECT to_jsonb(o) FROM research_outbox_events o"))
            old_fingerprint = conn.scalar(
                text("SELECT pg_get_functiondef('cr_model_resume_ready()'::regprocedure)")
            )
            assert conn.scalar(text("SELECT cr_model_consent_ready()")) is True
        with owner.begin() as conn:
            migration(conn)
            after = conn.scalar(text("SELECT to_jsonb(o) FROM research_outbox_events o"))
            assert after.pop("delivery_no") == 0
            assert after == before
            assert conn.scalar(text("SELECT cr_model_consent_ready()")) is True
            assert (
                conn.scalar(
                    text("SELECT pg_get_functiondef('cr_model_resume_ready()'::regprocedure)")
                )
                != old_fingerprint
            )
        assert database_health(app)["migration"] == BASELINE_REVISION
        # A repeated upgrade must preserve every old column and the additive default.
        with owner.begin() as conn:
            migration(conn)
            assert conn.scalar(text("SELECT to_jsonb(o) FROM research_outbox_events o")) == {
                **before,
                "delivery_no": 0,
            }
        for statement in (
            "UPDATE research_outbox_events SET published_at=NULL",
            "UPDATE research_outbox_events SET payload='{}'",
            "DELETE FROM research_outbox_events",
        ):
            with pytest.raises(IntegrityError) as caught:
                with owner.begin() as conn:
                    conn.exec_driver_sql(statement)
            assert caught.value.orig.sqlstate == "23514"
        with owner.connect() as conn:
            transaction = conn.begin()
            try:
                conn.exec_driver_sql(
                    "GRANT DELETE ON research_outbox_events TO cr_model_consent_executor"
                )
                assert conn.scalar(text("SELECT cr_model_consent_ready()")) is False
            finally:
                transaction.rollback()
        assert database_health(app)["migration"] == BASELINE_REVISION
    finally:
        app.dispose()
        owner.dispose()
