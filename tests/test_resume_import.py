"""Synthetic resumes only; parsing never writes files or calls external services."""

import hashlib
import io
import re

import pytest
from cr_core.resume_import import (
    MAX_FILE_BYTES,
    ResumeImportError,
    _extract,
    parse_resume,
    structure_resume,
)
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

TEXT = """求职意向：Python 后端工程师
所在城市：杭州

## 工作经历
2022.06 - 2024.03 示例科技 后端工程师
维护 Python 服务和 PostgreSQL 数据库。

## 项目经历
个人任务系统
使用 FastAPI 与 Redis 实现任务队列。

## 教育经历
计算机科学 本科
学习算法与数据结构。

## 专业技能
Python, SQL, Docker
"""


def pdf_bytes(*, blank=False, encrypted=False):
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    if not blank:
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})}
        )
        content = DecodedStreamObject()
        content.set_data(
            b"BT /F1 12 Tf 40 700 Td (Objective: Backend Engineer) Tj 0 -20 Td (Work Experience) Tj 0 -20 Td (Built Python services) Tj ET"
        )
        page[NameObject("/Contents")] = writer._add_object(content)
    if encrypted:
        writer.encrypt("synthetic-password")
    stream = io.BytesIO()
    writer.write(stream)
    return stream.getvalue()


def test_text_preview_fills_skills_into_summary_without_pending_classification():
    raw = TEXT.encode()
    result = parse_resume(raw, "md")
    assert result["sha256"] == hashlib.sha256(raw).hexdigest()
    assert result["basics"] == {
        "city": "杭州",
        "target": "Python 后端工程师",
        "summary": "Python, SQL, Docker",
    }
    assert [e["section"] for e in result["entries"]] == ["work", "projects", "learning"]
    assert result["entries"][0]["period"] == "2022.06 - 2024.03"
    assert result["entries"] == parse_resume(raw, "md")["entries"]
    assert all(not e["organization"] for e in result["entries"])
    assert result["warnings"] == []


def test_resume_splits_cjk_school_and_major_without_spaced_dash():
    text = """张伟
电话 13800000000 邮箱 zhangwei@example.com
求职意向：Java 后端开发工程师
教育经历
河南科技学院-数据科学与大数据技术 2018.09-2022.06 本科
工作经历
某科技有限公司-高级 Java 工程师 2022.07-2025.06
负责订单系统重构。
"""
    result = structure_resume(text, "a" * 64)
    education, work = result["entries"]
    assert education["section"] == "learning"
    assert education["organization"] == "河南科技学院"
    assert education["title"] == "数据科学与大数据技术 本科"
    assert education["period"] == "2018.09-2022.06"
    assert work["organization"] == "某科技有限公司"
    assert work["title"] == "高级 Java 工程师"
    assert result["basics"]["city"] == ""
    assert result["warnings"] == []


def test_resume_does_not_repeat_structured_header_inside_description():
    text = """教育经历
河南科技学院-数据科学与大数据技术 2018.09-2022.06 本科
主修数据库系统。
工作经历
示例科技有限公司 | 后端开发实习生 | 2025.06 - 2025.09
维护订单服务。
"""
    result = structure_resume(text, "c" * 64)
    education, work = result["entries"]
    assert education["organization"] == "河南科技学院"
    assert education["title"] == "数据科学与大数据技术 本科"
    assert education["description"] == "主修数据库系统。"
    assert work["organization"] == "示例科技有限公司"
    assert work["title"] == "后端开发实习生"
    assert work["description"] == "维护订单服务。"


def test_resume_description_merges_hard_breaks_and_moves_stack_lines():
    text = (
        "工作经历\n"
        "某公司 | 后端工程师 | 2024.01 - 2026.01\n"
        "- 负责订单服务开发\n"
        "- 使用 FastAPI 与 PostgreSQL\n"
        "Spring Cloud MySQL Redis\n"
        "- 完成接口联调\n"
    )
    work = next(
        entry for entry in structure_resume(text, "a" * 64)["entries"] if entry["section"] == "work"
    )
    assert "Redis" in work["tags"] and "Spring Cloud" in work["tags"]
    assert "Spring Cloud" not in work["description"].split("\n", 1)[-1]
    assert work["format"] == "bullets"
    assert "完成接口联调" in work["description"]


