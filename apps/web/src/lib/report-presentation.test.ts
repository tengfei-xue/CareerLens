import assert from "node:assert/strict";
import test from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ReportView, { exportReportMarkdown, readableQuote } from "./report-view.ts";
import type { ResearchReport } from "./research-api.ts";

function fixture(adapter: string): ResearchReport {
  return { body_json: { schema_version: "research-report-v1", adapter, goal: "Python 服务开发",
    claims: [{ id: "c1", type: "fact", review_status: "verified", text: "仅供测试的原文内容", citation_ids: [] }], unknowns: [] }, citations: [] };
}
test("deterministic copies are clearly identified as excerpts in the screen and exported file", () => {
  const value = fixture("deterministic-copy-v1");
  const html = renderToStaticMarkup(createElement(ReportView, { report: value }));
  assert.match(html, /资料摘录整理/); assert.match(html, /摘录 1/); assert.match(html, /原文已核对/);
  assert.match(html, /不是岗位能力诊断/); assert.match(html, /不代表你已经掌握/);
  const markdown = exportReportMarkdown(value);
  assert.match(markdown, /^# 资料摘录整理$/m); assert.match(markdown, /^### 摘录 1/m);
  assert.match(markdown, /不是岗位能力诊断/);
  assert.ok(markdown.includes(value.body_json.claims[0]!.text));
});
test("model-generated and unknown adapters retain bounded report presentation without pretending to be copies", () => {
  for (const adapter of ["deepseek-strict-profile-report-v2", "unknown-adapter"]) {
    const value = fixture(adapter);
    const html = renderToStaticMarkup(createElement(ReportView, { report: value }));
    assert.match(html, /面试报告/); assert.match(html, /结论 1/);
    assert.doesNotMatch(html, /资料摘录整理/);
    assert.match(exportReportMarkdown(value), /^# 面试报告$/m);
  }
});
test("source excerpts drop badge markup and bare links before display", () => {
  const raw = "# Project\n\n[![Build](https://img.shields.io/badge/x)](https://ci.example)\n\n![logo](https://img.example/logo.png)\n\n"
    + "All Algorithms implemented in Java. See [docs](https://example.com/docs) or https://example.com/raw for details.";
  const value = readableQuote(raw);
  assert.doesNotMatch(value, /shields\.io|img\.example|example\.com/);
  assert.doesNotMatch(value, /!\[|\]\(/);
  assert.match(value, /All Algorithms implemented in Java/);
});
test("preparation reports count covered requirements instead of empty claims", () => {
  const value = fixture("deepseek-strict-preparation-report-v5");
  value.body_json.claims = [];
  value.body_json.preparation = {
    schema_version: "interview-preparation-report-v1",
    method: "model-requirement-actions-v1",
    draft_id: "00000000-0000-4000-8000-000000000001",
    draft_digest: "a".repeat(64),
    limitations: ["未进行能力测评"],
    sections: [{
      kind: "gap_report",
      items: [1, 2].map((line) => ({
        requirement_line: line,
        requirement: `岗位要求 ${line}`,
        background_status: "not_mentioned" as const,
        related_background: [],
        actions: ["整理回答提纲"],
        citation_ids: [],
        material_status: "not_found" as const,
      })),
    }],
  };
  const html = renderToStaticMarkup(createElement(ReportView, { report: value }));
  assert.equal(html.match(/2 项岗位要求/g)?.length, 1);
  assert.match(html, /0 条引用/);
  assert.doesNotMatch(html, /0 条内容/);
  assert.doesNotMatch(html, /当前没有可核验的内容/);
});
