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

from cr_core.profile_entry import clean_description, decode_description

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_TEXT_CHARS = 60000
MAX_PAGES = 20
MAX_BLOCKS = 60
Format = Literal["pdf", "txt", "md"]


class ResumeImportError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


# Section kinds are inferred from whatever wording the resume uses; headings are never
# matched against a fixed list. Unknown sections stay separate instead of being merged.
_SECTION_SIGNALS = (
    (
        "learning",
        ("教育", "学历", "求学", "学校", "大学", "学院", "培训", "进修", "education", "academic"),
    ),
    ("projects", ("项目", "作品", "研发", "project", "portfolio", "research")),
    (
        "work",
        (
            "工作",
            "实习",
            "任职",
            "就职",
            "从业",
            "履历",
            "职业",
            "实践",
            "employment",
            "experience",
            "internship",
        ),
    ),
    (
        "unassigned",
        (
            "技能",
            "能力",
            "掌握",
            "证书",
            "荣誉",
            "获奖",
            "语言",
            "自我评价",
            "个人简介",
            "概况",
            "summary",
            "skills",
            "profile",
            "publications",
            "awards",
            "honors",
            "certifications",
            "languages",
            "interests",
        ),
    ),
)
# A heading never contains these; they only appear in body text.
_BODY_MARKERS = (
    "地址",
    "链接",
    "网址",
    "时间",
    "地点",
    "电话",
    "邮箱",
    "职责",
    "内容",
    "描述",
    "要求",
    "http",
    "description",
    "responsibilit",
    "duties",
    "address",
    "link",
    "url",
    "email",
    "phone",
    "location",
    "requirement",
)
_BULLETS = ("-", "*", "•", "·", "\uf06e", "▪", "●", "○", "◆")
_DESCRIPTION_MARKERS = (
    "项目描述",
    "项目简介",
    "项目介绍",
    "工作内容",
    "工作职责",
    "主要工作",
    "职责",
    "描述",
    "内容",
)
_PERIOD = re.compile(
    r"(?:19|20)\d{2}[./年-]\d{1,2}(?:月)?\s*(?:至|到|[-–—~～])\s*(?:(?:19|20)\d{2}[./年-]\d{1,2}(?:月)?|至今|现在|present|now)",
    re.I,
)
_PERIOD_ONLY = re.compile(rf"^\s*{_PERIOD.pattern}\s*$", re.I)
_YEAR_TOKEN = re.compile(r"(?:19|20)\d{2}")
_ENTRY_PARTS = re.compile(r"\s*[|｜·•]\s*")
# A spaced dash separates company and role, but never a hyphenated name like "某大学-计算机科学".
_DASH_PARTS = re.compile(r"\s+[-–—]\s+")
# Resumes often write a school or employer and its role without spaces around the dash,
# e.g. "河南科技学院-数据科学与大数据技术". Only a header with exactly two dash-free
# CJK halves is treated as a pair; date ranges and "Acme-Java-Engineer" stay untouched.
_CJK_DASH_PAIR = re.compile(r"([\u4e00-\u9fff][^-–—－]*)[-–—－]([^-–—－]*[\u4e00-\u9fff])")
_CJK = re.compile(r"[\u4e00-\u9fff]")
_EDUCATION_SIGNAL = re.compile(
    r"(?:大学|学院|本科|专科|硕士|博士|研究生|学士|学位|university|college|bachelor|ph\.?d)",
    re.I,
)
_ROLE_SIGNAL = re.compile(
    r"(?:工程师|开发|研发|实习|架构师|测试|运维|产品经理|项目经理|设计师|分析师|顾问|专员|主管|经理|"
    r"engineer|developer|intern|architect|analyst|manager|designer|consultant)",
    re.I,
)
# A resume header (name, phone, email, links, gender/age) is never persisted, so it must
# not become a "classify this" task for the reader.
_CONTACT_LINE = re.compile(
    r"(?:^[☎✉📱]|微信|电话|手机|邮箱|e-?mail|@|https?://|www\.|github\.com|linkedin\.com|"
    r"\b1[3-9]\d{9}\b|\+\d{1,3}[\s-]?\d{6,}|男\s*[/·]|女\s*[/·]|性别|年龄|出生)",
    re.I,
)
_NAME_LINE = re.compile(r"^[\u4e00-\u9fff]{2,4}$")
# Latin names only count inside the header block at the top of the document, where a
# two-word capitalised line cannot be a job title.
_LATIN_NAME_LINE = re.compile(r"^[A-Z][A-Za-z.'-]*(?:\s+[A-Z][A-Za-z.'-]*){1,2}$")
_SKILLS_SIGNALS = (
    "技能",
    "能力",
    "掌握",
    "证书",
    "荣誉",
    "获奖",
    "语言",
    "自我评价",
    "个人简介",
    "概况",
    "summary",
    "skills",
    "profile",
    "publications",
    "awards",
    "honors",
    "certifications",
    "languages",
    "interests",
)


