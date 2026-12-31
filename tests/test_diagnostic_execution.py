import pytest
from cr_core.diagnostic import DiagnosticInput, DiagnosticJob, PersonalFact
from cr_core.diagnostic_execution import (
    confirm_review,
    execute_diagnostic,
    freeze_and_extract,
    refresh_legacy_wording,
    review_requirements,
    validate_grounding,
)


def _run(job_text, facts):
    request = DiagnosticInput(
        job=DiagnosticJob(job_id="job-1", title="Backend Engineer", text=job_text),
        facts=tuple(
            PersonalFact(fact_id=identifier, statement=statement, evidence_status=status)
            for identifier, statement, status in facts
        ),
    )
    extracted = freeze_and_extract(request)
    reviewed = review_requirements(extracted)
    confirmed = confirm_review(reviewed)
    return extracted, execute_diagnostic(extracted.snapshot, confirmed)


def test_relevant_practice_claim_is_generated_from_raw_input():
    extracted, report = _run(
        "Python experience required",
        [("fact-1", "I built Python services in production", "self_reported")],
    )

    assert extracted.review.requirements[0].category == "experience"
    assert extracted.review.requirements[0].extraction_status == "extracted"
    assert report.outcome == "complete"
    assert report.assessments[0].relation == "direct_practice_claim"
    assert report.assessments[0].personal_evidence_ids == ("pf-1",)
    assert report.actions == ()


def test_learning_only_never_becomes_practice():
    _, report = _run(
        "Python experience required",
        [("fact-1", "I read Python tutorials and studied Python", "self_reported")],
    )

    assert report.assessments[0].relation == "learning_or_exposure_only"
    assert report.assessments[0].support_level == "insufficient"
    assert report.actions[0].action_type == "practice_targeted_skill"


def test_missing_personal_evidence_is_an_evidence_gap():
    _, report = _run(
        "Python experience required",
        [("fact-1", "I built web pages", "self_reported")],
    )

    assert report.assessments[0].relation == "no_relevant_fact"
    assert report.assessments[0].support_level == "absent"
    assert "不能据此判断你不具备该能力" in report.assessments[0].explanation
    assert report.findings[0]["position"] == "evidence_gap"


def test_user_facing_wording_avoids_engineering_jargon():
    _, learning = _run(
        "Python experience required",
        [("fact-1", "I read Python tutorials and studied Python", "self_reported")],
    )
    assert "还不能证明实际做过" in learning.assessments[0].explanation
    assert "实践证据还不够" in learning.actions[0].why_now
    assert learning.actions[0].why_now != learning.assessments[0].explanation
    _, practice = _run(
        "Python experience required",
        [("fact-1", "I built Python services in production", "self_reported")],
    )
    assert "这是你的自述，未经核实" in practice.assessments[0].explanation
    assert practice.headline == "已完成本次岗位要求对照。"
    for text in (
        learning.assessments[0].explanation,
        practice.assessments[0].explanation,
        learning.actions[0].action,
        learning.actions[0].completion_evidence,
        learning.review.coverage_note,
    ):
        assert "self-reported" not in text
        assert "保守匹配" not in text
        assert "Requirement" not in text
        assert "Personal Fact" not in text
        assert "JD" not in text


def test_ambiguous_requirement_is_preserved():
    extracted, report = _run(
        "Work with stakeholders",
        [("fact-1", "I built Python services in production", "self_reported")],
    )

    requirement = extracted.review.requirements[0]
    assert requirement.extraction_status == "ambiguous"
    assert report.findings[0]["position"] == "requirement_ambiguous"


@pytest.mark.parametrize(
    "job_text,fact,expected",
    [
        ("本科及以上", "本科", "direct_practice_claim"),
        ("3年以上工作经验", "2020.01-2024.01 在某公司工作", "direct_practice_claim"),
        ("2年相关经验", "2020.01-2021.01 在某公司工作", "unclear_user_claim"),
        ("具备良好沟通能力", "我负责与客户沟通", "direct_practice_claim"),
        ("团队协作精神", "我参与跨团队协作", "direct_practice_claim"),
        (
            "4年以上工作经验",
            "本科 2016.09-2020.06，在A公司工作 2021.01-2023.01",
            "unclear_user_claim",
        ),
        ("Python experience required", "我建过房子，Python 只是兴趣", "unclear_user_claim"),
        (
            "Python experience required",
            "I built houses, and Python is just an interest",
            "unclear_user_claim",
        ),
    ],
)
def test_v2_grounding_covers_constraints_and_non_technical_work_without_overclaiming(
    job_text, fact, expected
):
    _, report = _run(job_text, [("fact-1", fact, "self_reported")])

    assert report.grounding_version == "v2"
    assert report.assessments[0].relation == expected
    if expected == "direct_practice_claim":
        assert report.actions == ()
    else:
        assert len(report.actions) == 1


