"""Synthetic contract tests: no ports, database, models, network or runtime writes."""

import copy
import json

import pytest
from cr_core.diagnostic import (
    DiagnosticInput,
    DiagnosticReport,
    InputSnapshot,
    RequirementReview,
    freeze_input,
    review_digest,
)
from pydantic import ValidationError


def snapshot():
    return freeze_input(
        DiagnosticInput.model_validate_json(
            json.dumps(
                {
                    "job": {
                        "job_id": "job-1",
                        "title": "合成岗位",
                        "text": "熟悉 Python\r\n事务经验优先 😀",
                    },
                    "facts": [
                        {
                            "fact_id": "fact-1",
                            "statement": "实现过 Python 服务",
                            "evidence_status": "self_reported",
                        },
                        {
                            "fact_id": "fact-2",
                            "statement": "读过事务文档",
                            "evidence_status": "self_reported",
                            "origin": "memory_selected",
                        },
                    ],
                },
                ensure_ascii=False,
            )
        )
    )


def payload(actions=0, relation="direct_practice_claim"):
    snap = snapshot()
    requirements = []
    for index, line in enumerate(snap.request.job.text.splitlines()):
        start = snap.request.job.text.index(line)
        requirements.append(
            {
                "requirement_id": f"r{index}",
                "normalized_text": line,
                "category": "skill",
                "priority": "unspecified" if index == 0 else "preferred",
                "extraction_status": "extracted",
                "job_evidence": {
                    "evidence_id": f"j{index}",
                    "snapshot_digest": snap.snapshot_digest,
                    "quote": line,
                    "char_start": start,
                    "char_end": start + len(line),
                    "line_start": index + 1,
                    "line_end": index + 1,
                },
            }
        )
    review = RequirementReview.model_validate_json(
        json.dumps(
            {
                "snapshot_digest": snap.snapshot_digest,
                "revision": 1,
                "extraction_outcome": "complete",
                "coverage_note": "已处理两行要求",
                "requirements": requirements,
            }
        )
    )
    review_data = review.model_dump(mode="json")
    review_data["confirmed_digest"] = review_digest(review)
    result = {
        "snapshot": snap.model_dump(mode="json"),
        "review": review_data,
        "personal_evidence": [
            {"evidence_id": "p0", "fact_id": "fact-1", "snapshot_digest": snap.snapshot_digest},
            {"evidence_id": "p1", "fact_id": "fact-2", "snapshot_digest": snap.snapshot_digest},
        ],
        "assessments": [
            {
                "assessment_id": f"a{i}",
                "requirement_id": f"r{i}",
                "relation": relation if i == 0 else "learning_or_exposure_only",
                "support_level": "self_reported",
                "personal_evidence_ids": [f"p{i}"],
                "explanation": "有实现服务的自述" if i == 0 else "只有阅读记录，实践未知",
            }
            for i in range(2)
        ],
        "headline": "逐项材料诊断",
        "actions": [],
        "no_actions_reason": "本次没有额外可建议的行动",
    }
    if actions:
        result["no_actions_reason"] = None
        result["actions"] = [
            {
                "action_id": f"action-{i}",
                "title": f"整理第 {i + 1} 项材料",
                "action_type": "collect_personal_evidence",
                "target_requirement_ids": [f"r{i}"],
                "basis_evidence_ids": [f"p{i}"],
                "why_now": "需要区分自述和可展示材料",
                "action": (
                    "整理已有服务的测试与设计记录"
                    if i == 0
                    else "补充事务实践记录；如尚未实践则保持未知"
                ),
                "completion_evidence": "一份对应实践的说明与真实测试记录",
                "priority": "high",
            }
            for i in range(actions)
        ]
    return result


def decode(value):
    return DiagnosticReport.model_validate_json(json.dumps(value, ensure_ascii=False))


def resign_review(value):
    value["review"]["confirmed_digest"] = None
    review = RequirementReview.model_validate_json(json.dumps(value["review"]))
    value["review"]["confirmed_digest"] = review_digest(review)


@pytest.mark.parametrize("count", [0, 1, 2])
def test_complete_does_not_require_three_actions(count):
    report = decode(payload(count))
    assert report.outcome == "complete"
    assert len(report.actions) == count
    assert report.coverage == {"accepted": 2, "assessed": 2, "unassessed": 0}
    assert report.findings[1]["position"] == "learning_only"
    assert DiagnosticReport.model_validate_json(report.model_dump_json()) == report


