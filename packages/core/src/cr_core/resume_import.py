"""Bounded, local resume preview. File bytes never enter persistence or a model."""

from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
import sys
import unicodedata
from typing import Literal
from uuid import NAMESPACE_URL, uuid5

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_TEXT_CHARS = 60000
MAX_PAGES = 20
MAX_BLOCKS = 60
Format = Literal["pdf", "txt", "md"]


class ResumeImportError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


_HEADINGS = {
    "work": (
        "工作经历",
        "工作经验",
        "实习经历",
        "实习经验",
        "实习实践",
        "职业经历",
        "任职经历",
        "work experience",
        "employment",
        "experience",
    ),
    "projects": (
        "项目经历",
        "项目经验",
        "实践经历",
        "个人项目",
        "代表项目",
        "重点项目",
        "projects",
        "project experience",
        "portfolio",
    ),
    "learning": (
        "教育背景",
        "教育经历",
        "学习经历",
        "培训经历",
        "求学背景",
        "学历背景",
        "education",
        "academic background",
        "training",
    ),
    "unassigned": (
        "专业技能",
        "技能补充",
        "技能清单",
        "技能",
        "个人技能",
        "职业技能",
        "skills",
        "technical skills",
        "自我评价",
        "个人简介",
        "个人概况",
        "summary",
        "profile",
    ),
}
_PERIOD = re.compile(
    r"(?:19|20)\d{2}[./年-]\d{1,2}(?:月)?\s*(?:至|到|[-–—~～])\s*(?:(?:19|20)\d{2}[./年-]\d{1,2}(?:月)?|至今|现在|present|now)",
    re.I,
)
_ENTRY_PARTS = re.compile(r"\s*[|｜·•]\s*")
_EDUCATION_SIGNAL = re.compile(
    r"(?:大学|学院|本科|专科|硕士|博士|研究生|学士|学位|university|college|bachelor|ph\.?d)",
    re.I,
)


def _heading(line: str) -> str:
    value = line.strip(" #*_-：:\t")
    value = re.sub(r"^(?:\d{1,2}|[一二三四五六七八九十]+)\s*[./、)）:：-]+\s*", "", value)
    return re.sub(r"\s+", " ", value).casefold()


def _resume_section(line: str, sections: dict[str, str]) -> tuple[str, str] | None:
    heading, *content = re.split(r"[:：]", line, maxsplit=1)
    kind = sections.get(_heading(heading))
    if kind is not None:
        return kind, content[0].strip() if content else ""
    full_heading = sections.get(_heading(line))
    return (full_heading, "") if full_heading is not None else None


def structure_resume(text: str, digest: str, *, pages: int = 1, blank_pages: int = 0) -> dict:
    text = unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))
    text = "".join(
        # PDF font maps can emit isolated surrogate code units that cannot be encoded as UTF-8.
        c
        for c in text
        if c in "\n\t" or unicodedata.category(c) not in {"Cc", "Cf", "Cs"}
    ).strip()
    if not text or not any(c.isalnum() for c in text):
        raise ResumeImportError("resume_no_text")
    if len(text) > MAX_TEXT_CHARS:
        raise ResumeImportError("resume_text_too_long")
    sections = {label: kind for kind, labels in _HEADINGS.items() for label in labels}
    blocks: list[dict] = []
    current: list[str] = []
    kind = "unassigned"
    entry_kind = kind
    basics = {"city": "", "target": "", "summary": ""}

    def flush():
        if not current:
            return
        # Split at line boundaries where possible; every input character is kept in a block.
        body = "\n".join(current).strip()
        while body:
            end = len(body) if len(body) <= 2400 else body.rfind("\n", 0, 2401)
            if end <= 0:
                end = min(len(body), 2400)
            part, body = body[:end].strip(), body[end:].strip()
            if not part:
                continue
            first_line = part.splitlines()[0].lstrip("-*• ")
            parts = _ENTRY_PARTS.split(first_line)
            period = _PERIOD.search(part)
            title = first_line
            organization = ""
            if (
                entry_kind in {"work", "learning", "projects"}
                and len(parts) == 3
                and _PERIOD.fullmatch(parts[2])
            ):
                organization = parts[0][:160]
                title = parts[1][:160]
            elif (
                entry_kind in {"work", "learning", "projects"}
                and len(parts) == 3
                and _PERIOD.fullmatch(parts[0])
            ):
                organization = parts[1][:160]
                title = parts[2][:160]
            elif (
                entry_kind in {"work", "learning", "projects"}
                and len(parts) == 2
                and _PERIOD.fullmatch(parts[0])
            ):
                title = parts[1][:160]
            elif len(title) > 160:
                title = "待核对内容"
            blocks.append(
                {
                    "id": str(uuid5(NAMESPACE_URL, f"resume:{digest}:{len(blocks)}:{part}")),
                    "section": entry_kind,
                    "title": title,
                    "organization": organization,
                    "period": period.group(0)[:80] if period else "",
                    "description": part,
                }
            )
            if len(blocks) > MAX_BLOCKS:
                raise ResumeImportError("resume_too_many_sections")
        current.clear()

    for line in text.splitlines():
        line = line.strip()
        matched_section = _resume_section(line, sections)
        if matched_section:
            flush()
            kind, inline = matched_section
            entry_kind = kind
            if inline:
                current.append(inline)
            continue
        for field, prefix, limit in (
            ("city", r"(?:所在城市|现居地|现居城市|当前城市|城市|location)", 80),
            (
                "target",
                r"(?:求职意向|意向岗位|期望岗位|期望方向|目标岗位|求职目标|target role|objective)",
                160,
            ),
        ):
            match = re.fullmatch(prefix + r"\s*[:：]\s*(\S.*)", line, re.I)
            if match and not basics[field] and len(match.group(1)) <= limit:
                basics[field] = match.group(1)
        if not line:
            if current and any(_PERIOD.search(item) for item in current[:2]):
                if current[-1]:
                    current.append("")
            else:
                flush()
            continue
        dated_header = len(line) <= 160 and _PERIOD.search(line)
        if dated_header and current:
            flush()
        if not current:
            entry_kind = (
                "learning"
                if dated_header and kind == "unassigned" and _EDUCATION_SIGNAL.search(line)
                else kind
            )
        current.append(line)
    flush()
    return {
        "schema_version": "resume-preview-v1",
        "sha256": digest,
        "page_count": pages,
        "text": text,
        "basics": basics,
        "entries": blocks,
        "warnings": (["pages_without_text"] if blank_pages else []) + ["review_required"],
    }