def test_v2_actions_cover_every_unsupported_requirement_without_truncation_loss():
    _, report = _run("Python required\n" * 7, [("fact-1", "做过普通事务", "self_reported")])

    assert report.grounding_version == "v2"
    assert len(report.review.requirements) == 7
    assert len(report.actions) == 7
    assert len({action.action_id for action in report.actions}) == 7
    assert len({action.title for action in report.actions}) == 1
    assert len({action.action for action in report.actions}) == 1
    assert {action.target_requirement_ids[0] for action in report.actions} == {
        requirement.requirement_id for requirement in report.review.requirements
    }
    for action in report.actions:
        assert "req-" not in action.action
        assert (
            action.why_now
            != report.assessments[int(action.action_id.rsplit("-", 1)[1]) - 1].explanation
        )
    assert validate_grounding(report) == report


def test_v1_report_remains_valid_under_original_grounding():
    _, report = _run(
        "Python experience required",
        [("fact-1", "I built Python services in production", "self_reported")],
    )
    legacy = report.model_copy(update={"grounding_version": "v1"})

    assert validate_grounding(legacy) == legacy


def test_complete_zero_action_is_valid_when_all_requirements_are_supported():
    _, report = _run(
        "Python experience required",
        [("fact-1", "I built Python services in production", "self_reported")],
    )

    assert report.outcome == "complete"
    assert report.actions == ()
    assert report.no_actions_reason


def test_legacy_wording_refresh_maps_known_copy_and_keeps_evidence():
    _, report = _run(
        "Python experience required",
        [("fact-1", "I read Python tutorials and studied Python", "self_reported")],
    )
    assessment = report.assessments[0]
    action = report.actions[0]
    legacy = report.model_copy(
        update={
            "headline": "已完成本次要求覆盖诊断。",
            "review": report.review.model_copy(
                update={
                    "coverage_note": "每条非空 JD 要求行已保留原文定位；类别不明确的条目会标记为待确认。",
                }
            ),
            "assessments": (
                assessment.model_copy(
                    update={
                        "explanation": "材料含学习或接触限定词，不能据此断言直接实践。",
                        "unknowns": ("用户实践能力、范围及结果尚不能确定。",),
                    }
                ),
            ),
            "actions": (
                action.model_copy(
                    update={
                        "why_now": "现有材料只有学习或接触记录，无法证明直接实践。",
                        "completion_evidence": "可回看的代码、实验记录或项目说明，包含个人负责部分和结果。",
                    }
                ),
            ),
        }
    )
    refreshed = refresh_legacy_wording(legacy)
    assert refreshed == report
    assert validate_grounding(refreshed) == report
    assert refreshed.review.confirmed_digest == report.review.confirmed_digest
    assert refreshed.snapshot == report.snapshot


def test_legacy_wording_refresh_rebuilds_old_collect_evidence_action():
    _, report = _run(
        "Python experience required",
        [("fact-1", "I built web pages", "self_reported")],
    )
    action = report.actions[0]
    req = report.review.requirements[0]
    legacy = report.model_copy(
        update={
            "actions": (
                action.model_copy(
                    update={
                        "action": f"{req.requirement_id}「{req.normalized_text[:120]}」：先确认是否有相关经历；若有，补充项目、个人职责和结果，若没有则保持 Unknown。",
                        "completion_evidence": "新增一条与该 Requirement 直接相关、可回读的 Personal Fact 或澄清记录。",
                    }
                ),
            ),
        }
    )
    refreshed = refresh_legacy_wording(legacy)
    assert refreshed == report
    assert validate_grounding(refreshed) == report


def test_legacy_wording_refresh_never_rewrites_unknown_differences():
    _, report = _run(
        "Python experience required",
        [("fact-1", "I read Python tutorials and studied Python", "self_reported")],
    )
    tampered = report.model_copy(
        update={
            "assessments": (
                report.assessments[0].model_copy(update={"explanation": "完全不同的解释文本。"}),
            ),
        }
    )
    assert refresh_legacy_wording(tampered) == tampered
    with pytest.raises(ValueError):
        validate_grounding(refresh_legacy_wording(tampered))
