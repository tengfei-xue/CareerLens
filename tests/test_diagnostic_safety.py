from test_diagnostic_execution import _run


def test_mixed_learning_and_unrelated_practice_cannot_be_promoted():
    _, report = _run(
        "PostgreSQL required",
        [("f", "I built Python services; I only read PostgreSQL docs", "self_reported")],
    )
    assert report.assessments[0].relation == "learning_or_exposure_only"


def test_negative_and_qualified_claims_abstain():
    for jd, fact in [
        ("Python required", "I never used Python"),
        ("5 years Python required", "I built Python services"),
        ("Python and PostgreSQL required", "I built Python services"),
    ]:
        _, report = _run(jd, [("f", fact, "self_reported")])
        assert report.assessments[0].relation == "unclear_user_claim"


def test_many_gaps_generate_distinct_grounded_actions():
    _, report = _run(
        "Python required\nPostgreSQL required\nRedis required",
        [("f", "I built web pages", "self_reported")],
    )
    assert report.outcome == "complete"
    assert len(report.actions) == 3


def test_semantic_validator_rejects_schema_valid_learning_promotion():
    import pytest
    from cr_core.diagnostic_execution import validate_grounding

    _, report = _run("Python required", [("f", "I read Python books", "self_reported")])
    forged = report.assessments[0].model_copy(
        update={"relation": "direct_practice_claim", "support_level": "self_reported"}
    )
    with pytest.raises(ValueError, match="evidence_grounding_mismatch"):
        validate_grounding(report.model_copy(update={"assessments": (forged,)}))


def test_extraction_limit_reports_partial_instead_of_silent_completion():
    _, report = _run(
        "\n".join(f"Python requirement {i}" for i in range(42)),
        [("f", "I built web pages", "self_reported")],
    )
    assert report.outcome == "partial"
    assert report.limitations


def test_practice_claim_requires_explicit_personal_supported_grammar():
    for statement in [
        "My colleague built Python services",
        "I watched someone who used Python",
        "I plan to build Python services",
        "I used Python as an example",
        "I built houses and Python interests me",
    ]:
        _, report = _run("Python required", [("f", statement, "self_reported")])
        assert report.assessments[0].relation != "direct_practice_claim"


def test_extraction_does_not_hide_exactly_one_omitted_line():
    _, report = _run(
        "\n".join(f"Python requirement {i}" for i in range(41)),
        [("f", "I built web pages", "self_reported")],
    )
    assert report.outcome == "partial"


def test_long_fact_identifiers_and_chinese_practice_are_supported():
    _, report = _run("Python required", [("f" * 64, "我使用Python开发了服务", "self_reported")])
    assert report.assessments[0].relation == "direct_practice_claim"


def test_action_tampering_is_rejected_beyond_schema():
    import pytest
    from cr_core.diagnostic_execution import validate_grounding

    _, report = _run("Python required", [("f", "I read Python books", "self_reported")])
    action = report.actions[0].model_copy(update={"action": "Improve everything"})
    with pytest.raises(ValueError, match="action_grounding_mismatch"):
        validate_grounding(report.model_copy(update={"actions": (action,)}))


def test_shared_topic_does_not_prove_additional_requirement_scope():
    for jd in [
        "Python security required",
        "Python debugging required",
        "Python and leadership required",
        "Python processing transactions required",
    ]:
        _, report = _run(jd, [("f", "I built Python services", "self_reported")])
        assert report.assessments[0].relation == "unclear_user_claim"


def test_semantic_validator_checks_evidence_binding_not_just_ids():
    import pytest
    from cr_core.diagnostic_execution import validate_grounding

    _, report = _run(
        "Python required",
        [
            ("f1", "I built Python services", "self_reported"),
            ("f2", "I read Java books", "self_reported"),
        ],
    )
    refs = (
        report.personal_evidence[0].model_copy(update={"fact_id": "f2"}),
        report.personal_evidence[1],
    )
    with pytest.raises(ValueError, match="personal_evidence_binding_mismatch"):
        validate_grounding(report.model_copy(update={"personal_evidence": refs}))
