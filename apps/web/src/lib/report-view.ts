import { createElement } from "react";
import type { ResearchReport } from "./research-api.ts";

type Claim = ResearchReport["body_json"]["claims"][number];
type Citation = ResearchReport["citations"][number];
type LocatorEntry = { label: string; value: string; href?: string };

// Pure presentational component, written without JSX so the repository's
// `node --experimental-strip-types --test` runner can render it directly.
// It performs no data fetching and treats every server string as untrusted text.
export default function ReportView({ report, onOpenEvidence }: {
  report: ResearchReport;
  onOpenEvidence?: (claimId: string) => void;
}) {
  const { adapter, goal, claims, unknowns } = report.body_json;
  const header = createElement("header", { className: "report-header" },
    createElement("p", { className: "report-kicker" },
      createElement("span", { id: "report-heading" }, "报告与引用"),
      createElement("span", null, adapter === "deterministic-copy-v1" ? "原文整理" : "研究报告")),
    createElement("h1", { className: "report-goal" }, goal),
    createElement("p", { className: "report-summary" }, claims.length === 0
      ? "这次研究没有找到可以核验的资料。"
      : `${claims.length} 条结论，每条都附有来源原文。${unknowns.length ? `另有 ${unknowns.length} 项尚未确认。` : ""}`),
    createElement("div", { className: "report-tools" },
      createElement("button", { className: "btn btn-secondary report-export", type: "button", onClick: () => downloadMarkdown(report) }, "下载 Markdown"),
      createElement("button", { className: "btn btn-quiet", type: "button", onClick: () => window.print() }, "打印")));

  const unresolved = unknowns.length > 0
    ? createElement("aside", { className: "unknowns panel", "aria-label": "尚未确认" },
      createElement("h2", { className: "panel-title" }, "尚未确认"),
      createElement("p", { className: "unknowns-lead" }, "以下内容没有找到足够证据。缺少证据不代表结论为否，只是这份报告无法回答。"),
      createElement("ul", null, unknowns.map((item, index) => createElement("li", { key: `${index}-${item}` }, item))))
    : null;

  const empty = claims.length === 0
    ? createElement("p", { className: "notice" }, "没有可核验的资料命中，当前结论未知。")
    : null;

  const outline = claims.length > 3
    ? createElement("nav", { className: "report-outline panel", "aria-label": "结论目录" },
      createElement("h2", { className: "panel-title" }, "结论目录"),
      createElement("ol", null, claims.map((claim, index) => createElement("li", { key: claim.id },
        createElement("a", { href: `#claim-${index + 1}` }, outlineText(claim.text))))))
    : null;

  const summary = createElement("section", { className: "panel report-facts" },
    createElement("h2", { className: "panel-title" }, "报告摘要"),
    createElement("p", { className: "panel-caption" }, "字段直接来自报告对象"),
    createElement("div", { className: "summary-line" }, createElement("span", null, "结论"), createElement("strong", null, `${claims.length} 条`)),
    createElement("div", { className: "summary-line" }, createElement("span", null, "引用"), createElement("strong", null, `${report.citations.length} 条`)),
    createElement("div", { className: "summary-line" }, createElement("span", null, "未确认"), createElement("strong", null, `${unknowns.length} 项`)),
    createElement("div", { className: "summary-line" }, createElement("span", null, "结构版本"), createElement("strong", { className: "tiny" }, report.body_json.schema_version)),
    createElement("div", { className: "summary-line" }, createElement("span", null, "整理方式"), createElement("strong", { className: "tiny" }, adapter)));

  const body = createElement("ol", { className: "claims" }, claims.map((claim, index) =>
    createElement("li", { key: claim.id, id: `claim-${index + 1}` }, claimArticle(claim, index, report.citations, onOpenEvidence))));

  const publication = report.publication
    ? createElement("footer", { className: "report-provenance panel" },
      createElement("h2", { className: "panel-title" }, "发布记录"),
      createElement("dl", { className: "publication-provenance meta-grid" },
        metaRow("发布操作", report.publication.operation_id),
        metaRow("结果摘要", report.publication.result_sha256),
        metaRow("回读摘要", report.publication.readback_sha256)))
    : null;

  return createElement("section", { className: "report-section", "aria-labelledby": "report-heading" },
    createElement("div", { className: "reader-layout" },
      createElement("div", { className: "report-main" }, header, empty, body, publication),
      createElement("aside", { className: "reader-rail" },
        summary,
        outline,
        unresolved,
        createElement("section", { className: "panel" },
          createElement("h2", { className: "panel-title" }, "引用规则"),
          createElement("ul", { className: "rule-list" },
            createElement("li", null, createElement("span", { className: "tag tag-strong" }, "对照"), "每条结论只引用与它绑定、且 chunk 一致的来源片段。"),
            createElement("li", null, createElement("span", { className: "tag tag-strong" }, "定位"), "引用给出文件、行号、固定提交与快照摘要。"),
            createElement("li", null, createElement("span", { className: "tag tag-strong" }, "边界"), "没有证据的部分列在“尚未确认”，不会被写成结论。"))))));
}

