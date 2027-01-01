"""Keep the 620-target wraparound fixture independent of other pending work."""

import time
from uuid import UUID, uuid4

import pytest
from cr_core.tenancy import WorkspaceContext
from sqlalchemy import text
from test_database import db as db

pytestmark = pytest.mark.integration


def test_dispatch_cursor_pages_cover_more_than_six_hundred_targets(db):
    from cr_core.research.tasks import create_task
    from cr_worker.dispatcher import discover_targets

    actor = UUID(int=0xCA58_0000_0000_0000_0000_0000_0000_0000)
    generated = []
    with db.owner.begin() as conn:
        conn.execute(
            text("INSERT INTO users(id,issuer,external_subject) VALUES (:u,'synthetic',:s)"),
            {"u": actor, "s": str(actor)},
        )
        for ordinal in range(620):
            workspace = UUID(int=0xCA58_0000_0000_0000_0000_0000_0000_1000 + ordinal)
            conn.execute(
                text("INSERT INTO workspaces(id,name) VALUES (:w,'synthetic scale cursor')"),
                {"w": workspace},
            )
            conn.execute(
                text(
                    "INSERT INTO memberships(id,workspace_id,user_id,role) "
                    "VALUES (:id,:w,:u,'owner')"
                ),
                {"id": uuid4(), "w": workspace, "u": actor},
            )
            generated.append(WorkspaceContext(workspace, actor))
        conn.execute(
            text(
                "UPDATE dispatcher_work_cursor SET workspace_id=NULL,actor_id=NULL WHERE singleton"
            )
        )
    for identity in generated:
        create_task(db.app, identity, "synthetic scale cursor")

    pages = []
    durations = []
    for _ in range(4):
        started = time.perf_counter()
        page = discover_targets(db.app, limit=200)
        durations.append(time.perf_counter() - started)
        pages.append(page)
    assert [len(page) for page in pages] == [200, 200, 200, 200]
    assert all(len(set(page)) == len(page) for page in pages)
    assert [target for page in pages for target in page] == generated + generated[:180]
    assert max(durations) < 3.5
    print("dispatcher_scale_page_seconds=" + ",".join(f"{duration:.6f}" for duration in durations))