def _heading_text(line: str) -> str:
    value = line.strip(" #*_-：:\t")
    value = re.sub(r"^(?:\d{1,2}|[一二三四五六七八九十]+)\s*[./、)）:：-]+\s*", "", value)
    return re.sub(r"\s+", " ", value)


def _heading_kind(line: str) -> str | None:
    """Classify a heading by its own wording; unrecognized wording is not a heading."""
    value = _heading_text(line)
    if not value or len(value) > 24 or len(value.split()) > 4:
        return None
    folded = value.casefold()
    if any(ch in value for ch in "。！？；，、") or any(
        marker in folded for marker in _BODY_MARKERS
    ):
        return None
    for kind, signals in _SECTION_SIGNALS:
        if any(signal in folded for signal in signals):
            return kind
    return None


def _is_contact_block(text: str, *, at_start: bool = False) -> bool:
    """True when every line is a name or contact detail, i.e. nothing worth saving."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines or len(lines) > 6:
        return False
    names = 0
    for line in lines:
        if _NAME_LINE.fullmatch(line):
            names += 1
            continue
        if at_start and _LATIN_NAME_LINE.fullmatch(line):
            names += 1
            continue
        if not _CONTACT_LINE.search(line):
            return False
    return names <= 2


def _is_skills_heading(line: str) -> bool:
    folded = _heading_text(line).casefold()
    return bool(folded) and any(signal in folded for signal in _SKILLS_SIGNALS)


def _next_nonblank_index(lines: list[str], index: int) -> int:
    for candidate in range(index + 1, len(lines)):
        if lines[candidate].strip():
            return candidate
    return -1


def _structural_heading(
    line: str, lines: list[str], index: int, *, allow_undated: bool, is_document_start: bool
) -> bool:
    """Any short standalone line that introduces a new entry is a section heading.

    This keeps headings outside the built-in vocabulary from being merged into the
    previous section; the reader can then reassign the group.
    """
    value = line.strip()
    if not 2 <= len(value) <= 12 or not _CJK.search(value):
        return False
    # The first line of a resume is the candidate's name or a contact line, never a section.
    if is_document_start:
        return False
    if any(ch in value for ch in "。！？；，、：:") or any(ch.isdigit() for ch in value):
        return False
    if any(ch in value for ch in "|｜-—·/") or value.startswith(_BULLETS):
        return False
    if any(marker in value.casefold() for marker in _BODY_MARKERS):
        return False
    following = _next_nonblank_index(lines, index)
    if following < 0:
        return False
    next_line = lines[following].strip()
    if len(next_line) <= 160 and _PERIOD.search(next_line):
        return True
    # Past the resume header an undated entry still proves a section title. The header
    # itself is excluded so a name above a contact or stack line is never dropped.
    return allow_undated and _starts_entry(next_line, lines, following)


def _resume_section(
    line: str,
    lines: list[str],
    index: int,
    *,
    allow_undated: bool = False,
    is_document_start: bool = False,
) -> tuple[str, str] | None:
    heading, *content = re.split(r"[:：]", line, maxsplit=1)
    kind = _heading_kind(heading)
    if kind is not None:
        return kind, content[0].strip() if content else ""
    kind = _heading_kind(line)
    if kind is not None:
        return kind, ""
    return (
        ("unassigned", "")
        if _structural_heading(
            line,
            lines,
            index,
            allow_undated=allow_undated,
            is_document_start=is_document_start,
        )
        else None
    )


def _next_nonblank(lines: list[str], index: int) -> str:
    for candidate in lines[index + 1 :]:
        if candidate.strip():
            return candidate.strip()
    return ""


def _title_like(line: str) -> bool:
    return (
        0 < len(line) <= 60
        and bool(_CJK.search(line))
        and ":" not in line
        and "：" not in line
        and not line.endswith(("。", "！", "？", ".", "!", "?"))
        and not line.startswith(_BULLETS)
    )


def _label_like(line: str) -> bool:
    """A short label that can own a period printed on the following line (CJK or Latin)."""
    value = line.strip()
    return (
        0 < len(value) <= 80
        and ":" not in value
        and "：" not in value
        and "@" not in value
        and "http" not in value.casefold()
        and not value.endswith(("。", "！", "？", ".", "!", "?"))
        and not value.startswith(_BULLETS)
    )


def _tech_stack_like(line: str) -> bool:
    """A CJK-free line of tool names (e.g. "Spring Cloud MySQL RabbitMQ")."""
    value = line.strip()
    if not 0 < len(value) <= 120 or _CJK.search(value):
        return False
    # A sentence ends a clause; a stack line is a list of bare tool names.
    if any(ch in value for ch in ".,;:!?。，；：！？"):
        return False
    tokens = [token for token in re.split(r"[\s/+,&]+", value) if token]
    if not tokens:
        return False
    named = sum(1 for token in tokens if token[0].isupper() or token[0].isdigit())
    return named >= max(1, len(tokens) // 2) and bool(re.search(r"[A-Za-z]", value))


def _starts_entry(line: str, lines: list[str], index: int) -> bool:
    """An entry starts at a dated line, or a title followed by a stack/description line."""
    if len(line) <= 160 and _PERIOD.search(line):
        return True
    following = _next_nonblank(lines, index)
    if not following:
        return False
    if _title_like(line):
        return _tech_stack_like(following) or any(
            marker in following for marker in _DESCRIPTION_MARKERS
        )
    # Latin resumes title an entry with a few capitalized words; the stack line under it
    # is what distinguishes it from a sentence.
    value = line.strip()
    return (
        0 < len(value) <= 60
        and len(value.split()) <= 8
        and not _CJK.search(value)
        and "@" not in value
        and "|" not in value
        and not re.search(r"\d{3,}", value)
        and ":" not in value
        and not value.endswith((".", "!", "?"))
        and not value.startswith(_BULLETS)
        and _tech_stack_like(following)
    )


def _infer_kind(text: str) -> str | None:
    """For resumes without headings, infer a section from the entry's own content."""
    if _EDUCATION_SIGNAL.search(text):
        return "learning"
    if any(marker in text for marker in ("项目描述", "项目访问地址", "项目地址", "项目简介")):
        return "projects"
    if any(marker in text for marker in ("工作职责", "工作内容")):
        return "work"
    if _PERIOD.search(text) and _ROLE_SIGNAL.search(text):
        return "work"
    return None


