import { createElement } from "react";
import type { ResearchReport } from "./research-api.ts";

type Claim = ResearchReport["body_json"]["claims"][number];
type Citation = ResearchReport["citations"][number];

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
  return createElement("section", { className: "report-section", "aria-labelledby": "report-heading" },
    header, createElement("p", { className: "report-goal" }, goal), empty, body, unresolved);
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
  const meta = createElement("dl", null,
    createElement("div", null, createElement("dt", null, "来源"), createElement("dd", null, citation.source_id)),
    createElement("div", null, createElement("dt", null, "版本"), createElement("dd", null, citation.source_version_id)),
    createElement("div", null, createElement("dt", null, "定位"), createElement("dd", null, formatLocator(citation.locator_json))));
  return createElement("blockquote", { key: `${citation.chunk_id}-${citation.ordinal}` },
    createElement("p", null, citation.quote), meta);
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

function formatLocator(value: Record<string, unknown>) {
  const start = value.line_start;
  const end = value.line_end;
  const lines = typeof start === "number" && typeof end === "number" ? `行 ${start}-${end}` : null;
  const snapshot = typeof value.snapshot_sha256 === "string" ? `快照 ${value.snapshot_sha256.slice(0, 12)}` : null;
  const source = value.source && typeof value.source === "object" ? `来源定位 ${JSON.stringify(value.source)}` : null;
  return [lines, snapshot, source].filter(Boolean).join(" · ") || JSON.stringify(value) || "未提供";
}