def test_fully_supported_materials_with_no_gap_and_no_action_are_complete():
    value = payload()
    value["assessments"][1]["relation"] = "direct_practice_claim"
    value["assessments"][1]["explanation"] = "补充的实践自述"
    assert decode(value).outcome == "complete"


@pytest.mark.parametrize(
    "relation,support,refs",
    [
        ("no_relevant_fact", "absent", []),
        ("conflicting_facts", "conflicting", ["p0", "p1"]),
        ("unclear_user_claim", "insufficient", ["p0"]),
    ],
)
def test_unknown_or_conflict_is_an_assessment_not_execution_failure(relation, support, refs):
    value = payload()
    value["assessments"][0].update(
        relation=relation,
        support_level=support,
        personal_evidence_ids=refs,
        unknowns=["需要补充说明"],
    )
    report = decode(value)
    assert report.outcome == "complete"
    assert report.findings[0]["position"] in {"evidence_gap", "evidence_conflict"}


@pytest.mark.parametrize("assessed,expected", [(0, "blocked"), (1, "partial"), (2, "complete")])
def test_outcome_tracks_usable_coverage_only(assessed, expected):
    value = payload()
    value["assessments"] = value["assessments"][:assessed]
    value["limitations"] = ["未完成所有要求评估"] if assessed < 2 else []
    report = decode(value)
    assert report.outcome == expected
    assert report.coverage["unassessed"] == 2 - assessed


def test_partial_extraction_remains_partial_even_if_all_reviewed_items_assessed():
    value = payload()
    value["review"]["extraction_outcome"] = "partial"
    resign_review(value)
    value["limitations"] = ["部分 JD 文字仍待处理"]
    assert decode(value).outcome == "partial"


def test_ambiguous_requirement_can_be_reviewed_and_completely_assessed():
    value = payload()
    value["review"]["requirements"][0].update(
        extraction_status="ambiguous", unknowns=["熟悉的程度未说明"]
    )
    resign_review(value)
    report = decode(value)
    assert report.outcome == "complete"
    assert report.findings[0]["position"] == "requirement_ambiguous"


def test_blocked_extraction_can_produce_honest_blocked_diagnostic():
    value = payload()
    value["review"].update(extraction_outcome="blocked", requirements=[])
    resign_review(value)
    value.update(assessments=[], limitations=["没有可用的岗位要求，需要补充 JD"])
    assert decode(value).outcome == "blocked"


def test_snapshot_is_frozen_and_detects_tampering_without_exposing_text():
    snap = snapshot()
    assert "\r" not in snap.request.job.text
    assert InputSnapshot.model_validate_json(snap.model_dump_json()) == snap
    with pytest.raises(ValidationError):
        snap.request.facts[0].statement = "silently changed"
    value = snap.model_dump(mode="json")
    value["request"]["facts"][0]["statement"] = "modified-private-fragment"
    with pytest.raises(ValidationError) as error:
        InputSnapshot.model_validate_json(json.dumps(value))
    assert "modified-private-fragment" not in str(error.value)


