import { createElement } from "react";
import type { ResearchReport } from "./research-api.ts";

type Claim = ResearchReport["body_json"]["claims"][number];
type Citation = ResearchReport["citations"][number];
type LocatorEntry = { label: string; value: string; href?: string };

// Pure presentational component, written without JSX so the repository's
// `node --experimental-strip-types --test` runner can render it directly.
// It performs no data fetching and treats every server string as untrusted text.
export default function ReportView({ report }: { report: ResearchReport }) {
  const { adapter, goal, claims, unknowns } = report.body_json;
  const header = createElement("div", { className: "section-heading" },
    createElement("div", null,
      createElement("p", { className: "eyebrow" }, "研究结果"),
      createElement("h2", { id: "report-heading" }, "报告与引用")),
    createElement("span", { className: "muted" },
      adapter === "deterministic-copy-v1" ? "原文整理" : "研究报告"));
  const empty = claims.length === 0
    ? createElement("p", { className: "notice" }, "没有可核验的资料命中，当前结论未知。")
    : null;
  const body = createElement("div", { className: "claims" }, claims.map((claim) => claimArticle(claim, report.citations)));
  const unresolved = unknowns.length > 0
    ? createElement("div", { className: "unknowns" },
      createElement("h3", null, "尚未确认"),
      createElement("ul", null, unknowns.map((item, index) => createElement("li", { key: `${index}-${item}` }, item))))
    : null;
  const publication = report.publication
    ? createElement("dl", { className: "publication-provenance" },
      metaRow("发布操作", report.publication.operation_id),
      metaRow("结果摘要", report.publication.result_sha256),
      metaRow("回读摘要", report.publication.readback_sha256))
    : null;
  return createElement("section", { className: "report-section", "aria-labelledby": "report-heading" },
    header, createElement("p", { className: "report-goal" }, goal), publication, empty, body, unresolved);
}

function claimArticle(claim: Claim, citations: readonly Citation[]) {
  const heading = createElement("div", { className: "claim-heading" },
    createElement("span", null, claimTypeLabel(claim.type)),
    createElement("span", { className: `review review-${claim.review_status}` }, reviewLabel(claim.review_status)));
  const quotes = citedBy(claim, citations).map(citationBlock);
  return createElement("article", { className: "claim", key: claim.id },
    heading, createElement("p", null, claim.text), quotes);
}

function citationBlock(citation: Citation) {
  const locator = locatorEntries(citation.locator_json);
  const meta = createElement("dl", null,
    metaRow("来源", citation.source_id),
    metaRow("版本", citation.source_version_id),
    ...locator.map((entry) => metaRow(entry.label, entry.value, entry.href)));
  return createElement("blockquote", { key: `${citation.chunk_id}-${citation.ordinal}` },
    createElement("p", null, citation.quote), meta,
    createElement("button", {
      className: "secondary citation-copy",
      type: "button",
      onClick: () => { void copyEvidence(citation, locator); },
    }, "复制证据摘要"));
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

// A claim keeps only the citations it names by chunk id; other citations stay hidden.
function citedBy(claim: Claim, citations: readonly Citation[]): Citation[] {
  return citations.filter((citation) => claim.citation_ids.includes(citation.chunk_id));
}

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