export function exportReportMarkdown(report: ResearchReport): string {
  const sections = ["# 研究报告", "", "## 研究目标", "", markdownInline(report.body_json.goal), "", "## 研究结论", ""];
  if (report.publication) {
    sections.push(
      "## Publication provenance", "",
      `- 发布操作：${markdownInline(report.publication.operation_id)}`,
      `- 结果摘要：${markdownInline(report.publication.result_sha256)}`,
      `- 回读摘要：${markdownInline(report.publication.readback_sha256)}`, "",
    );
  }
  if (report.body_json.claims.length === 0) {
    sections.push("当前没有可核验的结论。", "");
  }
  for (const [index, claim] of report.body_json.claims.entries()) {
    sections.push(`### 结论 ${index + 1}（${markdownInline(claim.type)} · ${markdownInline(claim.review_status)}）`, "", markdownInline(claim.text), "");
    const citations = citedBy(claim, report.citations);
    for (const [citationIndex, citation] of citations.entries()) {
      sections.push(`**证据 ${citationIndex + 1}**`, "",
        `- 来源 ID：${markdownInline(citation.source_id)}`,
        `- 来源版本：${markdownInline(citation.source_version_id)}`);
      for (const entry of locatorEntries(citation.locator_json)) {
        if (entry.href) sections.push(`- ${markdownInline(entry.label)}：[${markdownInline(entry.value)}](${entry.href})`);
        else sections.push(`- ${markdownInline(entry.label)}：${markdownInline(entry.value)}`);
      }
      sections.push("", ...markdownText(citation.quote).split("\n").map((line) => `> ${line}`), "");
    }
  }
  if (report.body_json.unknowns.length > 0) {
    sections.push("## 尚未确认", "", ...report.body_json.unknowns.map((item) => `- ${markdownInline(item)}`), "");
  }
  return `${sections.join("\n").trimEnd()}\n`;
}

function downloadMarkdown(report: ResearchReport): void {
  downloadReportMarkdown(report);
}

export function downloadReportMarkdown(
  report: ResearchReport,
  platform: {
    createObjectURL: (blob: Blob) => string;
    clickDownload: (url: string, filename: string) => void;
    revokeObjectURL: (url: string) => void;
  } = {
    createObjectURL: (blob) => URL.createObjectURL(blob),
    clickDownload: (url, filename) => {
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = filename;
      anchor.click();
    },
    revokeObjectURL: (url) => URL.revokeObjectURL(url),
  },
): void {
  const blob = new Blob([exportReportMarkdown(report)], { type: "text/markdown;charset=utf-8" });
  const url = platform.createObjectURL(blob);
  try { platform.clickDownload(url, "research-report.md"); }
  finally { platform.revokeObjectURL(url); }
}

