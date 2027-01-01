from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from cr_core.local_auth import register_local_account
from cr_core.preparation_budget import GrantTerms, budget_summary, preparation_defaults
from cr_core.preparation_model_policy import (
    load_effective_preparation_model_policy,
    preparation_policy_overview,
    preparation_policy_status,
    read_policy_document,
)
from pydantic import ValidationError
from sqlalchemy import text
from test_api import research_settings
from test_database import db as db

from scripts.preparation_budget import BudgetError, manage_budget


def _settings(tmp_path, **kwargs):
    return research_settings(
        chat_model="deepseek/deepseek-v4.1-flash-1214",
        chat_api_key="synthetic-test-only",
        preparation_model_policy_file=tmp_path / "policy.json",
        **kwargs,
    )


def test_budget_uses_peak_non_cached_rates_and_one_authorized_request(tmp_path):
    settings = _settings(tmp_path)
    config, quota = preparation_defaults(settings)
    assert config.allow_network and config.max_requests == quota.request_limit == 1
    assert config.max_tokens == quota.output_token_limit == 16384
    assert quota.cost_limit_micro == 262144
    assert GrantTerms().limits(quota)["cost_limit_micro"] == 26214400
    with pytest.raises(ValueError, match="pricing_unavailable"):
        preparation_defaults(research_settings())
    with pytest.raises(ValueError, match="endpoint_mismatch"):
        preparation_defaults(_settings(tmp_path, chat_base_url="https://other.example.org/v1"))
    for changes in ({"requests": 0}, {"requests": True}, {"grant": -1}, {"days": 366}):
        with pytest.raises(ValidationError):
            GrantTerms(**changes)


def test_budget_status_considers_every_cap_and_expiry(tmp_path):
    _, quota = preparation_defaults(_settings(tmp_path))
    now = datetime.now(UTC)
    account = GrantTerms(requests=2).limits(quota) | dict(
        requests_committed=0,
        input_tokens_committed=0,
        output_tokens_committed=0,
        enabled=True,
        blocked=False,
        breached=False,
        valid_from=now,
        expires_at=now + timedelta(days=1),
        held_cost_micro=1,
        settled_cost_micro=0,
    )
    assert budget_summary(account, quota, now)["remaining"] == 1
    for changes, expected in [
        ({"requests_committed": 2}, "exhausted"),
        ({"input_tokens_committed": 65537}, "exhausted"),
        ({"output_tokens_committed": 16385}, "exhausted"),
        ({"settled_cost_micro": 262144}, "exhausted"),
        ({"blocked": True}, "blocked"),
        ({"enabled": False}, "blocked"),
        ({"expires_at": now}, "expired"),
        ({"valid_from": now + timedelta(seconds=1)}, "pending"),
    ]:
        result = budget_summary(account | changes, quota, now)
        assert result["status"] == expected and result["remaining"] == 0


@pytest.mark.integration
def test_owner_grant_is_atomic_repeatable_and_explicit(db, tmp_path, monkeypatch):
    settings = _settings(
        tmp_path, migration_database_url=db.owner.url.render_as_string(hide_password=False)
    )
    terms = GrantTerms(requests=3, days=2)
    path = settings.preparation_model_policy_file
    with pytest.raises(BudgetError, match="尚未配置"):
        manage_budget(settings, db.a.context, terms)
    assert not path.exists()
    with monkeypatch.context() as patch:

        def fail(*args):
            raise OSError("simulated interruption after database commit")

        patch.setattr("cr_core.preparation_model_policy.os.replace", fail)
        with pytest.raises(OSError):
            manage_budget(settings, db.a.context, terms, apply=True)
    assert not list(tmp_path.iterdir())
    state = manage_budget(settings, db.a.context, terms, apply=True)
    assert state["remaining"] == 3
    assert manage_budget(settings, db.a.context, terms) == state
    assert (
        preparation_policy_overview(settings, db.a.context, db.app)["preparation_budget"] == state
    )
    assert preparation_policy_overview(settings, db.b.context, db.app) == {
        "preparation_policy": "missing"
    }
    assert preparation_policy_status(settings, db.a.context) == "configured"
    assert preparation_policy_status(settings, db.b.context) == "missing"
    assert load_effective_preparation_model_policy(db.app, db.b.context, settings) is None
    assert load_effective_preparation_model_policy(db.app, db.a.context, settings) is not None
    assert "synthetic-test-only" not in path.read_text()
    with pytest.raises(BudgetError, match="条款"):
        manage_budget(settings, db.a.context, GrantTerms(), apply=True)
    with pytest.raises(BudgetError, match="无法追加"):
        manage_budget(settings, db.a.context, GrantTerms(grant=2), apply=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(
            pool.map(
                lambda owner: manage_budget(settings, owner, terms, apply=True),
                [db.a.context, db.b.context, db.a.context],
            )
        )
    assert results[0] == results[2] == state
    registry = read_policy_document(settings)
    assert not registry.provision_unlisted and len(registry.entries) == 2
    with db.owner.connect() as conn:
        assert (
            conn.scalar(
                text(
                    "SELECT count(*) FROM model_budget_accounts WHERE authorization_version LIKE 'interview-v1-%'"
                )
            )
            == 2
        )


@pytest.mark.integration
def test_operator_can_select_active_account_by_username(db, tmp_path):
    settings = _settings(
        tmp_path, migration_database_url=db.owner.url.render_as_string(hide_password=False)
    )
    result, account = register_local_account(
        db.app,
        "budget-test",
        "scrypt$16384$8$1$" + "a" * 22 + "$" + "b" * 64,
        "c" * 64,
        "test-budget-key",
    )
    assert result == "created" and account
    with pytest.raises(BudgetError, match="未找到"):
        manage_budget(settings, "missing-user", GrantTerms(), apply=True)
    summary = manage_budget(settings, "Budget-test", GrantTerms(), apply=True)
    assert summary == manage_budget(settings, account, GrantTerms())
    assert preparation_policy_overview(settings, account, db.app)["preparation_budget"] == summary