def _extract(data: bytes, file_format: Format) -> dict:
    if not data:
        raise ResumeImportError("resume_empty")
    if len(data) > MAX_FILE_BYTES:
        raise ResumeImportError("resume_file_too_large")
    digest = hashlib.sha256(data).hexdigest()
    if file_format == "pdf":
        if not data.startswith(b"%PDF-"):
            raise ResumeImportError("resume_invalid_pdf")
        from pypdf import PdfReader, apply_configuration
        from pypdf.errors import PdfReadError

        # This module is called in a disposable process, never changes global API settings.
        apply_configuration(
            maximum_declared_stream_length=4 * 1024 * 1024,
            zlib_maximum_output_length=4 * 1024 * 1024,
            lzw_maximum_output_length=4 * 1024 * 1024,
            run_length_maximum_output_length=4 * 1024 * 1024,
            array_based_stream_maximum_output_length=4 * 1024 * 1024,
            stream_decoding_work_maximum_length=8 * 1024 * 1024,
            stream_parsing_work_maximum_count=100000,
            page_tree_maximum_entries=200,
            page_tree_maximum_page_entries=10000,
            jbig2dec_binary=None,
        )
        try:
            limits = {"root_object_recovery_limit": 100, "xref_stream_maximum_entries": 100000}
            try:
                reader = PdfReader(io.BytesIO(data), strict=True, **limits)
            except PdfReadError:
                # Some exporters write recoverable cross-reference offsets.
                reader = PdfReader(io.BytesIO(data), strict=False, **limits)
            if reader.is_encrypted:
                raise ResumeImportError("resume_encrypted")
            if not 1 <= len(reader.pages) <= MAX_PAGES:
                raise ResumeImportError("resume_page_limit")
            pages = []
            for page in reader.pages:
                content = page.get_contents()
                if content is not None and len(content.get_data()) > 4 * 1024 * 1024:
                    raise ResumeImportError("resume_pdf_too_complex")
                pages.append(page.extract_text() or "")
                if sum(map(len, pages)) > MAX_TEXT_CHARS:
                    raise ResumeImportError("resume_text_too_long")
            return structure_resume(
                "\n\n".join(pages),
                digest,
                pages=len(pages),
                blank_pages=sum(not p.strip() for p in pages),
            )
        except ResumeImportError:
            raise
        except Exception:
            raise ResumeImportError("resume_invalid_pdf") from None
    if file_format not in {"txt", "md"}:
        raise ResumeImportError("resume_unsupported_format")
    try:
        encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        text = data.decode(encoding, errors="strict")
    except UnicodeError:
        raise ResumeImportError("resume_encoding") from None
    if "\x00" in text or data.startswith((b"%PDF-", b"PK\x03\x04", b"MZ")):
        raise ResumeImportError("resume_unsupported_format")
    return structure_resume(text, digest)


def parse_resume(data: bytes, file_format: Format) -> dict:
    """Run untrusted parsing with a killable deadline and no file or network calls."""
    if len(data) > MAX_FILE_BYTES:
        raise ResumeImportError("resume_file_too_large")
    try:
        result = subprocess.run(
            [sys.executable, "-m", "cr_core.resume_import", file_format],
            input=data,
            capture_output=True,
            timeout=8,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
    except subprocess.TimeoutExpired:
        raise ResumeImportError("resume_parse_timeout") from None
    if result.returncode != 0 or len(result.stdout) > 1024 * 1024:
        raise ResumeImportError("resume_parse_failed")
    try:
        preview = json.loads(result.stdout)
    except (ValueError, UnicodeError):
        raise ResumeImportError("resume_parse_failed") from None
    if "error" in preview:
        raise ResumeImportError(preview["error"])
    return preview


if __name__ == "__main__":
    # Do not echo untrusted text or parser tracebacks to logs.
    try:
        output = _extract(sys.stdin.buffer.read(MAX_FILE_BYTES + 1), sys.argv[1])
    except ResumeImportError as exc:
        output = {"error": exc.code}
    except Exception:
        output = {"error": "resume_parse_failed"}
    sys.stdout.buffer.write(json.dumps(output, ensure_ascii=False).encode("utf-8"))