@pytest.mark.parametrize(
    "mutation",
    [
        "quote",
        "offset",
        "line",
        "cross_snapshot",
        "missing_fact",
        "duplicate_fact",
        "duplicate_requirement",
        "duplicate_assessment",
        "duplicate_evidence",
        "unconfirmed",
        "stale_review",
        "review_snapshot",
        "foreign_requirement",
        "job_as_personal",
        "absent_with_fact",
        "conflict_one_fact",
        "promoted_insufficient",
        "empty_reason",
        "fake_outcome",
        "fake_coverage",
        "fake_finding",
        "technical_evidence",
    ],
)
def test_rejects_contract_corruption(mutation):
    value = payload()
    evidence = value["review"]["requirements"][0]["job_evidence"]
    assessment = value["assessments"][0]
    if mutation == "quote":
        evidence["quote"] = "invented quote"
    elif mutation == "offset":
        evidence["char_end"] += 1
    elif mutation == "line":
        evidence["line_start"] = 2
    elif mutation == "cross_snapshot":
        value["personal_evidence"][0]["snapshot_digest"] = "0" * 64
    elif mutation == "missing_fact":
        value["personal_evidence"][0]["fact_id"] = "missing"
    elif mutation == "duplicate_fact":
        value["personal_evidence"][1]["fact_id"] = "fact-1"
    elif mutation == "duplicate_requirement":
        value["review"]["requirements"][1]["requirement_id"] = "r0"
    elif mutation == "duplicate_assessment":
        value["assessments"].append(copy.deepcopy(assessment))
    elif mutation == "duplicate_evidence":
        value["personal_evidence"][0]["evidence_id"] = "j0"
    elif mutation == "unconfirmed":
        value["review"]["confirmed_digest"] = None
    elif mutation == "stale_review":
        value["review"]["revision"] += 1
    elif mutation == "review_snapshot":
        value["review"]["snapshot_digest"] = "0" * 64
    elif mutation == "foreign_requirement":
        assessment["requirement_id"] = "foreign"
    elif mutation == "job_as_personal":
        assessment["personal_evidence_ids"] = ["j0"]
    elif mutation == "absent_with_fact":
        assessment.update(relation="no_relevant_fact", support_level="absent", unknowns=["未知"])
    elif mutation == "conflict_one_fact":
        assessment.update(
            relation="conflicting_facts", support_level="conflicting", unknowns=["未知"]
        )
    elif mutation == "promoted_insufficient":
        data = value["snapshot"]["request"]
        data["facts"][0]["evidence_status"] = "insufficient"
        snap = freeze_input(DiagnosticInput.model_validate_json(json.dumps(data)))
        value["snapshot"] = snap.model_dump(mode="json")
        value["review"]["snapshot_digest"] = snap.snapshot_digest
        for req in value["review"]["requirements"]:
            req["job_evidence"]["snapshot_digest"] = snap.snapshot_digest
        for ref in value["personal_evidence"]:
            ref["snapshot_digest"] = snap.snapshot_digest
    elif mutation == "empty_reason":
        value["no_actions_reason"] = None
    elif mutation == "fake_outcome":
        value["outcome"] = "blocked"
    elif mutation == "fake_coverage":
        value["coverage"] = {"accepted": 0, "assessed": 0, "unassessed": 0}
    elif mutation == "fake_finding":
        value["findings"] = []
    elif mutation == "technical_evidence":
        value["personal_evidence"][0]["type"] = "technical_source"
    if mutation in {"quote", "offset", "line", "review_snapshot", "promoted_insufficient"}:
        resign_review(value)
    with pytest.raises(ValidationError):
        decode(value)


@pytest.mark.parametrize(
    "mutation",
    ["unknown_basis", "unrelated_basis", "no_basis", "duplicate", "unassessed", "no_completion"],
)
def test_action_needs_its_own_requirement_and_evidence(mutation):
    value = payload(1)
    action = value["actions"][0]
    if mutation == "unknown_basis":
        action["basis_evidence_ids"] = ["missing"]
    elif mutation == "unrelated_basis":
        action["basis_evidence_ids"] = ["p1"]
    elif mutation == "no_basis":
        action["basis_evidence_ids"] = []
    elif mutation == "duplicate":
        value["actions"].append(copy.deepcopy(action))
    elif mutation == "unassessed":
        value["assessments"] = value["assessments"][1:]
        value["limitations"] = ["第一项尚未评估"]
    elif mutation == "no_completion":
        action.pop("completion_evidence")
    with pytest.raises(ValidationError):
        decode(value)


def test_exclusion_requires_reason_and_is_not_assessed():
    value = payload()
    value["review"]["requirements"][1].update(decision="excluded", exclusion_reason="误抽取项")
    resign_review(value)
    with pytest.raises(ValidationError, match="assessment_requirement_unavailable"):
        decode(value)
    value["assessments"] = value["assessments"][:1]
    assert decode(value).outcome == "complete"


def test_new_snapshot_invalidates_old_review_and_keeps_old_report_unchanged():
    value = payload()
    historical = decode(value)
    request = value["snapshot"]["request"]
    request["facts"][0]["statement"] = "新增合成实践记录"
    value["snapshot"] = freeze_input(
        DiagnosticInput.model_validate_json(json.dumps(request))
    ).model_dump(mode="json")
    with pytest.raises(ValidationError, match="review_snapshot_mismatch"):
        decode(value)
    assert historical.snapshot.request.facts[0].statement == "实现过 Python 服务"
