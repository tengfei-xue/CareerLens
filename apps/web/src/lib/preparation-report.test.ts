import assert from "node:assert/strict";
import test from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { parsePreparationReport } from "./preparation-report.ts";
import { fetchResearchReport, type ResearchReport } from "./research-api.ts";
import ReportView, { exportReportMarkdown } from "./report-view.ts";

const id = "00000000-0000-4000-8000-000000000001";
function fixture() {
  return { schema_version: "interview-preparation-report-v1", method: "local-requirement-outline-v1",
    draft_id: id, draft_digest: "a".repeat(64), limitations: ["未进行能力测评"],
    sections: ["gap_report", "skill_recommendations", "interview_checklist"].map((kind) => ({ kind, items: [{
      requirement_line: 1, requirement: "LangGraph durable execution", background_status: "not_mentioned",
      related_background: [], actions: ["安排最小实践", "整理回答提纲"], citation_ids: [id], material_status: "keyword_related",
    }] })) };
}
function report(): ResearchReport {
  return { body_json: { schema_version: "research-report-v1", adapter: "deterministic-copy-v1",
    goal: "应用工程师面试准备", unknowns: [], preparation: parsePreparationReport(fixture(), new Set([id])),
    claims: [{ id, type: "fact", review_status: "verified", text: "原文", citation_ids: [id] }] },
    citations: [{ claim_id: id, ordinal: 0, source_id: id, source_version_id: id, chunk_id: id, quote: "原文", locator_json: {} }] };
}
test("the shared print and Markdown document covers the full interview, actions and evidence", () => {
  const value = report();
  const preparation = value.body_json.preparation!;
  preparation.overview = { verdict: "总评结论", summary: "整体表现", strengths: ["优势一"], risks: ["风险一"] };
  preparation.focus_points = [{ key: "a", category: "框架", short_title: "持久执行", requirement_lines: [1],
    background_status: "not_mentioned", related_background: [], material_status: "keyword_related", citation_ids: [id],
    action_steps: ["准备故障示例"], follow_ups: [{ question: "怎么恢复？", answer_outline: ["回放步骤"], rubric: "核对幂等性" }] }];
  preparation.suggested_actions = [{ focus_key: "a", title: "复习 [中断]", kind: "gap_check", estimated_minutes: 20 }];
  preparation.sections[0]!.items[0]!.answer_outline = ["回答提纲"];
  const output = exportReportMarkdown(value);
  for (const line of ["总评结论", "整体表现", "优势一", "风险一", "准备故障示例", "怎么恢复？", "回放步骤", "核对幂等性",
    "20 分钟", "回答提纲", "引用片段：" + id, "来源版本：" + id, "> 原文"]) assert.ok(output.includes(line), line);
  assert.ok(output.includes(String.raw`复习 \[中断\]`));
});

test("requirement actions are readable without extra clicks and the main action leads the page head", () => {
  const value = report();
  const html = renderToStaticMarkup(createElement(ReportView, {
    report: value,
    preparationAction: createElement("button", { type: "button" }, "加入每日练习"),
    secondaryActions: createElement("a", { href: "/research/previous" }, "查看首版报告"),
    onExport: () => {},
  }));
  // 报告正文默认展开：用户读到岗位要求时就能看到准备建议，不必逐条点开。
  assert.match(html, /<details class="[^"]*" open="">/);
  assert.match(html, /准备清单与建议 · \d+ 项/);
  assert.doesNotMatch(html, /展开准备清单与建议/);
  // 主操作排在次级操作和导出之前。
  const main = html.indexOf("加入每日练习");
  assert.ok(main > 0);
  assert.ok(main < html.indexOf("查看首版报告"));
  assert.ok(main < html.indexOf("导出"));
  // 没有准备内容时主操作不出现，避免出现无意义的按钮。
  const plain: ResearchReport = { ...value, body_json: { schema_version: value.body_json.schema_version,
    adapter: value.body_json.adapter, goal: value.body_json.goal, claims: value.body_json.claims, unknowns: [] } };
  const plainHtml = renderToStaticMarkup(createElement(ReportView, {
    report: plain,
    preparationAction: createElement("button", { type: "button" }, "加入每日练习"),
  }));
  assert.doesNotMatch(plainHtml, /加入每日练习/);
});

