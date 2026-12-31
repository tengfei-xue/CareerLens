import assert from "node:assert/strict";
import test from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import type { InterviewExpressions } from "./interview-expressions.ts";
import ReportView, { exportReportMarkdown } from "./report-view.ts";
import type { ResearchReport } from "./research-api.ts";

function reportFixture(): ResearchReport {
  const interviewExpressions: InterviewExpressions = {
    schema_version: "interview-expression-outlines-v1",
    role_title: "RAG 应用工程师",
    outlines: [
      {
        kind: "self_introduction",
        prompts: ["说明求职方向", "讲最相关的项目"],
        source: {
          origin: "profile",
          label: "职业概况",
          excerpt: "已有接口开发和知识库问答经验。",
        },
      },
      {
        kind: "project_story",
        prompts: ["说明项目背景", "补充自己的职责与结果"],
      },
      {
        kind: "behavioral_answer",
        prompts: ["按情境、任务、行动、结果组织回答"],
        source: {
          origin: "answer",
          label: "任务恢复经历",
          excerpt: "我做过任务中断后的恢复处理。",
        },
        requirement: {
          line: 3,
          text: "能够处理任务中断与恢复",
        },
      },
    ],
  };

  return {
    body_json: {
      schema_version: "research-report-v1",
      adapter: "deterministic-copy-v1",
      goal: "RAG 岗位面试准备",
      claims: [],
      unknowns: [],
      preparation: {
        schema_version: "interview-preparation-report-v1",
        method: "local-requirement-outline-v1",
        draft_id: "00000000-0000-4000-8000-000000000001",
        draft_digest: "a".repeat(64),
        limitations: ["未进行能力测评"],
        sections: [{
          kind: "interview_checklist",
          items: [{
            requirement_line: 1,
            requirement: "Python",
            background_status: "not_mentioned",
            related_background: [],
            actions: ["整理回答提纲"],
            citation_ids: [],
            material_status: "not_found",
          }],
        }],
      },
    },
    citations: [],
    interview_expressions: interviewExpressions,
  };
}

test("renders and exports optional interview expressions with their source and prompts", () => {
  const report = reportFixture();
  const html = renderToStaticMarkup(createElement(ReportView, { report }));
  const markdown = exportReportMarkdown(report);

  assert.match(html, /id="interview-expressions"/);
  assert.match(html, /RAG 应用工程师/);
  assert.match(html, /自我介绍/);
  assert.match(html, /项目讲述/);
  assert.match(html, /行为面试回答/);
  assert.match(html, /个人背景原文/);
  assert.match(html, /你的自述/);
  assert.match(html, /还没有可用的项目经历原文/);
  assert.ok(html.includes("能够处理任务中断与恢复"));
  // 练习提示和准备清单是同一种清单：带序号，标签也用同一个名字。
  assert.match(html, /练习提示/);
  assert.doesNotMatch(html, /待练习内容/);
  assert.ok(html.includes(">1.</span>"));
  // 折叠行是控件：行型开关用全局 .disclosure-row（箭头与转向统一由它提供），并且只有第一条默认展开。
  assert.match(html, /<details class="min-w-0 \[overflow-wrap:anywhere\] disclosure-row" open=""/);
  assert.equal(html.match(/disclosure-row" open=""/g)?.length, 1);
  assert.match(markdown, /^## 面试表达$/m);
  assert.match(markdown, /^### 自我介绍$/m);
  assert.match(markdown, /^### 项目讲述$/m);
  assert.match(markdown, /^### 行为面试回答$/m);
  assert.ok(markdown.includes("- [ ] 说明求职方向"));
  assert.ok(markdown.includes("- [ ] 补充自己的职责与结果"));
});

test("legacy reports omit interview expressions from the view and Markdown export", () => {
  const report = reportFixture();
  delete report.interview_expressions;
  const html = renderToStaticMarkup(createElement(ReportView, { report }));
  const markdown = exportReportMarkdown(report);

  assert.equal(html.includes("interview-expressions"), false);
  assert.equal(markdown.includes("## 面试表达"), false);
});

test("empty answer state never points at a follow-up form the page does not render", () => {
  const report = reportFixture();
  const behavioral = report.interview_expressions!.outlines[2];
  delete (behavioral as { source?: unknown }).source;

  // 这份报告的 adapter 不是追问版，页面下方不会出现补充表单。
  const html = renderToStaticMarkup(createElement(ReportView, { report }));
  assert.equal(html.includes("本页下方补充这段经历"), false);
  assert.match(html, /这次准备里没有记录你对这条要求的补充说明/);

  // 换成追问版报告后，同一句话才指向真实存在的入口。
  const followup = reportFixture();
  followup.body_json.adapter = "deepseek-strict-preparation-report-v5";
  followup.role_id = "11111111-1111-4111-8111-111111111111";
  followup.body_json.preparation!.sections[0].items[0].answer_status = "has_experience";
  followup.body_json.preparation!.sections[0].items[0].actions = ["经历追问：你做过哪些相关工作？"];
  delete (followup.interview_expressions!.outlines[2] as { source?: unknown }).source;
  const followupHtml = renderToStaticMarkup(createElement(ReportView, { report: followup }));
  assert.match(followupHtml, /href="#experience-followups-section"/);
  assert.match(followupHtml, /或在本页下方补充这段经历/);
});
