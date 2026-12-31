import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from cr_core.learning_results import latest_learning_results, save_learning_result
from cr_core.personal_deletion import erase_personal_data, preview_personal_deletion
from cr_core.personal_export import export_personal_data
from cr_core.preparation import get_role_preparation_context
from cr_core.profile import ReplaceProfile, replace_profile
from cr_core.roles import save_role
from test_database import db as db
from test_roles import new_identity, role_request


@pytest.mark.integration
def test_manual_learning_result_is_version_bound_exported_and_erased(db):
    owner, other = new_identity(db), new_identity(db)
    replace_profile(
        db.app,
        owner,
        ReplaceProfile(
            request_id=uuid4(),
            expected_revision=0,
            content={"basics": {"summary": "API service experience"}},
        ),
    )
    role = save_role(
        db.app,
        owner,
        role_request(uuid4(), 0).model_copy(
            update={"description": "FastAPI service engineering"},
        ),
    )
    context = get_role_preparation_context(db.app, owner, role["id"])
    result = {
        "role_id": role["id"],
        "role_revision": context["role"]["revision"],
        "profile_revision": context["profile"]["revision"],
        "topic": "FastAPI",
        "checked_at": datetime.now(UTC).isoformat(),
        "incomplete": False,
        "items": [
            {
                "title": "example/fastapi-guide",
                "url": "https://github.com/example/fastapi-guide",
                "description": "",
                "language": "Python",
                "updated_at": datetime.now(UTC).isoformat(),
            }
        ],
    }

    save_learning_result(db.app, owner, result)

    current = latest_learning_results(db.app, owner, role["id"], context)
    assert current["FastAPI"]["items"][0]["title"] == "example/fastapi-guide"
    assert latest_learning_results(db.app, other, role["id"], context) == {}

    replace_profile(
        db.app,
        owner,
        ReplaceProfile(
            request_id=uuid4(),
            expected_revision=1,
            content={"basics": {"summary": "Updated API service experience"}},
        ),
    )
    refreshed_context = get_role_preparation_context(db.app, owner, role["id"])
    assert latest_learning_results(db.app, owner, role["id"], refreshed_context) == {}

    exported = json.loads(export_personal_data(db.app, owner))
    assert exported["sections"]["learning_results"][0]["topic"] == "FastAPI"
    assert preview_personal_deletion(db.app, owner)["counts"]["learning_results"] == 1

    erase_personal_data(db.app, owner, uuid4())

    assert latest_learning_results(db.app, owner, role["id"], context) == {}