def test_resume_keeps_hyphenated_latin_header_and_flags_only_unplaced_entries():
    text = """JANE DOE
WORK EXPERIENCE
Acme-Java-Engineer 2022.01 - 2024.06
Built APIs.
科研经历
缺陷检测系统 2023.03 - 2024.06
负责数据标注。
"""
    result = structure_resume(text, "b" * 64)
    assert [entry["section"] for entry in result["entries"]] == ["work", "unassigned"]
    assert result["entries"][0]["title"] == "Acme-Java-Engineer"
    assert result["entries"][0]["organization"] == ""
    assert result["warnings"] == ["review_required"]


def test_pdf_uses_actual_text_and_rejects_empty_or_protected_documents():
    result = parse_resume(pdf_bytes(), "pdf")
    assert result["page_count"] == 1
    assert "Built Python services" in result["text"]
    assert result["basics"]["target"] == "Backend Engineer"
    for data, code in (
        (pdf_bytes(blank=True), "resume_no_text"),
        (pdf_bytes(encrypted=True), "resume_encrypted"),
        (b"%PDF-1.7\ninvalid", "resume_invalid_pdf"),
    ):
        with pytest.raises(ResumeImportError, match=code):
            parse_resume(data, "pdf")


def test_resume_groups_dated_entries_and_keeps_paragraphs_with_their_entry():
    text = """01 / 求学背景
示例大学 | 计算机科学本科 | 2020.09—2024.06
主修数据结构与计算机网络。

02 / 实习实践
示例科技有限公司 | 测试开发实习生 | 2023.07—2023.10
维护接口自动化用例。

补充了失败重试的监控。
另一家公司 | 开发实习生 | 2024.01—2024.04
维护任务队列。

03 / 代表项目：自动回归工具
使用 Python 生成报告。
"""
    result = structure_resume(text, "a" * 64)
    education, internship, second, project = result["entries"]
    assert education["section"] == "learning"
    assert education["organization"] == "示例大学"
    assert internship["organization"] == "示例科技有限公司"
    assert "失败重试" in internship["description"]
    assert second["section"] == "work"
    assert project["section"] == "projects"
    assert project["title"] == "自动回归工具"


def test_resume_splits_project_entry_with_three_parts():
    text = """## 项目经历
示例项目组 | 自动回归工具 | 2025.06 - 2025.10
使用 Python 生成回归报告。
"""
    (project,) = structure_resume(text, "a" * 64)["entries"]
    assert project["section"] == "projects"
    assert project["organization"] == "示例项目组"
    assert project["title"] == "自动回归工具"
    assert "2025.06" in project["period"]
    assert "2025.10" in project["period"]


def test_resume_recognizes_education_without_a_section_heading():
    text = "示例大学 | 计算机科学本科 | 2020.09—2024.06\n主修数据结构。"
    (entry,) = structure_resume(text, "a" * 64)["entries"]
    assert entry["section"] == "learning"
    assert entry["organization"] == "示例大学"


def test_resume_reads_period_first_entry_order():
    text = """## 工作经历
2020.03 - 2024.06 | 示例科技有限公司 | Java 后端工程师
负责订单与库存服务拆分。

## 教育背景
2016.09 - 2020.06 | 示例大学 | 计算机科学与技术 本科

## 项目经历
2023.01 - 2023.09 | 订单状态机重构
用 Spring Boot 实现状态机。
"""
    work, education, project = structure_resume(text, "a" * 64)["entries"]
    assert work["section"] == "work"
    assert work["organization"] == "示例科技有限公司"
    assert work["title"] == "Java 后端工程师"
    assert education["section"] == "learning"
    assert education["organization"] == "示例大学"
    assert education["title"] == "计算机科学与技术 本科"
    assert project["section"] == "projects"
    assert project["title"] == "订单状态机重构"


def test_resume_merges_skills_section_into_summary_not_education():
    text = """## 教育经历
示例大学 | 软件工程 | 2018.09 - 2022.06
主修数据库系统。

## 技能补充
Java、Spring Boot、PostgreSQL
"""
    result = structure_resume(text, "a" * 64)
    (education,) = result["entries"]
    assert education["section"] == "learning"
    assert "Java" not in education["description"]
    assert result["basics"]["summary"] == "Java、Spring Boot、PostgreSQL"


def test_resume_recognizes_bare_project_heading():
    text = """实习经验
示例科技 - 后端实习生 2025.06 - 2025.09
维护订单服务。
项目
个人任务系统
使用 FastAPI 与 Redis 实现任务队列。
技能
Python, SQL
"""
    result = structure_resume(text, "b" * 64)
    assert [entry["section"] for entry in result["entries"]] == ["work", "projects"]
    assert result["entries"][0]["organization"] == "示例科技"
    assert result["entries"][0]["title"].startswith("后端实习生")
    assert "个人任务系统" in result["entries"][1]["description"]
    assert "维护订单服务" not in result["entries"][1]["description"]
    assert result["basics"]["summary"] == "Python, SQL"