function markdownText(value: string): string {
  return value.replace(/[\\`*_{}\[\]()#+!|<>]/g, "\\$&").replace(/\r\n?/g, "\n");
}

function markdownInline(value: string): string {
  return markdownText(value).replace(/[ \t]*(?:\n[ \t]*)+/g, " ");
}

function claimArticle(claim: Claim, index: number, citations: readonly Citation[], onOpenEvidence?: (claimId: string) => void) {
  const bound = citedBy(claim, citations);
  const heading = createElement("p", { className: "claim-heading" },
    createElement("span", { className: "claim-number" }, `结论 ${index + 1}`),
    createElement("span", null, claimTypeLabel(claim.type)),
    createElement("span", { className: `review review-${claim.review_status}` }, reviewLabel(claim.review_status)));
  const quotes = bound.map((citation) => citationBlock(citation, citation.quote === claim.text));
  const evidenceAction = onOpenEvidence && bound.length
    ? createElement("button", {
      className: "link-action claim-evidence-action",
      type: "button",
      onClick: () => onOpenEvidence(claim.id),
    }, `查看证据（${bound.length}）`)
    : null;
  return createElement("article", { className: "claim" },
    heading,
    createElement("p", { className: claim.type === "fact" && claim.text.includes("\n") ? "claim-text is-excerpt" : "claim-text" }, claim.text),
    evidenceAction,
    quotes);
}

function citationBlock(citation: Citation, sameAsClaim: boolean) {
  const locator = locatorEntries(citation.locator_json);
  const value = (label: string) => locator.find((entry) => entry.label === label);
  const file = value("文件"); const line = value("行"); const commit = value("提交"); const link = value("源码链接");
  const where = createElement("p", { className: "citation-where" },
    createElement("span", { className: "citation-label" }, sameAsClaim ? "原文出处" : "来源原文"),
    file ? createElement("span", null, file.value) : null,
    line ? createElement("span", null, line.value) : null,
    commit ? createElement("span", { className: "citation-commit", title: commit.value }, commit.value) : null,
    link?.href ? createElement("a", { href: link.href, target: "_blank", rel: "noopener noreferrer" }, link.value) : null);
  const details = createElement("details", { className: "citation-details" },
    createElement("summary", null, "完整定位信息"),
    createElement("dl", { className: "meta-grid" },
      metaRow("来源", citation.source_id),
      metaRow("版本", citation.source_version_id),
      ...locator.filter((entry) => entry.label !== "源码链接").map((entry) => metaRow(entry.label, entry.value))),
    createElement("button", {
      className: "link-action citation-copy",
      type: "button",
      onClick: () => { void copyEvidence(citation, locator); },
    }, "复制证据摘要"));
  return createElement("blockquote", { key: `${citation.chunk_id}-${citation.ordinal}` },
    where,
    sameAsClaim ? null : createElement("p", { className: "citation-quote" }, citation.quote),
    details);
}

function outlineText(text: string): string {
  const flat = text
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/<[^>]*>/g, " ")
    .replace(/[#>*_`|-]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  return flat.length > 60 ? `${flat.slice(0, 60)}…` : flat;
}

async function copyEvidence(citation: Citation, locator: readonly LocatorEntry[]): Promise<void> {
  await copyEvidenceSummary(citation, locator);
}

export async function copyEvidenceSummary(
  citation: Citation,
  locator: readonly LocatorEntry[],
  writeText: ((text: string) => Promise<void>) | undefined =
    typeof navigator === "undefined" || !navigator.clipboard?.writeText
      ? undefined
      : navigator.clipboard.writeText.bind(navigator.clipboard),
): Promise<void> {
  if (!writeText) return;
  try { await writeText(formatEvidenceSummary(citation, locator)); } catch { /* clipboard is optional */ }
}

export function formatEvidenceSummary(citation: Citation, locator: readonly LocatorEntry[]): string {
  const source = locator.find((entry) => entry.label === "文件")?.value;
  const commit = locator.find((entry) => entry.label === "提交")?.value;
  const line = locator.find((entry) => entry.label === "行")?.value;
  const link = locator.find((entry) => entry.label === "源码链接")?.href;
  const lines = [`引用：${citation.quote}`, `来源：${source ?? citation.source_id}`];
  if (commit) lines.push(`提交：${commit}`);
  if (line) lines.push(line);
  if (link) lines.push(`源码：${link}`);
  return lines.join("\n");
}

function metaRow(label: string, value: string, href?: string) {
  return createElement("div", { key: label },
    createElement("dt", null, label),
    createElement("dd", null, href
      ? createElement("a", { href, target: "_blank", rel: "noopener noreferrer" }, value)
      : value));
}

// Both the claim binding and its named chunk must match.
function citedBy(claim: Claim, citations: readonly Citation[]): Citation[] {
  return citations.filter((citation) => citation.claim_id === claim.id && claim.citation_ids.includes(citation.chunk_id));
}

/** Evidence bound to one claim, exposed for the evidence drawer and sources page. */
export function evidenceForClaim(report: ResearchReport, claimId: string) {
  const claim = report.body_json.claims.find((item) => item.id === claimId);
  if (!claim) return [];
  return citedBy(claim, report.citations).map((citation) => ({
    citation,
    locator: locatorEntries(citation.locator_json),
    sameAsClaim: citation.quote === claim.text,
  }));
}

export type EvidenceEntry = ReturnType<typeof evidenceForClaim>[number];

function claimTypeLabel(value: string) {
  return value === "unknown" ? "未知" : value === "inference" ? "推断" : "资料事实";
}

function reviewLabel(value: string) {
  return value === "verified" ? "已核验" : value === "unverified" ? "未核验" : "未知";
}

function locatorEntries(value: Record<string, unknown>): LocatorEntry[] {
  const entries: LocatorEntry[] = [];
  const source = isRecord(value.source) ? value.source : null;
  const path = nonEmptyString(source?.path);
  const commit = nonEmptyString(source?.commit_sha);
  if (path) entries.push({ label: "文件", value: path });
  if (commit) entries.push({ label: "提交", value: commit });
  addRange(entries, "行", value.line_start, value.line_end);
  addHalfOpenRange(entries, "字符区间", value.char_start, value.char_end);
  addHalfOpenRange(entries, "字节区间", value.byte_start, value.byte_end);
  const snapshot = nonEmptyString(value.snapshot_sha256);
  if (snapshot) entries.push({ label: "快照", value: snapshot });
  const sourceLink = githubSourceLink(value);
  if (sourceLink) entries.push({ label: "源码链接", value: "在 GitHub 中打开", href: sourceLink });
  return entries.length > 0 ? entries : [{ label: "定位", value: "未提供可读定位信息" }];
}

function githubSourceLink(value: Record<string, unknown>): string | null {
  const source = isRecord(value.source) ? value.source : null;
  const repository = nonEmptyString(source?.repository_uri);
  const path = nonEmptyString(source?.path);
  const commit = nonEmptyString(source?.commit_sha);
  const start = value.line_start;
  const end = value.line_end;
  if (!repository || !path || !commit || typeof start !== "number" || typeof end !== "number" ||
      !isRange(start, end) || start < 1 || end < start || !/^[0-9a-f]{40}$/.test(commit)) {
    return null;
  }
  let parsed: URL;
  try { parsed = new URL(repository); } catch { return null; }
  if (parsed.protocol !== "https:" || parsed.hostname !== "github.com" || parsed.port ||
      parsed.username || parsed.password || parsed.search || parsed.hash) {
    return null;
  }
  const parts = parsed.pathname.split("/").filter(Boolean);
  if (parts.length !== 2 || parts.some((part) => part === "." || part === "..")) return null;
  const pathParts = path.split("/");
  if (!pathParts.length || path.startsWith("/") || path.includes("\\") || /[\x00-\x1f\x7f]/.test(path) ||
      pathParts.some((part) => !part || part === "." || part === "..")) return null;
  const repoPath = parts.map(encodeURIComponent).join("/");
  const filePath = pathParts.map(encodeURIComponent).join("/");
  return `https://github.com/${repoPath}/blob/${commit}/${filePath}#L${start}-L${end}`;
}

function addRange(entries: LocatorEntry[], label: string, start: unknown, end: unknown) {
  if (isRange(start, end)) entries.push({ label, value: `${label} ${start}-${end}` });
}

function addHalfOpenRange(entries: LocatorEntry[], label: string, start: unknown, end: unknown) {
  if (isRange(start, end)) entries.push({ label, value: `${label} [${start}, ${end})` });
}

function isRange(start: unknown, end: unknown): boolean {
  return typeof start === "number" && typeof end === "number" &&
    Number.isInteger(start) && Number.isInteger(end) && start >= 0 && end >= 0;
}

function nonEmptyString(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
