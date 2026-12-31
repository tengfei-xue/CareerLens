"""Report reads never expose preparation citation ids outside verified claims."""

from uuid import uuid4

from cr_core.research.report import _reconcile_preparation_citations


def test_preparation_citations_keep_only_verified_claim_chunks():
    claim_id, chunk_id, dangling = str(uuid4()), str(uuid4()), str(uuid4())
    report = {
        "body_json": {
            "claims": [
                {
                    "id": claim_id,
                    "type": "fact",
                    "review_status": "verified",
                    "text": "quote",
                    "citation_ids": [chunk_id],
                }
            ],
            "preparation": {
                "sections": [
                    {
                        "kind": "gap_report",
                        "items": [
                            {
                                "requirement_line": 1,
                                "citation_ids": [chunk_id, dangling],
                                "material_status": "model_referenced",
                            },
                            {
                                "requirement_line": 2,
                                "citation_ids": [dangling],
                                "material_status": "model_referenced",
                            },
                        ],
                    }
                ],
                "focus_points": [
                    {
                        "short_title": "保留",
                        "citation_ids": [chunk_id],
                        "material_status": "model_referenced",
                    },
                    {
                        "short_title": "悬空",
                        "citation_ids": [dangling],
                        "material_status": "model_referenced",
                    },
                ],
            },
        },
        "citations": [{"claim_id": claim_id, "chunk_id": chunk_id}],
    }

    cleaned = _reconcile_preparation_citations(report)

    preparation = cleaned["body_json"]["preparation"]
    items = preparation["sections"][0]["items"]
    assert items[0]["citation_ids"] == [chunk_id]
    assert items[0]["material_status"] == "model_referenced"
    assert items[1]["citation_ids"] == []
    assert items[1]["material_status"] == "not_found"
    assert preparation["focus_points"][0]["citation_ids"] == [chunk_id]
    assert preparation["focus_points"][1]["citation_ids"] == []
    assert preparation["focus_points"][1]["material_status"] == "not_found"
    # The stored report is never rewritten by the read path.
    assert report["body_json"]["preparation"]["focus_points"][1]["citation_ids"] == [dangling]


def test_preparation_without_verified_claims_drops_every_citation():
    report = {
        "body_json": {
            "claims": [],
            "preparation": {
                "focus_points": [
                    {
                        "short_title": "悬空",
                        "citation_ids": [str(uuid4())],
                        "material_status": "model_referenced",
                    }
                ]
            },
        },
        "citations": [],
    }

    cleaned = _reconcile_preparation_citations(report)

    point = cleaned["body_json"]["preparation"]["focus_points"][0]
    assert point["citation_ids"] == []
    assert point["material_status"] == "not_found"