test("structured preparation keeps selected sections and binds only verified citation chunks", async () => {
  assert.equal(parsePreparationReport(fixture(), new Set([id])).sections.length, 3);
  assert.throws(() => parsePreparationReport(fixture(), new Set()));
  const original = globalThis.fetch;
  try {
    globalThis.fetch = async () => Response.json(report());
    assert.equal((await fetchResearchReport(id)).body_json.preparation?.sections.length, 3);
    const unverified = report(); unverified.body_json.claims[0].review_status = "unverified";
    globalThis.fetch = async () => Response.json(unverified);
    await assert.rejects(fetchResearchReport(id));
  } finally { globalThis.fetch = original; }
});

test("后端补齐的 short_title / category / answer_outline 原样透传，缺省不影响解析", () => {
  type Labelled = { sections: { items: Record<string, unknown>[] }[] };
  const labelled = fixture() as unknown as Labelled;
  const item = labelled.sections[0].items[0];
  item.short_title = "LangGraph 持久执行";
  item.category = "框架与运行时";
  item.answer_outline = ["先讲它解决什么问题", "再讲自己怎么用"];
  const parsed = parsePreparationReport(labelled, new Set([id])).sections[0].items[0];
  assert.equal(parsed.short_title, "LangGraph 持久执行");
  assert.equal(parsed.category, "框架与运行时");
  assert.deepEqual(parsed.answer_outline, ["先讲它解决什么问题", "再讲自己怎么用"]);
  /* 老报告没有这些字段：解析照常通过，字段留空。 */
  const legacy = parsePreparationReport(fixture(), new Set([id])).sections[0].items[0];
  assert.equal(legacy.short_title, undefined);
  assert.equal(legacy.answer_outline, undefined);
  /* 字段形态不对时如实报错，而不是悄悄把坏数据渲染出去。 */
  const broken = fixture() as unknown as Labelled;
  broken.sections[0].items[0].answer_outline = ["", " "];
  assert.throws(() => parsePreparationReport(broken, new Set([id])));
  const tooMany = fixture() as unknown as Labelled;
  tooMany.sections[0].items[0].answer_outline = ["一", "二", "三", "四"];
  assert.throws(() => parsePreparationReport(tooMany, new Set([id])));
});
test("invalid structure, duplicate selections, inconsistent requirements and dangling citations are rejected", () => {
  const mutations = [
    (x: ReturnType<typeof fixture>) => { x.sections[1].kind = "gap_report"; },
    (x: ReturnType<typeof fixture>) => { x.sections[1].items[0].requirement = "changed"; },
    (x: ReturnType<typeof fixture>) => { x.sections[0].items[0].material_status = "not_found"; },
    (x: ReturnType<typeof fixture>) => { x.sections[0].items[0].background_status = "related_background"; },
    (x: ReturnType<typeof fixture>) => { x.sections[0].items[0].citation_ids.push(id); },
    (x: ReturnType<typeof fixture>) => { x.sections[0].items[0].actions = []; },
    (x: ReturnType<typeof fixture>) => { x.sections[0].items[0].requirement_line = 0; },
    (x: ReturnType<typeof fixture>) => { x.draft_digest = "wrong"; },
  ];
  for (const mutate of mutations) { const value = fixture(); mutate(value); assert.throws(() => parsePreparationReport(value, new Set([id]))); }
});
test("screen and export contain useful actions, unknown background and each selected section", () => {
  const value = report();
  const html = renderToStaticMarkup(createElement(ReportView, { report: value }));
  assert.match(html, /面试报告/); assert.match(html, /岗位要求与简历经历对照/);
  assert.match(html, /技能提升建议/); assert.match(html, /准备清单/);
  assert.match(html, /待补充/); assert.match(html, /安排最小实践/);
  assert.match(html, /href="#report-evidence"/); assert.match(html, /条引用/); assert.match(html, /未进行能力测评/);
  assert.doesNotMatch(html, /不是岗位能力诊断/);
  const markdown = exportReportMarkdown(value);
  assert.match(markdown, /^# 面试报告$/m);
  assert.ok(markdown.includes("- [ ] 安排最小实践")); assert.match(markdown, /关键词相关引用/);
  assert.match(markdown, /相关资料|资料摘录/);
});
test("untrusted requirement and action strings remain text in the screen and Markdown", () => {
  const value = report();
  value.body_json.preparation!.sections[0].items[0].requirement = "<script>alert(1)</script>";
  value.body_json.preparation!.sections[0].items[0].actions = ["[unsafe](javascript:alert(1))"];
  const html = renderToStaticMarkup(createElement(ReportView, { report: value }));
  assert.doesNotMatch(html, /<script>/);
  assert.match(html, /&lt;script&gt;/); assert.doesNotMatch(html, /href="javascript:/);
  assert.ok(exportReportMarkdown(value).includes("\\[unsafe\\]\\(javascript:alert\\(1\\)\\)"));
});

test("preparation without any citation explains why and how to proceed", () => {
  const value = report();
  value.body_json.claims = [];
  value.citations = [];
  for (const section of value.body_json.preparation!.sections) {
    for (const item of section.items) {
      item.citation_ids = [];
      item.material_status = "not_found";
    }
  }
  const html = renderToStaticMarkup(createElement(ReportView, { report: value }));
  assert.match(html, /没有资料覆盖岗位要求/);
  assert.match(html, /没有生成引用/);
  assert.match(html, /不代表你不会/);
  assert.match(html, /用匹配资料重新准备/);
  assert.match(html, /href="\/sources\?gap=/);
  const scoped = { ...value, role_id: id };
  const scopedHtml = renderToStaticMarkup(createElement(ReportView, { report: scoped }));
  assert.ok(scopedHtml.includes(`href="/research/new?roleId=${id}"`));
  const markdown = exportReportMarkdown(value);
  assert.match(markdown, /没有资料覆盖岗位要求/);
  assert.match(markdown, /重新准备/);
});

test("preparation with citations does not show the missing-material notice", () => {
  const html = renderToStaticMarkup(createElement(ReportView, { report: report() }));
  assert.doesNotMatch(html, /没有覆盖这些岗位要求/);
  assert.doesNotMatch(exportReportMarkdown(report()), /没有覆盖这些岗位要求/);
});

test("submitted answers replace pending-background copy in screen and export", () => {
  const states = { has_experience: "已补充经历", no_experience: "暂无相关经历", unsure: "暂不确定", skipped: "已暂时跳过" } as const;
  for (const [status, label] of Object.entries(states)) {
    const raw = fixture();
    for (const section of raw.sections) Object.assign(section.items[0], { answer_status: status });
    const value = report();
    value.body_json.preparation = parsePreparationReport(raw, new Set([id]));
    const html = renderToStaticMarkup(createElement(ReportView, { report: value }));
    assert.ok(html.includes(label));
    assert.doesNotMatch(html, /个人背景尚未提到/);
    assert.doesNotMatch(exportReportMarkdown(value), /待补充：个人背景/);
    assert.equal(value.body_json.preparation.sections[0].items[0].background_status, "not_mentioned");
  }
  const supplemented = fixture();
  for (const section of supplemented.sections) {
    Object.assign(section.items[0], { answer_status: "has_experience" });
  }
  const supplementedReport = parsePreparationReport(supplemented, new Set([id]));
  assert.equal(supplementedReport.sections[0].items[0].answer_status, "has_experience");
  assert.equal(supplementedReport.sections[0].items[0].background_status, "not_mentioned");
  for (const status of [null, "verified"]) {
    const invalid = fixture();
    for (const section of invalid.sections) Object.assign(section.items[0], { answer_status: status });
    assert.throws(() => parsePreparationReport(invalid, new Set([id])));
  }
});

test("model suggestions display as advice with source links and retain method disclosure", async () => {
  const raw = fixture();
  raw.method = "model-requirement-actions-v1";
  raw.limitations = ["模型建议需结合实际情况检查，不代表个人能力已验证。"];
  for (const section of raw.sections) section.items[0].material_status = "model_referenced";
  const value = report();
  value.body_json.preparation = parsePreparationReport(raw, new Set([id]));
  value.body_json.adapter = "deepseek-strict-preparation-report-v3";
  value.publication = { operation_id: id, result_sha256: "b".repeat(64), readback_sha256: "c".repeat(64) };
  const html = renderToStaticMarkup(createElement(ReportView, { report: value }));
  assert.match(html, /面试报告/);
  assert.match(html, /参考资料/);
  assert.match(html, /href="#report-evidence"/);
  assert.match(html, /模型建议需结合实际情况检查/);
  assert.doesNotMatch(html, /关键词相关资料/);
  const markdown = exportReportMarkdown(value);
  assert.match(markdown, /^# 面试报告$/m);
  assert.match(markdown, /参考资料引用/);
  assert.doesNotMatch(markdown, /关键词相关引用/);
  const original = globalThis.fetch;
  try {
    globalThis.fetch = async () => Response.json({ ...value, ...value.publication });
    assert.equal((await fetchResearchReport(id)).body_json.preparation?.method, "model-requirement-actions-v1");
  } finally { globalThis.fetch = original; }
  raw.method = "local-requirement-outline-v1";
  assert.throws(() => parsePreparationReport(raw, new Set([id])));
  raw.method = "unrecognized-method";
  assert.throws(() => parsePreparationReport(raw, new Set([id])));
});
