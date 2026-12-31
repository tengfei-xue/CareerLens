"""Deletion receipts expose no content and remain isolated from app writes."""

from uuid import uuid4

import pytest
from cr_core.tenancy import workspace_session
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_roles import new_identity

pytestmark = pytest.mark.integration


def test_receipts_are_owner_scoped_and_read_only_to_application(db):
    owner = new_identity(db)
    other = new_identity(db)
    request_id = uuid4()
    pending_request_id = uuid4()
    with db.owner.begin() as connection:
        xid = connection.scalar(text("SELECT pg_current_xact_id()::text"))
        connection.execute(
            text(
                "INSERT INTO personal_deletion_receipts("
                "workspace_id,owner_id,request_id,state,completed_at) "
                "VALUES (:workspace,:owner,:request,'completed',transaction_timestamp())"
            ),
            {
                "workspace": owner.workspace_id,
                "owner": owner.actor_id,
                "request": request_id,
            },
        )
        assert (
            connection.scalar(
                text(
                    "SELECT authorization_xid::text FROM personal_deletion_receipts WHERE request_id=:request"
                ),
                {"request": request_id},
            )
            == xid
        )
        connection.execute(
            text(
                "INSERT INTO personal_deletion_receipts(workspace_id,owner_id,request_id,state) "
                "VALUES (:workspace,:owner,:request,'started')"
            ),
            {
                "workspace": owner.workspace_id,
                "owner": owner.actor_id,
                "request": pending_request_id,
            },
        )

    for identity, expected in ((owner, 1), (other, 0)):
        with workspace_session(db.app, identity, read_only=True) as session:
            assert (
                session.scalar(
                    text(
                        "SELECT count(*) FROM personal_deletion_receipts WHERE request_id=:request"
                    ),
                    {"request": request_id},
                )
                == expected
            )
            if identity == owner:
                session.execute(text("SELECT set_config('cr.deletion_authorized','true',true)"))
                assert session.scalar(text("SELECT cr_personal_deletion_authorized()")) is False

    for statement in (
        "INSERT INTO personal_deletion_receipts(workspace_id,owner_id,request_id,state,completed_at) "
        "VALUES (:workspace,:owner,:request,'completed',transaction_timestamp())",
        "UPDATE personal_deletion_receipts SET state='started',completed_at=NULL WHERE request_id=:request",
        "DELETE FROM personal_deletion_receipts WHERE request_id=:request",
    ):
        with pytest.raises(DBAPIError):
            with workspace_session(db.app, owner) as session:
                session.execute(
                    text(statement),
                    {
                        "workspace": owner.workspace_id,
                        "owner": owner.actor_id,
                        "request": uuid4(),
                    },
                )
