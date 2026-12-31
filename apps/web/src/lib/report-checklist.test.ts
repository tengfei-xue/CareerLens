import assert from "node:assert/strict";
import test from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ReportView from "./report-view.ts";
import type { ResearchReport } from "./research-api.ts";

function preparation(actions: string[]): ResearchReport {
  return { body_json: { schema_version: "research-report-v1", adapter: "deepseek-strict-preparation-report-v5", goal: "围绕 全栈工程师 整理本次面试准备内容",
    claims: [], unknowns: [],
    preparation: { schema_version: "interview-preparation-report-v1", method: "model-requirement-actions-v1",
      draft_id: "00000000-0000-4000-8000-000000000001", draft_digest: "a".repeat(64),
      limitations: ["未进行能力测评"],
      sections: [{ kind: "interview_checklist", items: [{ requirement_line: 1, requirement: "岗位要求 1",
        background_status: "not_mentioned", related_background: [], actions, citation_ids: [], material_status: "not_found" }] }] } },
    citations: [] };
}

test("只有完成检查的条目也拆出加粗标签", () => {
  const html = renderToStaticMarkup(createElement(ReportView, { report: preparation(["完成检查：能说出至少三个起步步骤。"]) }));
  assert.match(html, /<strong>完成检查：<\/strong>/);
});

test("自问与完成检查同一条时拆成两行", () => {
  const html = renderToStaticMarkup(createElement(ReportView, { report: preparation(["自问：如果这个功能需要你用 Python 写后端，你会从哪一步开始？完成检查：能说出至少三个起步步骤。"]) }));
  assert.match(html, /<strong>自问：<\/strong>/);
  assert.match(html, /<strong>完成检查：<\/strong>/);
  assert.match(html, /<p[^>]*><strong>自问：<\/strong>/);
});

test("没有这两个前缀的条目原样输出", () => {
  const html = renderToStaticMarkup(createElement(ReportView, { report: preparation(["整理回答提纲"]) }));
  assert.doesNotMatch(html, /<strong>自问：<\/strong>/);
  assert.match(html, /整理回答提纲/);
});