def test_resume_splits_undated_project_titles_after_completed_entry():
    text = """项目
任务系统 - 独立开发
FastAPI Redis
项目描述：任务队列。
项目访问地址：https://example.test/tasks
仓库镜像 - 独立开发
MySQL RabbitMQ
项目描述：镜像同步。
"""
    result = structure_resume(text, "c" * 64)
    sections = [entry["section"] for entry in result["entries"]]
    assert sections == ["projects", "projects"]
    assert result["entries"][0]["title"] == "任务系统 - 独立开发"
    assert result["entries"][1]["title"] == "仓库镜像 - 独立开发"
    assert "任务队列" in result["entries"][0]["description"]
    assert "镜像同步" in result["entries"][1]["description"]


def test_resume_infers_sections_from_arbitrary_wording():
    text = """履历
示例科技 | 后端工程师 | 2022.01 - 2024.06
负责订单服务。
作品集
任务看板
React Redis
项目描述：可拖拽看板。
证书资质
软件设计师
"""
    result = structure_resume(text, "d" * 64)
    assert [entry["section"] for entry in result["entries"]] == ["work", "projects"]
    assert result["entries"][1]["title"] == "任务看板"
    assert "证书资质" not in result["entries"][1]["description"]
    assert result["basics"]["summary"] == "软件设计师"


def test_resume_keeps_heading_outside_vocabulary_as_own_section():
    text = """工作经历
示例科技 | 后端工程师 | 2022.01 - 2024.06
负责订单服务。
科研经历
缺陷检测系统 2023.03 - 2024.06
负责数据标注与模型评估。
"""
    result = structure_resume(text, "e" * 64)
    assert [entry["section"] for entry in result["entries"]] == ["work", "unassigned"]
    assert result["entries"][1]["title"].startswith("缺陷检测系统")
    assert "负责订单服务" not in result["entries"][1]["description"]
    assert "科研经历" not in result["entries"][1]["description"]


def test_resume_undated_heading_outside_vocabulary_splits_after_first_entry():
    text = """工作经历
示例科技 | 后端工程师 | 2022.01 - 2024.06
负责订单服务。
开源贡献
任务队列库 - 独立维护
FastAPI Redis
项目描述：补齐超时重试。
"""
    result = structure_resume(text, "f" * 64)
    assert [entry["section"] for entry in result["entries"]] == ["work", "unassigned"]
    assert "任务队列库" in result["entries"][1]["description"]
    assert "开源贡献" not in result["entries"][1]["description"]


def test_resume_without_headings_infers_sections_from_dates_and_roles():
    text = """张三
2020.09 - 2024.06 某大学 计算机科学与技术
2024.07 - 至今 某公司 Java 开发
负责订单服务。
"""
    result = structure_resume(text, "1" * 64)
    assert [entry["section"] for entry in result["entries"]] == ["learning", "work"]
    assert "张三" not in result["text"] or all(
        "张三" not in entry["description"] for entry in result["entries"]
    )
    assert "某公司" in result["entries"][1]["description"]
    assert result["basics"]["target"] == "某公司 Java 开发"


def test_resume_does_not_treat_english_description_lines_as_headings():
    text = """ALEX CHEN
Work Experience
Acme | Backend Engineer | 2022.01 - 2024.06
Built APIs.
Project Experience
Task Board
React Redis
Project Description: drag board.
Skills
Java, SQL
"""
    result = structure_resume(text, "2" * 64)
    assert [entry["section"] for entry in result["entries"]] == ["work", "projects"]
    assert "Project Description" in result["entries"][1]["description"]
    assert result["entries"][1]["description"].count("Project Description") == 1
    assert result["basics"]["summary"] == "Java, SQL"
    assert all("ALEX CHEN" not in entry["description"] for entry in result["entries"])


def test_resume_drops_leading_name_line_when_a_dated_entry_follows():
    text = """张三
教育经历
某大学 计算机科学与技术 2020.09 - 2024.06
"""
    result = structure_resume(text, "3" * 64)
    (education,) = result["entries"]
    assert education["section"] == "learning"
    assert "张三" not in education["description"]


