"""Board and interview records through the application role, including erasure."""

import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from cr_api.main import create_app
from cr_core.personal_deletion import erase_personal_data, preview_personal_deletion
from cr_core.personal_export import export_personal_data
from cr_core.preparation_schedule_service import ChangeItem, change_schedule_item, get_schedule
from cr_core.role_insights import role_insights
from cr_core.role_progress import (
    BoardChanges,
    SaveReview,
    delete_review,
    get_board,
    list_reviews,
    practice_from_review,
    save_board,
    save_review,
)
from cr_core.roles import RoleError, save_role
from fastapi.testclient import TestClient
from test_api import local_headers as local_headers
from test_api import research_settings
from test_database import db as db
from test_roles import new_identity, role_request

pytestmark = pytest.mark.integration


def change(role_id, stage, revision=0):
    return {"role_id": str(role_id), "expected_revision": revision, "stage": stage}


def review(**changes):
    return SaveReview.model_validate(
        {
            "interview_date": "2026-01-10",
            "round_name": "技术一面",
            "outcome": "pending",
            "notes": "私人复盘",
            "next_practice": "索引优化",
            "expected_revision": 0,
            **changes,
        }
    )


def test_progress_atomic_revision_and_archive(db):
    owner, other = new_identity(db), new_identity(db)
    a, b = uuid4(), uuid4()
    for role_id in (a, b):
        save_role(db.app, owner, role_request(role_id, 0))

    def move(stage):
        try:
            return save_board(db.app, owner, BoardChanges(items=[change(a, stage)]))
        except RoleError as error:
            return error.code

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(move, ["applied", "preparing"]))
    assert results.count("progress_conflict") == 1
    board = get_board(db.app, owner)
    assert move(board["items"][0]["stage"]) == board
    assert get_board(db.app, other) == {"items": []}
    with pytest.raises(RoleError, match="active_role_not_found"):
        save_board(db.app, other, BoardChanges(items=[change(a, "applied")]))
    with pytest.raises(RoleError, match="progress_conflict"):
        save_board(db.app, owner, BoardChanges(items=[change(b, "applied"), change(a, "watching")]))
    assert get_board(db.app, owner) == board
    save_role(db.app, owner, role_request(a, 1).model_copy(update={"archived": True}))
    with pytest.raises(RoleError, match="active_role_not_found"):
        save_review(db.app, owner, a, uuid4(), review())
    assert move("watching") == "active_role_not_found"
    save_role(db.app, owner, role_request(a, 2))
    assert get_board(db.app, owner) == board
    assert (
        save_board(db.app, owner, BoardChanges(items=[change(a, "watching", 1)]))["items"][0][
            "revision"
        ]
        == 2
    )


def test_private_review_in_export_preview_and_erasure(db):
    owner, other = new_identity(db), new_identity(db)
    role_id, review_id = uuid4(), uuid4()
    for identity, note in [(owner, "私人复盘"), (other, "另一用户")]:
        save_role(db.app, identity, role_request(role_id, 0))
        save_board(db.app, identity, BoardChanges(items=[change(role_id, "applied")]))
        save_review(
            db.app,
            identity,
            role_id,
            review_id,
            review(notes=note, outcome="rejected", rejection_reason="role_fit"),
        )
    sections = json.loads(export_personal_data(db.app, owner))["sections"]
    assert [item["notes"] for item in sections["interview_reviews"]] == ["私人复盘"]
    assert sections["interview_reviews"][0]["rejection_reason"] == "role_fit"
    assert sections["role_progress"][0]["stage"] == "applied"
    counts = preview_personal_deletion(db.app, owner)["counts"]
    assert counts["interview_reviews"] == counts["role_progress"] == 1
    erase_personal_data(db.app, owner, uuid4())
    counts = preview_personal_deletion(db.app, owner)["counts"]
    assert counts["interview_reviews"] == counts["role_progress"] == 0
    assert list_reviews(db.app, other, role_id)["items"][0]["notes"] == "另一用户"


def test_review_practice_replay_restores_edits_and_keeps_private_notes_out(db):
    owner = new_identity(db)
    a, b, review_id = uuid4(), uuid4(), uuid4()
    for role_id in (a, b):
        save_role(db.app, owner, role_request(role_id, 0))
    args = (db.app, owner, a, review_id)
    first = save_review(*args, review())
    assert first == save_review(*args, review())
    with pytest.raises(RoleError, match="review_conflict"):
        save_review(db.app, owner, b, review_id, review())
    item = practice_from_review(*args, 1)["item_id"]
    assert list_reviews(db.app, owner, a)["items"][0]["practice_added"]
    schedule = get_schedule(db.app, owner)
    assert schedule["items"][0]["manual_role_id"] == str(a)
    assert "私人复盘" not in str(schedule)
    change_schedule_item(
        db.app, owner, item, ChangeItem(action="edit", title="新练习", expected_revision=1)
    )
    change_schedule_item(db.app, owner, item, ChangeItem(action="remove", expected_revision=2))
    assert not list_reviews(db.app, owner, a)["items"][0]["practice_added"]
    save_review(*args, review(expected_revision=1, outcome="passed"))
    for action in [practice_from_review, delete_review]:
        with pytest.raises(RoleError, match="review_conflict"):
            action(*args, 1)
    for _ in range(2):
        assert practice_from_review(*args, 2)["item_id"] == item
    assert list_reviews(db.app, owner, a)["items"][0]["practice_added"]
    assert get_schedule(db.app, owner)["revision"] == 4
    assert get_schedule(db.app, owner)["items"][0]["title"] == "新练习"
    save_review(*args, review(expected_revision=2, next_practice="新题目"))
    assert not list_reviews(db.app, owner, a)["items"][0]["practice_added"]
    assert practice_from_review(*args, 3)["item_id"] != item
    delete_review(*args, 3)
    assert not list_reviews(db.app, owner, a)["items"]
    assert len(get_schedule(db.app, owner)["items"]) == 2


