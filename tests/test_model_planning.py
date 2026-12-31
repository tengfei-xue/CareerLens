"""Synthetic v2 metadata only; not supplier documentation or permission to send."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone
from uuid import uuid4

import pytest
from cr_core.research.ledger_json import canonical_sha256
from cr_core.research.model_planning import (
    CATEGORIES,
    MAX_INT,
    ConsentConfig,
    ModelConsent,
    ModelPlanSnapshot,
    ModelPrice,
    ModelQuota,
    assemble_consent,
    authorization_digest,
    model_plan_digest,
    model_plan_payload,
    reserved_cost,
)
from cr_core.research.planning import ProfileInput, generate_plan
from pydantic import ValidationError
from test_research_planning import profile_input


def synthetic_config():
    return ConsentConfig.model_validate(
        {
            "config_version": "model-config-v3",
            "provider": "deepseek",
            "model": "deepseek-flash",
            "adapter_version": "deepseek-strict-profile-report-v2",
            "report_schema": "research-report-v1",
            "prompt_version": "a" * 64,
            "schema_sha256": "b" * 64,
            "thinking": "disabled",
            "max_tokens": 100,
            "max_request_bytes": 65536,
            "max_response_bytes": 131072,
            "total_timeout_ms": 30000,
            "connect_timeout_ms": 5000,
            "io_timeout_ms": 10000,
            "max_evidence": 10,
            "max_evidence_bytes": 16000,
            "max_total_evidence_bytes": 48000,
            "allow_network": False,
            "max_requests": 1,
            "max_input_bytes": 65536,
            "max_output_tokens": 100,
            "payload_version": "profile-report-payload-v2",
            "payload_builder_sha256": "c" * 64,
            "consent_version": "model-consent-v1",
            "data_categories": CATEGORIES,
        }
    )


def synthetic_account():
    now = datetime(2026, 10, 23, 3, 0, 0, 123456, tzinfo=UTC)
    price = {
        "input_ceiling": 1000,
        "output_ceiling": 8192,
        "input_rate_micro": 2000000,
        "output_rate_micro": 4000000,
        "fixed_micro": 0,
        "rounding": "ceil_total_v1",
        "bounds_evidence_sha256": "d" * 64,
    }
    return dict(
        id=uuid4(),
        owner_actor_id=uuid4(),
        authorized_by=uuid4(),
        authorization_version="synthetic-only-v1",
        authorization_evidence_sha256="e" * 64,
        provider="deepseek",
        model="deepseek-flash",
        currency="CNY",
        pricing_version="synthetic-price-v1",
        pricing_json=price,
        pricing_sha256=canonical_sha256(price),
        valid_from=now - timedelta(days=1),
        expires_at=now + timedelta(days=1),
        authorized_at=now,
        request_limit=1,
        input_token_limit=1000,
        output_token_limit=100,
        cost_limit_micro=2400,
    )


def synthetic_snapshot():
    request = ProfileInput.model_validate(profile_input())
    consent = assemble_consent(
        synthetic_account(),
        synthetic_config(),
        ModelQuota(
            request_limit=1, input_token_limit=1000, output_token_limit=100, cost_limit_micro=2400
        ),
    )
    return ModelPlanSnapshot(
        schema_version="profile-plan-v2",
        request=request,
        plan={
            "revision": 1,
            "status": "pending_confirmation",
            "content": generate_plan(request),
            "model_consent": consent,
        },
    )


def test_complete_digest_and_price_mapping():
    snap = synthetic_snapshot()
    assert snap.plan.model_consent.pricing.rounding_rule == "ceil_total_v1"
    assert snap.plan.model_consent.pricing.billing_output_ceiling == 8192
    assert snap.plan.model_consent.limits.output_ceiling == 100
    digest = model_plan_digest(snap)
    snap.plan.status = "confirmed"
    assert model_plan_digest(snap) == digest
    for path, value in [
        (("request", "job", "text"), '岗位😀\\"'),
        (("plan", "content", "gap_questions"), ["未知😀"]),
        (("plan", "model_consent", "quota", "cost_limit_micro"), 2500),
        (("plan", "model_consent", "processing", "prompt_sha256"), "f" * 64),
    ]:
        data = snap.model_dump(mode="json")
        cursor = data
        for part in path[:-1]:
            cursor = cursor[part]
        cursor[path[-1]] = value
        assert model_plan_digest(ModelPlanSnapshot.model_validate(data)) != digest
    data = snap.model_dump(mode="json")
    reordered = {k: data[k] for k in reversed(data)}
    assert model_plan_digest(ModelPlanSnapshot.model_validate(reordered)) == digest


def test_consent_request_limit_follows_configured_quota():
    account = synthetic_account()
    account["request_limit"] = 4
    consent = assemble_consent(
        account,
        synthetic_config(),
        ModelQuota(
            request_limit=2, input_token_limit=1000, output_token_limit=100, cost_limit_micro=2400
        ),
    )
    assert consent.limits.request_limit == 2
    assert consent.quota.request_limit == 2
    data = consent.model_dump()
    data["limits"]["request_limit"] = 3
    with pytest.raises(ValidationError, match="model_consent_invalid"):
        ModelConsent.model_validate(data)


@pytest.mark.parametrize(
    "path,value",
    [
        (("plan", "model_consent", "quota", "request_limit"), True),
        (("plan", "model_consent", "limits", "input_ceiling"), 1.0),
        (("plan", "model_consent", "quota", "cost_limit_micro"), MAX_INT + 1),
        (("plan", "model_consent", "pricing", "rounding_rule"), "ceil_combined_v1"),
        (("plan", "model_consent", "pricing", "pricing_sha256"), "0" * 64),
        (("plan", "model_consent", "expires_at"), "2026-02-30T00:00:00Z"),
        (("plan", "model_consent", "processing", "extra"), True),
        (("schema_version",), "profile-plan-v1"),
    ],
)
def test_strict_consent_rejects_invalid(path, value):
    data = synthetic_snapshot().model_dump(mode="json")
    cursor = data
    for key in path[:-1]:
        cursor = cursor[key]
    cursor[path[-1]] = value
    with pytest.raises((ValidationError, ValueError)):
        ModelPlanSnapshot.model_validate(data)


@pytest.mark.parametrize("value", [0, 1, "false", "true", None, [], {}])
def test_metadata_rejects_non_boolean_network_consent(value):
    cfg = synthetic_config().model_dump()
    cfg["allow_network"] = value
    with pytest.raises(ValidationError):
        ConsentConfig.model_validate(cfg)


def test_metadata_accepts_only_an_explicit_boolean_network_consent():
    # Opting in is allowed, but only through a literal JSON boolean. The default
    # stays False, so nothing enables network use implicitly.
    assert synthetic_config().allow_network is False
    opted_in = synthetic_config().model_dump()
    opted_in["allow_network"] = True
    assert ConsentConfig.model_validate(opted_in).allow_network is True


def test_integer_ceiling_and_overflow():
    price = deepcopy(synthetic_snapshot().plan.model_consent.pricing)
    price.input_micro_per_million = 1
    price.output_micro_per_million = 1
    price.fixed_micro = 2
    assert reserved_cost(1, 1, price) == 3
    assert reserved_cost(500000, 500000, price) == 3
    assert reserved_cost(500001, 500000, price) == 4
    price.input_micro_per_million = MAX_INT
    with pytest.raises(ValueError, match="model_cost_overflow"):
        reserved_cost(MAX_INT, 1, price)


def test_complete_original_price_hash_and_actual_output_reservation():
    account = synthetic_account()
    original = deepcopy(account)
    consent = assemble_consent(
        account, synthetic_config(), synthetic_snapshot().plan.model_consent.quota
    )
    assert consent.pricing.ledger_price(consent.limits) == original["pricing_json"]
    assert (
        canonical_sha256(consent.pricing.ledger_price(consent.limits)) == account["pricing_sha256"]
    )
    assert (
        reserved_cost(consent.limits.input_ceiling, consent.limits.output_ceiling, consent.pricing)
        == 2400
    )
    assert (
        reserved_cost(
            consent.limits.input_ceiling, consent.pricing.billing_output_ceiling, consent.pricing
        )
        == 34768
    )
    assert account == original


def test_each_ceiling_binds_separately_and_actual_cannot_exceed_billing():
    snap = synthetic_snapshot()
    original = model_plan_digest(snap)
    data = snap.model_dump(mode="json")
    data["plan"]["model_consent"]["pricing"]["billing_output_ceiling"] = 2048
    with pytest.raises(ValidationError, match="model_consent_invalid"):
        ModelPlanSnapshot.model_validate(data)
    consent = data["plan"]["model_consent"]
    price = snap.plan.model_consent.pricing.ledger_price(snap.plan.model_consent.limits)
    price["output_ceiling"] = 2048
    consent["pricing"]["pricing_sha256"] = canonical_sha256(price)
    assert model_plan_digest(ModelPlanSnapshot.model_validate(data)) != original
    data = snap.model_dump(mode="json")
    data["plan"]["model_consent"]["limits"]["output_ceiling"] = 99
    changed = ModelPlanSnapshot.model_validate(data)
    assert model_plan_digest(changed) != original
    assert (
        changed.plan.model_consent.pricing.pricing_sha256
        == snap.plan.model_consent.pricing.pricing_sha256
    )
    cfg = synthetic_config().model_dump()
    cfg.update(max_tokens=99, max_output_tokens=99)
    assembled = assemble_consent(
        synthetic_account(), ConsentConfig.model_validate(cfg), snap.plan.model_consent.quota
    )
    assert assembled.config_digest != snap.plan.model_consent.config_digest
    assert assembled.pricing.pricing_sha256 == snap.plan.model_consent.pricing.pricing_sha256
    data = snap.model_dump(mode="json")
    data["plan"]["model_consent"]["pricing"]["billing_output_ceiling"] = 99
    price["output_ceiling"] = 99
    data["plan"]["model_consent"]["pricing"]["pricing_sha256"] = canonical_sha256(price)
    with pytest.raises(ValidationError, match="model_consent_invalid"):
        ModelPlanSnapshot.model_validate(data)


def _set(data, path, value):
    for key in path[:-1]:
        data = data[key]
    data[path[-1]] = value


def _leaves(value, path=()):
    if isinstance(value, dict):
        for key, child in value.items():
            yield from _leaves(child, (*path, key))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _leaves(child, (*path, index))
    else:
        yield path, value


def test_digest_binds_every_field_of_all_five_components():
    snap = synthetic_snapshot()
    data = snap.model_dump(mode="json")
    expected = {
        "schema_version": data["schema_version"],
        "request": data["request"],
        "revision": data["plan"]["revision"],
        "content": data["plan"]["content"],
        "model_consent": data["plan"]["model_consent"],
    }
    assert model_plan_payload(snap) == expected
    digest = model_plan_digest(snap)
    assert digest == canonical_sha256(expected)
    paths = list(_leaves(expected))
    assert {path[0] for path, _ in paths} == set(expected)
    for path, value in paths:
        changed = deepcopy(expected)
        replacement = (
            value + 1 if type(value) is int else "changed" if value is None else value + "x"
        )
        _set(changed, path, replacement)
        assert canonical_sha256(changed) != digest, path
    for status in ("confirmed", "rejected"):
        data["plan"]["status"] = status
        assert model_plan_digest(ModelPlanSnapshot.model_validate(data)) == digest


@pytest.mark.parametrize(
    "path,value",
    [
        (("request", "goal"), '岗位😀\\"\n目标'),
        (("request", "profile", 0, "statement"), "事务"),
        (("request", "profile", 0, "evidence_status"), "insufficient"),
        (("request", "profile", 0, "excerpt"), "补充：练习过事务"),
        (("request", "job", "title"), "新岗位"),
        (("request", "job", "text"), "新岗位正文"),
        (
            ("request", "source_urls", 0),
            profile_input()["source_urls"][0].replace("/README.md", "/NEW.md"),
        ),
        (("request", "budget", "max_results"), 9),
        (("request", "budget", "timeout_seconds"), 1199),
        (("plan", "revision"), 2),
        (("plan", "content", "research_questions", 0), "核对事务？"),
        (("plan", "content", "gap_questions", 0), "未知能力？"),
        (
            ("plan", "content", "source_urls", 0),
            profile_input()["source_urls"][0].replace("/README.md", "/NEW.md"),
        ),
        (("plan", "content", "budget", "max_results"), 9),
        (("plan", "content", "budget", "timeout_seconds"), 1199),
        (("plan", "model_consent", "processing", "prompt_sha256"), "f" * 64),
        (("plan", "model_consent", "processing", "tool_schema_sha256"), "f" * 64),
        (("plan", "model_consent", "limits", "output_ceiling"), 99),
        (("plan", "model_consent", "limits", "payload_bytes"), 65535),
        (("plan", "model_consent", "limits", "response_bytes"), 131071),
        (("plan", "model_consent", "limits", "network_deadline_seconds"), 29),
        (("plan", "model_consent", "pricing", "pricing_version"), "synthetic-price-v2"),
        (("plan", "model_consent", "authorization", "account_id"), str(uuid4())),
        (("plan", "model_consent", "authorization", "authorization_version"), "synthetic-only-v2"),
        (("plan", "model_consent", "authorization", "authorization_digest"), "f" * 64),
        (("plan", "model_consent", "quota", "input_token_limit"), 1001),
        (("plan", "model_consent", "quota", "output_token_limit"), 101),
        (("plan", "model_consent", "quota", "cost_limit_micro"), 2401),
        (("plan", "model_consent", "valid_from"), "2026-10-22T03:00:02Z"),
        (("plan", "model_consent", "expires_at"), "2026-10-24T02:59:59Z"),
        (("plan", "model_consent", "config_digest"), "f" * 64),
    ],
)
def test_valid_changes_require_new_digest(path, value):
    snap = synthetic_snapshot()
    data = snap.model_dump(mode="json")
    _set(data, path, value)
    assert model_plan_digest(ModelPlanSnapshot.model_validate(data)) != model_plan_digest(snap)


@pytest.mark.parametrize(
    "field,value",
    [
        ("input_ceiling", 999),
        ("input_rate_micro", 1999999),
        ("output_rate_micro", 3999999),
        ("fixed_micro", 1),
        ("bounds_evidence_sha256", "f" * 64),
        ("output_ceiling", 4095),
    ],
)
def test_all_mutable_price_fields_require_new_hash_and_digest(field, value):
    account = synthetic_account()
    cfg = synthetic_config()
    quota = ModelQuota(
        request_limit=1, input_token_limit=1000, output_token_limit=100, cost_limit_micro=2401
    )
    account["cost_limit_micro"] = 2401
    before = assemble_consent(account, cfg, quota)
    account["pricing_json"][field] = value
    with pytest.raises(ValidationError, match="model_consent_invalid"):
        assemble_consent(account, cfg, quota)
    account["pricing_sha256"] = canonical_sha256(account["pricing_json"])
    after = assemble_consent(account, cfg, quota)
    assert before.pricing.pricing_sha256 != after.pricing.pricing_sha256
    assert canonical_sha256(before.model_dump()) != canonical_sha256(after.model_dump())


def _objects(value, path=()):
    if isinstance(value, dict):
        yield path, value
        for key, child in value.items():
            yield from _objects(child, (*path, key))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _objects(child, (*path, index))


def test_missing_extra_and_null_fields_rejected_at_all_object_levels():
    original = synthetic_snapshot().model_dump(mode="json")
    for path, obj in _objects(original):
        data = deepcopy(original)
        _set(data, (*path, "unexpected"), "synthetic-private-value")
        with pytest.raises(ValidationError) as error:
            ModelPlanSnapshot.model_validate(data)
        assert "synthetic-private-value" not in str(error.value)
        for key in obj:
            if (path == ("request",) and key == "budget") or key in ("excerpt", "origin"):
                continue  # Existing ProfileInput defaults remain part of the normalized digest.
            data = deepcopy(original)
            parent = data
            for part in path:
                parent = parent[part]
            del parent[key]
            # PlanBudget intentionally supplies defaults, inherited from v1.
            if path[-1:] != ("budget",):
                with pytest.raises(ValidationError):
                    ModelPlanSnapshot.model_validate(data)
            data = deepcopy(original)
            _set(data, (*path, key), None)
            with pytest.raises(ValidationError):
                ModelPlanSnapshot.model_validate(data)


def test_all_numeric_snapshot_fields_reject_bool_float_and_overflow():
    original = synthetic_snapshot().model_dump(mode="json")
    for path, value in _leaves(original):
        if type(value) is not int:
            continue
        for bad in (True, float(value), MAX_INT + 1):
            data = deepcopy(original)
            _set(data, path, bad)
            with pytest.raises(ValidationError):
                ModelPlanSnapshot.model_validate(data)


@pytest.mark.parametrize("value", ["", "\x00", "x\x00y", " v1", "v1 ", "x" * 129, "\ud800"])
@pytest.mark.parametrize("field", ["pricing_version", "authorization_version"])
def test_version_strings_are_postgres_text_and_utf8_compatible(field, value):
    data = synthetic_snapshot().model_dump(mode="json")
    obj = "pricing" if field == "pricing_version" else "authorization"
    data["plan"]["model_consent"][obj][field] = value
    with pytest.raises(ValidationError):
        ModelPlanSnapshot.model_validate(data)


@pytest.mark.parametrize(
    "value",
    [
        "2026-02-30T00:00:00Z",
        "0000-01-01T00:00:00Z",
        "2026-10-23T00:00:00",
        "2026-10-23T00:00:00+00:00",
        "2026-10-23T00:00:00.1Z",
        "2026-10-23T00:00:60Z",
        "２０２６-10-23T00:00:00Z",
        "2026-10-23T00:00:00Z\n",
    ],
)
def test_timestamp_requires_real_calendar_and_explicit_utc_seconds(value):
    data = synthetic_snapshot().plan.model_consent.model_dump()
    data["valid_from"] = value
    with pytest.raises(ValidationError) as error:
        ModelConsent.model_validate(data)
    assert value not in str(error.value)


def test_authorization_identity_has_explicit_utc_and_excludes_mutable_state():
    account = synthetic_account()
    digest = authorization_digest(account)
    equivalent = deepcopy(account)
    for key in ("valid_from", "expires_at", "authorized_at"):
        equivalent[key] = equivalent[key].astimezone(timezone(timedelta(hours=8)))
    assert authorization_digest(equivalent) == digest
    equivalent.update(
        enabled=False, blocked=True, requests_committed=1, held_cost_micro=2400, version=2
    )
    assert authorization_digest(equivalent) == digest
    for field in (
        "id",
        "owner_actor_id",
        "authorized_by",
        "authorization_version",
        "authorization_evidence_sha256",
        "pricing_version",
        "pricing_sha256",
        "request_limit",
        "input_token_limit",
        "output_token_limit",
        "cost_limit_micro",
        "valid_from",
        "expires_at",
        "authorized_at",
    ):
        changed = deepcopy(account)
        current = changed[field]
        changed[field] = (
            uuid4()
            if isinstance(current, type(uuid4()))
            else current + timedelta(seconds=1)
            if isinstance(current, datetime)
            else current + 1
            if type(current) is int
            else "f" * 64
            if field.endswith("sha256")
            else current + "-v2"
        )
        assert authorization_digest(changed) != digest, field


@pytest.mark.parametrize("field", ["valid_from", "expires_at", "authorized_at"])
def test_naive_authorization_time_never_uses_local_timezone(field):
    account = synthetic_account()
    account[field] = account[field].replace(tzinfo=None)
    with pytest.raises(ValueError, match="model_time_invalid"):
        authorization_digest(account)
    with pytest.raises(ValueError, match="model_time_invalid"):
        assemble_consent(account, synthetic_config(), synthetic_snapshot().plan.model_consent.quota)


def test_consent_time_narrows_account_window_including_microseconds():
    account = synthetic_account()
    consent = assemble_consent(
        account, synthetic_config(), synthetic_snapshot().plan.model_consent.quota
    )
    assert datetime.fromisoformat(consent.valid_from) >= account["valid_from"]
    assert datetime.fromisoformat(consent.expires_at) <= account["expires_at"]
    account["expires_at"] = account["valid_from"] + timedelta(microseconds=1)
    with pytest.raises(ValidationError, match="model_consent_invalid"):
        assemble_consent(account, synthetic_config(), synthetic_snapshot().plan.model_consent.quota)


@pytest.mark.parametrize(
    "field", ["request_limit", "input_token_limit", "output_token_limit", "cost_limit_micro"]
)
def test_consent_quota_cannot_exceed_initial_account_caps(field):
    account = synthetic_account()
    account[field] -= 1
    with pytest.raises(ValueError, match="model_quota_invalid"):
        assemble_consent(account, synthetic_config(), synthetic_snapshot().plan.model_consent.quota)


@pytest.mark.parametrize("value", [True, 1.0, None, -1, MAX_INT + 1])
def test_reserve_rejects_bad_integer_tokens(value):
    price = synthetic_snapshot().plan.model_consent.pricing
    with pytest.raises(ValueError, match="model_limits_invalid"):
        reserved_cost(value, 1, price)
    with pytest.raises(ValueError, match="model_limits_invalid"):
        reserved_cost(1, value, price)


def test_reserve_bigint_boundary_fixed_charge_and_exact_total_rounding():
    data = synthetic_snapshot().plan.model_consent.pricing.model_dump()
    data.update(input_micro_per_million=1, output_micro_per_million=1, fixed_micro=MAX_INT - 1)
    price = ModelPrice.model_validate(data)
    assert reserved_cost(1, 1, price) == MAX_INT
    assert reserved_cost(0, 0, price) == MAX_INT - 1
    with pytest.raises(ValueError, match="model_cost_overflow"):
        reserved_cost(1_000_000, 1, price)


def test_recursive_key_order_unicode_escaping_and_mutated_models():
    data = synthetic_snapshot().model_dump(mode="json")
    data["request"]["job"]["text"] = '中文😀\\"\n\t岗位'
    snap = ModelPlanSnapshot.model_validate(data)

    def reorder(value):
        if isinstance(value, dict):
            return {key: reorder(value[key]) for key in reversed(value)}
        if isinstance(value, list):
            return [reorder(child) for child in value]
        return value

    assert model_plan_digest(snap) == model_plan_digest(
        ModelPlanSnapshot.model_validate(reorder(data))
    )
    snap.plan.model_consent.limits.output_ceiling = True
    with pytest.raises(ValidationError):
        model_plan_digest(snap)


def test_account_price_shape_and_hash_fail_closed():
    for price in (None, {}, {**synthetic_account()["pricing_json"], "extra": 1}):
        account = synthetic_account()
        account["pricing_json"] = price
        with pytest.raises(ValueError, match="model_price_invalid"):
            assemble_consent(
                account, synthetic_config(), synthetic_snapshot().plan.model_consent.quota
            )


@pytest.mark.parametrize(
    "changes",
    [
        {"prompt_version": "f" * 64},
        {"schema_sha256": "f" * 64},
        {"max_tokens": 99, "max_output_tokens": 99},
        {"max_request_bytes": 65535, "max_input_bytes": 65535},
        {"max_response_bytes": 131071},
        {"total_timeout_ms": 29000},
        {"connect_timeout_ms": 4999},
        {"io_timeout_ms": 9999},
        {"max_evidence": 9},
        {"max_evidence_bytes": 15999},
        {"max_total_evidence_bytes": 47999},
        {"payload_builder_sha256": "f" * 64},
    ],
)
def test_every_mutable_config_field_binds_complete_config_digest(changes):
    account = synthetic_account()
    config = synthetic_config()
    quota = synthetic_snapshot().plan.model_consent.quota
    before = assemble_consent(account, config, quota)
    data = config.model_dump()
    data.update(changes)
    updated = ConsentConfig.model_validate(data)
    after = assemble_consent(account, updated, quota)
    assert after.config_digest == canonical_sha256(updated.model_dump())
    assert after.config_digest != before.config_digest
    assert after.pricing.pricing_sha256 == before.pricing.pricing_sha256


def test_config_missing_extra_null_numeric_and_version_fields_fail_closed():
    original = synthetic_config().model_dump()
    with pytest.raises(ValidationError):
        ConsentConfig.model_validate({**original, "unexpected": True})
    for key, value in original.items():
        data = deepcopy(original)
        del data[key]
        with pytest.raises(ValidationError):
            ConsentConfig.model_validate(data)
        for bad in [None, *([True, 1.0, MAX_INT + 1] if type(value) is int else [])]:
            data = {**original, key: bad}
            with pytest.raises(ValidationError):
                ConsentConfig.model_validate(data)
    for key in (
        "config_version",
        "provider",
        "model",
        "adapter_version",
        "report_schema",
        "thinking",
        "payload_version",
        "consent_version",
        "prompt_version",
        "schema_sha256",
        "payload_builder_sha256",
    ):
        with pytest.raises(ValidationError):
            ConsentConfig.model_validate({**original, key: "unsupported"})
    for changes in (
        {"max_tokens": 8193},
        {"max_evidence": 21},
        {"max_request_bytes": 131073},
        {"max_response_bytes": 262145},
        {"total_timeout_ms": 600001},
        {"max_output_tokens": 99},
        {"max_input_bytes": 65535},
        {"total_timeout_ms": 1000},
        {"data_categories": list(reversed(CATEGORIES))},
    ):
        with pytest.raises(ValidationError):
            ConsentConfig.model_validate({**original, **changes})
    assert ConsentConfig.model_validate({**original, "max_requests": 2}).max_requests == 2


def test_all_fixed_consent_versions_categories_and_hash_shapes_rejected():
    original = synthetic_snapshot().model_dump(mode="json")
    consent = original["plan"]["model_consent"]
    for path, value in _leaves(original):
        if not isinstance(value, str):
            continue
        if value in (
            "profile-plan-v2",
            "model-consent-v1",
            "bounded_job_report",
            "deepseek",
            "deepseek-flash",
            "deepseek-beta-chat-completions",
            "research-model-v2",
            "profile-report-payload-v2",
            "deepseek-strict-profile-report-v2",
            "research-report-v1",
            "CNY",
            "ceil_total_v1",
            *CATEGORIES,
        ) or (isinstance(path[-1], str) and path[-1].endswith(("sha256", "digest"))):
            data = deepcopy(original)
            _set(data, path, "unsupported")
            with pytest.raises(ValidationError):
                ModelPlanSnapshot.model_validate(data)
    for changes in (
        {"valid_from": consent["expires_at"]},
        {"expires_at": consent["valid_from"]},
        {"data_categories": list(reversed(CATEGORIES))},
        {"data_categories": CATEGORIES + ["other"]},
    ):
        with pytest.raises(ValidationError):
            ModelConsent.model_validate({**consent, **changes})


@pytest.mark.parametrize(
    "field", ["request_limit", "input_token_limit", "output_token_limit", "cost_limit_micro"]
)
@pytest.mark.parametrize("bad", [True, 1.0, None, -1, MAX_INT + 1])
def test_authorization_identity_numeric_types_are_strict(field, bad):
    account = synthetic_account()
    account[field] = bad
    with pytest.raises(ValidationError):
        authorization_digest(account)


def test_time_lower_bound_and_utc_conversion_overflow_are_explicit():
    account = synthetic_account()
    account["valid_from"] = datetime(1, 1, 1, tzinfo=UTC)
    consent = assemble_consent(
        account, synthetic_config(), synthetic_snapshot().plan.model_consent.quota
    )
    assert consent.valid_from == "0001-01-01T00:00:00Z"
    account["valid_from"] = datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=8)))
    with pytest.raises(ValidationError, match="model_time_invalid"):
        authorization_digest(account)


def test_invalid_account_identity_and_business_string_sizes_are_rejected():
    account = synthetic_account()
    del account["authorized_by"]
    with pytest.raises(ValueError, match="model_authorization_invalid"):
        authorization_digest(account)
    for path, value in (
        (("request", "goal"), "x" * 4001),
        (("request", "job", "title"), "x" * 121),
        (("request", "job", "text"), "x" * 12001),
        (("request", "profile", 0, "statement"), "x" * 501),
        (("plan", "content", "research_questions", 0), "x" * 501),
        (("request", "job", "text"), "\ud800"),
        (("request", "job", "text"), "\x00"),
    ):
        data = synthetic_snapshot().model_dump(mode="json")
        _set(data, path, value)
        with pytest.raises(ValidationError):
            ModelPlanSnapshot.model_validate(data)


def test_generation_config_accepts_every_consented_network_deadline():
    from cr_core.research.generation import GenerationConfig

    config = GenerationConfig(io_timeout=480, total_timeout=600)
    assert (config.io_timeout, config.total_timeout) == (480, 600)
    with pytest.raises(ValidationError):
        GenerationConfig(total_timeout=601)