def test_resume_reads_english_resume_with_period_on_its_own_line():
    text = """JANE DOE
jane@example.com | +1 555 0100
EXPERIENCE
Globex - Senior Engineer
2021.03 - 2024.08
Led payments.
PROJECTS
Ledger Service
Go Postgres
Built ledger.
EDUCATION
State University
B.S. Computer Science
2015.08 - 2019.05
"""
    result = structure_resume(text, "4" * 64)
    assert [entry["section"] for entry in result["entries"]] == [
        "work",
        "projects",
        "learning",
    ]
    assert result["entries"][0]["period"] == "2021.03 - 2024.08"
    assert "Led payments" in result["entries"][0]["description"]
    assert result["entries"][2]["period"] == "2015.08 - 2019.05"
    assert all("JANE DOE" not in entry["description"] for entry in result["entries"])


def test_pdf_preview_recovers_from_an_inaccurate_startxref_pointer():
    raw = pdf_bytes()
    recovered_input, changed = re.subn(
        rb"(startxref\r?\n)(\d+)", lambda m: m[1] + str(int(m[2]) + 1).encode(), raw
    )
    assert changed == 1
    result = parse_resume(recovered_input, "pdf")
    assert result["sha256"] == hashlib.sha256(recovered_input).hexdigest()
    assert result["basics"]["target"] == "Backend Engineer"
    assert "Built Python services" in result["text"]


def test_resume_preview_preserves_text_around_invalid_font_characters():
    result = structure_resume(
        "\ud83d求职意向：后端工程师\n工作经历\n维护 Python\udcff 服务，支持扩展汉字𠮷。",
        "a" * 64,
    )
    assert result["basics"]["target"] == "后端工程师"
    work = next(entry for entry in result["entries"] if entry["section"] == "work")
    assert work["description"] == "维护 Python 服务，支持扩展汉字𠮷。"
    result["text"].encode("utf-8")


def test_resume_preview_drops_private_use_glyphs_from_pdf_font_maps():
    result = structure_resume(
        "求职意向：后端工程师\n工作经历\n维护\ue000订单服务，熟悉\uf8ff Spring。",
        "b" * 64,
    )
    work = next(entry for entry in result["entries"] if entry["section"] == "work")
    assert work["description"] == "维护订单服务，熟悉 Spring。"
    assert "\ue000" not in result["text"] and "\uf8ff" not in result["text"]


@pytest.mark.parametrize(
    "raw,kind,code",
    [
        (b"", "txt", "resume_empty"),
        (b"\x80\x81\x82", "txt", "resume_encoding"),
        (b"PK\x03\x04data", "md", "resume_unsupported_format"),
        (b"bad\x00text", "txt", "resume_unsupported_format"),
        (b"not pdf", "pdf", "resume_invalid_pdf"),
        (b"a" * (MAX_FILE_BYTES + 1), "txt", "resume_file_too_large"),
        (("long" * 16000).encode(), "md", "resume_text_too_long"),
    ],
    ids=["empty", "encoding", "zip", "binary", "not-pdf", "file-limit", "text-limit"],
)
def test_reject_invalid_inputs_without_echoing_content(raw, kind, code):
    with pytest.raises(ResumeImportError, match=f"^{code}$"):
        parse_resume(raw, kind)


def test_long_entries_are_split_without_losing_text_and_utf16_is_supported():
    value = "项目经历\n" + "可保留内容。" * 900
    result = _extract(value.encode("utf-16"), "txt")
    assert "".join(e["description"] for e in result["entries"]) == "可保留内容。" * 900
    assert all(len(e["description"]) <= 2400 for e in result["entries"])


def test_pdf_page_limit_and_partial_text_warning():
    writer = PdfWriter()
    for _ in range(21):
        writer.add_blank_page(width=100, height=100)
    stream = io.BytesIO()
    writer.write(stream)
    with pytest.raises(ResumeImportError, match="resume_page_limit"):
        parse_resume(stream.getvalue(), "pdf")
    writer = PdfWriter()
    writer.append(io.BytesIO(pdf_bytes()))
    writer.add_blank_page(width=100, height=100)
    stream = io.BytesIO()
    writer.write(stream)
    assert "pages_without_text" in parse_resume(stream.getvalue(), "pdf")["warnings"]


def test_parser_timeout_is_sanitized(monkeypatch):
    import subprocess

    from cr_core import resume_import

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("synthetic", 8, output=b"private")

    monkeypatch.setattr(resume_import.subprocess, "run", timeout)
    with pytest.raises(ResumeImportError, match="^resume_parse_timeout$"):
        parse_resume(b"private", "txt")
