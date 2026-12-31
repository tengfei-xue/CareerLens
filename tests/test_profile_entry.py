"""Deterministic profile-entry cleaning and structured-field normalization."""

import pytest
from cr_core.profile_entry import (
    clean_description,
    decode_description,
    normalize_entry,
    normalize_profile_content,
)


def test_decode_description_merges_hard_line_breaks_and_moves_stack_lines():
    text = (
        "负责后端服务开发，\n使用 FastAPI 与 PostgreSQL\nSpring Cloud MySQL Redis\n- 完成接口联调\n"
    )
    decoded = decode_description(text)
    assert decoded["merged"] >= 1
    assert "Redis" in decoded["tags"] and "Spring Cloud" in decoded["tags"]
    assert all("Spring Cloud" not in line for line in decoded["body"])
    assert "FastAPI" in decoded["summary"]
    assert decoded["body"] == ["完成接口联调"]
    assert decoded["format"] == "structured"


def test_clean_description_keeps_text_and_strips_stack_line():
    text = "负责服务开发\nSpring Boot MySQL\n- 完成交付"
    cleaned = clean_description(text, "work")
    assert "Spring Boot" in cleaned["stack"]
    assert "Spring Boot" not in cleaned["description"].split("\n", 1)[-1]
    assert "完成交付" in cleaned["description"]
    assert cleaned["stack"]


def test_normalize_entry_decodes_legacy_description_into_structured_fields():
    entry = {
        "id": "1",
        "title": "后端工程师",
        "organization": "某公司",
        "period": "2024-2026",
        "description": "职责概述：负责服务开发\n标签：Python、Redis\n- 完成交付",
    }
    normalized = normalize_entry(entry, "work")
    assert normalized["format"] == "structured"
    assert normalized["summary"] == "负责服务开发"
    assert normalized["tags"] == ["Python", "Redis"]
    assert normalized["description"] == "完成交付"


def test_normalize_entry_accepts_explicit_structured_fields():
    entry = {
        "id": "1",
        "title": "后端工程师",
        "organization": "某公司",
        "period": "2024-2026",
        "description": "- 完成交付",
        "format": "bullets",
        "summary": "负责服务开发",
        "tags": ["Python"],
        "degree": "",
        "link": "https://example.invalid/x",
    }
    normalized = normalize_entry(entry, "work")
    assert normalized["format"] == "bullets"
    assert normalized["summary"] == "负责服务开发"
    assert normalized["description"] == "- 完成交付"


def test_normalize_entry_strips_legacy_headers_even_when_structured_fields_exist():
    entry = {
        "id": "1",
        "title": "后端工程师",
        "organization": "某公司",
        "period": "2024-2026",
        "description": "标签：orasap.cn\n职责描述：负责接口治理\n核心工作内容\n- 完成交付",
        "format": "structured",
        "summary": "负责接口治理",
        "tags": [],
    }
    normalized = normalize_entry(entry, "work")
    assert normalized["summary"] == "负责接口治理"
    assert normalized["tags"] == ["orasap.cn"]
    assert normalized["description"] == "完成交付"
    assert "职责描述" not in normalized["description"]


def test_normalize_profile_content_only_touches_present_sections():
    content = {
        "basics": {"summary": "概述"},
        "work": [{"id": "1", "title": "t", "description": "正文"}],
    }
    normalized = normalize_profile_content(content)
    assert normalized["basics"] == content["basics"]
    assert "projects" not in normalized and "learning" not in normalized
    assert normalized["work"][0]["description"] == "正文"


def test_normalize_entry_rejects_invalid_format_and_tags_in_strict_mode():
    with pytest.raises(ValueError, match="format"):
        normalize_entry({"id": "1", "title": "t", "description": "x", "format": "unknown"}, "work")
    with pytest.raises(ValueError, match="tags"):
        normalize_entry({"id": "1", "title": "t", "description": "x", "tags": ["a" * 40]}, "work")