def _infer_target(blocks: list[dict]) -> str:
    """Fill an empty target from the most recent work entry's title.

    The reader asked for the system to do what it can; a role the resume itself states
    is a better default than an empty field that forces manual typing.
    """
    for block in reversed(blocks):
        if block["section"] != "work":
            continue
        title = block["title"].strip()
        if not 2 <= len(title) <= 160:
            continue
        if _ROLE_SIGNAL.search(title) or _CJK.search(title):
            return title
    return ""


def _needs_review(block: dict) -> bool:
    """Only entries the parser could not place or name need the reader's decision."""
    if block["section"] == "unassigned":
        return True
    title = block["title"].strip()
    return not title or title == "待核对内容"


def structure_resume(text: str, digest: str, *, pages: int = 1, blank_pages: int = 0) -> dict:
    text = unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))
    text = "".join(
        # PDF font maps can emit isolated surrogate code units that cannot be encoded as UTF-8.
        c
        for c in text
        if c in "\n\t" or unicodedata.category(c) not in {"Cc", "Cf", "Cs", "Co"}
    ).strip()
    if not text or not any(c.isalnum() for c in text):
        raise ResumeImportError("resume_no_text")
    if len(text) > MAX_TEXT_CHARS:
        raise ResumeImportError("resume_text_too_long")
    blocks: list[dict] = []
    current: list[str] = []
    kind = "unassigned"
    entry_kind = kind
    skills_section = False
    basics = {"city": "", "target": "", "summary": ""}

    def flush():
        if not current:
            return
        # Split at line boundaries where possible; every input character is kept in a block.
        body = "\n".join(current).strip()
        current.clear()
        if not body:
            return
        if skills_section:
            # A skills/self-assessment section is the user's own summary, so it fills the
            # summary field instead of becoming another block to classify by hand.
            merged = "\n\n".join(part for part in (basics["summary"], body) if part)
            basics["summary"] = merged[:1200]
            return
        if entry_kind == "unassigned" and _is_contact_block(body, at_start=not blocks):
            # Name, phone, email and links are not profile content; dropping them here
            # keeps the reader from having to exclude them one by one.
            return
        while body:
            end = len(body) if len(body) <= 2400 else body.rfind("\n", 0, 2401)
            if end <= 0:
                end = min(len(body), 2400)
            part, body = body[:end].strip(), body[end:].strip()
            if not part:
                continue
            first_line = part.splitlines()[0].lstrip("".join(_BULLETS) + " \t")
            parts = _ENTRY_PARTS.split(first_line)
            # Drop the period before splitting on dashes, otherwise the date range's own
            # dashes ("2026.06 - 2026.09") look like company/role separators.
            header_for_parts = first_line
            header_period = _PERIOD.search(header_for_parts)
            if header_period:
                header_for_parts = (
                    header_for_parts[: header_period.start()]
                    + " "
                    + header_for_parts[header_period.end() :]
                ).strip()
            dash_parts = _DASH_PARTS.split(header_for_parts)
            dash_pair = False
            if (
                len(parts) == 1
                and len(dash_parts) == 2
                and entry_kind in {"work", "learning", "projects"}
                and _ROLE_SIGNAL.search(dash_parts[1])
            ):
                parts = dash_parts
                dash_pair = True
            cjk_pair: tuple[str, str] | None = None
            if len(parts) == 1 and not dash_pair and entry_kind in {"work", "learning"}:
                pair = _CJK_DASH_PAIR.fullmatch(header_for_parts.strip())
                if pair is not None:
                    left = pair.group(1).strip()
                    right = re.sub(r"\s+", " ", pair.group(2)).strip()
                    if entry_kind == "learning" and _EDUCATION_SIGNAL.search(left):
                        cjk_pair = (left, right)
                    elif entry_kind == "work" and _ROLE_SIGNAL.search(right):
                        cjk_pair = (left, right)
            period = _PERIOD.search(part)
            title = first_line
            organization = ""
            if cjk_pair is not None:
                organization, title = cjk_pair[0][:160], cjk_pair[1][:160]
            elif (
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
            elif (
                entry_kind == "work"
                and len(parts) == 2
                and dash_pair
                and not _PERIOD.search(parts[0])
                and not _YEAR_TOKEN.search(parts[0])
            ):
                organization = parts[0][:160]
                title = parts[1][:160]
            elif len(title) > 160:
                title = "待核对内容"
            if period and entry_kind in {"work", "learning", "projects"}:
                # The period has its own field; keep it out of the title so the reader
                # does not edit the same text twice.
                without_period = title.replace(period.group(0), "").strip(" -–—|｜·")
                if without_period:
                    title = without_period[:160]
            description = part
            if entry_kind in {"work", "learning", "projects"} and organization:
                # The header line's title, organization and period already have their own
                # fields. Keeping the raw line in the body repeats it on the profile page.
                _, _, rest = part.partition("\n")
                if rest.strip():
                    description = rest.strip()
            cleaned = clean_description(description, entry_kind)
            decoded = decode_description(cleaned["description"])
            blocks.append(
                {
                    "id": str(uuid5(NAMESPACE_URL, f"resume:{digest}:{len(blocks)}:{part}")),
                    "section": entry_kind,
                    "title": title,
                    "organization": organization,
                    "period": period.group(0)[:80] if period else "",
                    "description": cleaned["description"],
                    "format": decoded["format"],
                    "summary": decoded["summary"],
                    "tags": decoded["tags"],
                    "degree": decoded["degree"],
                    "link": decoded["link"],
                }
            )
            if len(blocks) > MAX_BLOCKS:
                raise ResumeImportError("resume_too_many_sections")

    lines = text.splitlines()
    first_content = next((candidate for candidate, value in enumerate(lines) if value.strip()), -1)
    for index, line in enumerate(lines):
        line = line.strip()
        matched_section = _resume_section(
            line,
            lines,
            index,
            allow_undated=bool(current) or bool(blocks),
            is_document_start=index == first_content,
        )
        if matched_section:
            flush()
            kind, inline = matched_section
            entry_kind = kind
            skills_section = _is_skills_heading(line)
            if inline:
                current.append(inline)
            continue
        basics_line = False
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
                # The value now lives in its own field; keeping the label line as an
                # entry would ask the reader to classify the same text twice.
                basics_line = True
        if basics_line:
            continue
        if not line:
            # A blank line keeps paragraph flow inside an entry; a new entry is detected
            # by its own heading or dated/titled first line, not by spacing.
            if current and current[-1]:
                current.append("")
            continue
        dated_header = len(line) <= 160 and _PERIOD.search(line)
        # A period printed on its own line belongs to the title above it, not to a new entry.
        if (
            dated_header
            and current
            and _PERIOD_ONLY.match(line)
            and not any(_PERIOD.search(item) for item in current)
            and _label_like(current[0])
        ):
            current.append(line)
            continue
        if dated_header and current:
            flush()
        elif current and _starts_entry(line, lines, index):
            flush()
        if not current:
            entry_kind = (
                "learning"
                if dated_header and kind == "unassigned" and _EDUCATION_SIGNAL.search(line)
                else kind
            )
            if entry_kind == "unassigned":
                entry_kind = _infer_kind(line) or entry_kind
        current.append(line)
    flush()
    if not basics["target"]:
        basics["target"] = _infer_target(blocks)
    return {
        "schema_version": "resume-preview-v1",
        "sha256": digest,
        "page_count": pages,
        "text": text,
        "basics": basics,
        "entries": blocks,
        "warnings": (["pages_without_text"] if blank_pages else [])
        + (["review_required"] if any(_needs_review(block) for block in blocks) else []),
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