def test_board_review_http(db, local_headers, authenticate_as):
    owner = new_identity(db)
    role_id = uuid4()
    save_role(db.app, owner, role_request(role_id, 0))
    authenticate_as(owner)
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(owner.workspace_id),
        research_actor_id=str(owner.actor_id),
    )
    with TestClient(create_app(settings), headers=local_headers) as client:
        board = "/v1/roles/board"
        body = {"items": [change(role_id, "preparing")]}
        assert (
            client.put(
                board, json=body, headers={"Origin": "https://untrusted.invalid"}
            ).status_code
            == 403
        )
        assert client.put(board, json={"items": body["items"] * 2}).status_code == 422
        assert client.put(board, json=body).status_code == 200
        assert client.get(board).json()["items"][0]["stage"] == "preparing"
        path = f"/v1/roles/{role_id}/reviews"
        url = f"{path}/{uuid4()}"
        payload = review().model_dump(mode="json")
        for field, value in [
            ("round_name", " "),
            ("notes", "\x00"),
            ("interview_date", "2026-02-29"),
            ("outcome", "unknown"),
            ("rejection_reason", "technical"),
            ("next_practice", "a" * 241),
        ]:
            assert client.put(url, json={**payload, field: value}).status_code == 422
        assert client.put(url, json=payload).status_code == 200
        assert client.get("/v1/roles/insights").json()["pending"] == 1
        assert client.put(url, json={**payload, "notes": "changed"}).status_code == 409
        response = client.get(path)
        assert "no-store" in response.headers["cache-control"]
        assert response.json()["items"][0]["interview_date"] == payload["interview_date"]
        assert client.post(url + "/practice?expected_revision=1").status_code == 200
        assert client.delete(url + "?expected_revision=1").status_code == 204
        assert client.delete(url + "?expected_revision=1").status_code == 404


def test_review_history_is_paged_and_ties_are_stable(db):
    owner = new_identity(db)
    role_id = uuid4()
    save_role(db.app, owner, role_request(role_id, 0))
    ids = sorted((uuid4() for _ in range(21)), reverse=True)
    for review_id in ids:
        save_review(db.app, owner, role_id, review_id, review(next_practice=""))
    first = list_reviews(db.app, owner, role_id)
    second = list_reviews(db.app, owner, role_id, 20)
    assert first["has_more"] and not second["has_more"]
    assert [row["id"] for row in first["items"]] == ids[:20]
    assert [row["id"] for row in second["items"]] == ids[20:]
    with pytest.raises(RoleError, match="review_practice_empty"):
        practice_from_review(db.app, owner, role_id, ids[0], 1)


def test_insights_count_jobs_separately_from_rounds_and_respect_schedule_and_archive(db):
    owner, other = new_identity(db), new_identity(db)
    a, b = uuid4(), uuid4()
    for role in (a, b):
        save_role(db.app, owner, role_request(role, 0))
    save_board(db.app, owner, BoardChanges(items=[change(a, "applied"), change(b, "applied")]))
    for result in ("passed", "pending", "rejected", "offer"):
        save_review(
            db.app,
            owner,
            a,
            uuid4(),
            review(outcome=result, rejection_reason="technical" if result == "rejected" else None),
        )
    stats = role_insights(db.app, owner)
    assert (stats["applied"], stats["interviewed"], stats["offers"]) == (2, 1, 1)
    assert (stats["passed"], stats["rejected"], stats["pending"]) == (2, 1, 1)
    assert stats["reasons"] == {"technical": 1}
    assert "私人复盘" not in str(stats)
    assert not role_insights(db.app, other)["priorities"]
    assert len(stats["priorities"]) == 1
    item = stats["priorities"][0]
    assert item["occurrences"] == 4
    new_item = practice_from_review(db.app, owner, a, item["id"], item["revision"])
    assert not role_insights(db.app, owner)["priorities"]
    change_schedule_item(
        db.app, owner, new_item["item_id"], ChangeItem(action="complete", expected_revision=1)
    )
    assert not role_insights(db.app, owner)["priorities"]
    save_role(db.app, owner, role_request(a, 1).model_copy(update={"archived": True}))
    after = role_insights(db.app, owner)
    assert after["applied"] == 1 and after["interviewed"] == after["passed"] == after["offers"] == 0
    assert not after["reasons"] and not after["priorities"]
