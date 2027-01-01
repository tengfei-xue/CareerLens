import assert from "node:assert/strict";
import test from "node:test";
import {
  actionRows, backgroundTone, cleanOverviewItem, cleanOverviewSummary, focusItems, focusShortTitle, formatReportTime, importedActionIds, importedActionKeys, importedTitles, removableReportPractice, overviewSummary, splitAdvice,
} from "./report-focus.ts";
import { parsePreparationReport } from "./preparation-report.ts";

const id = "00000000-0000-4000-8000-000000000001";

function preparation() {
  return parsePreparationReport({
    schema_version: "interview-preparation-report-v1",
    method: "model-requirement-actions-v1",
    draft_id: id,
    draft_digest: "a".repeat(64),
    limitations: ["未进行能力测评"],
    sections: [
      {
        kind: "gap_report",
        items: [{
          requirement_line: 1, requirement: "扎实的计算机基础知识", background_status: "related_background",
          related_background: [{ id, title: "订单查询优化" }],
          actions: ["把骨干项目的一次性能优化改写成算法视角的叙述。", "准备被追问时的补充：若被问到长列表渲染，按三段回答。"],
          citation_ids: [], material_status: "not_found",
        }],
      },
      {
        kind: "interview_checklist",
        items: [{
          requirement_line: 1, requirement: "扎实的计算机基础知识", background_status: "related_background",
          related_background: [{ id, title: "订单查询优化" }],
          actions: [
            "练习题：现场手写二分查找与 LRU 思路并口述复杂度；完成检查是能在 5 分钟内写完且边界用例覆盖空数组与单元素。",
            "自问：如果这个功能需要你用 Python 写后端，你会从哪一步开始？完成检查：能说出至少三个起步步骤。",
            "经历追问：你做过哪些相关工作？",
            "完成检查：能说出至少三个起步步骤。",
          ],
          citation_ids: [], material_status: "not_found",
        }],
      },
    ],
  }, new Set());
}

test("旧报告只展示原始要求和行动，不猜测追问", () => {
  const items = focusItems(preparation());
  assert.equal(items.length, 1);
  const [item] = items;
  assert.equal(item.relatedBackground[0]?.title, "订单查询优化");
  assert.deepEqual(item.advice.map((group) => group.kind), ["gap_report", "interview_checklist"]);
  assert.equal(item.advice[0]?.actions.length, 2);
  assert.equal(item.advice[1]?.actions.length, 4);
  assert.deepEqual(item.followups, []);
});

test("新版按模型聚合的考点展示练习要点和逐条追问思路", () => {
  const value = preparation();
  value.focus_points = [{
    key: "cs-basics",
    category: "计算机基础",
    short_title: "二分查找与 LRU 淘汰",
    requirement_lines: [1],
    background_status: "related_background",
    related_background: [{ id, title: "订单查询优化" }],
    action_steps: ["手写二分查找并说明边界条件。", "画出 LRU 的哈希表与双向链表更新过程。"],
    follow_ups: [{
      question: "为什么 LRU 查询和更新都要求 O(1)？",
      answer_outline: ["先答哈希表负责定位节点。", "再说明双向链表如何在常数时间移动节点。"],
      rubric: "能说清两个数据结构的职责和节点移动过程。",
    }],
    citation_ids: [],
    material_status: "not_found",
  }];

  const [item] = focusItems(value);
  assert.equal(item?.shortTitle, "二分查找与 LRU 淘汰");
  assert.equal(item?.category, "计算机基础");
  assert.deepEqual(item?.advice, [{
    kind: "focus",
    actions: ["手写二分查找并说明边界条件。", "画出 LRU 的哈希表与双向链表更新过程。"],
  }]);
  assert.deepEqual(item?.followups[0], {
    id: "cs-basics:0",
    question: "为什么 LRU 查询和更新都要求 O(1)？",
    criteria: "能说清两个数据结构的职责和节点移动过程。",
    outline: ["先答哈希表负责定位节点。", "再说明双向链表如何在常数时间移动节点。"],
  });
});

test("建议行动按后端生成标题的口径列出", () => {
  const rows = actionRows(preparation());
  assert.deepEqual(rows.map((row) => row.scheduleTitle), ["差距自查 · 扎实的计算机基础知识", "面试练习 · 扎实的计算机基础知识"]);
  assert.deepEqual(rows.map((row) => row.title), ["扎实的计算机基础知识", "扎实的计算机基础知识"]);
  assert.equal(rows[0]?.actionCount, 2);
  assert.equal(rows[1]?.instructions.split("\n").length, 4);
});

test("时间统一成 YYYY-MM-DD HH:mm", () => {
  assert.equal(formatReportTime("2026-12-16T08:29:18Z", "Asia/Shanghai"), "2026-12-16 16:29");
  assert.equal(formatReportTime(null, "Asia/Shanghai"), "—");
  assert.equal(formatReportTime("not-a-date", "Asia/Shanghai"), "—");
});

test("概览副文案去掉能力测评免责声明与「未提到」旧术语", () => {
  assert.equal(cleanOverviewSummary("已按岗位原文逐条对照个人背景，未做能力测评；「未提到」不代表不会。"), "已按岗位原文逐条对照个人背景。");
  assert.equal(cleanOverviewSummary("已按岗位原文逐条对照个人背景，共 22 项要求，其中 13 项在背景里找到对应经历。未做能力测评；「未提到」不代表不会，需结合具体经历判断。"), "已按岗位原文逐条对照个人背景，共 22 项要求，其中 13 项在背景里找到对应经历。");
  assert.equal(cleanOverviewSummary("共 8 项要求，其中 2 项未提到。"), "共 8 项要求，其中 2 项尚未体现。");
  assert.equal(cleanOverviewSummary("面试官会重点追问缓存一致性，项目叙述需要更聚焦。"), "面试官会重点追问缓存一致性，项目叙述需要更聚焦。");
  assert.equal(cleanOverviewSummary(undefined), "按岗位要求逐条对照个人背景；结果仅供参考，请结合实际经历判断。");
});

test("优势与需要多准备条目去掉重复后缀和末尾多余标点", () => {
  assert.equal(cleanOverviewItem("「熟悉 Java 并发编程」有对应经历"), "熟悉 Java 并发编程");
  assert.equal(cleanOverviewItem("『熟练使用 Git』有对应经历。"), "熟练使用 Git");
  assert.equal(cleanOverviewItem("「熟悉 MySQL 调优」需要补充准备"), "熟悉 MySQL 调优");
  assert.equal(cleanOverviewItem("编写技术文档和用户手册；"), "编写技术文档和用户手册");
  assert.equal(cleanOverviewItem("负责接口联调，"), "负责接口联调");
  assert.equal(cleanOverviewItem("带团队交付过完整项目。"), "带团队交付过完整项目。");
});

test("背景状态口径：已补充经历才算有底，其余回答都按待补", () => {
  assert.equal(backgroundTone({ answerStatus: "has_experience", backgroundStatus: "not_mentioned" }), "ready");
  assert.equal(backgroundTone({ answerStatus: "no_experience", backgroundStatus: "related_background" }), "gap");
  assert.equal(backgroundTone({ answerStatus: "unsure", backgroundStatus: "related_background" }), "gap");
  assert.equal(backgroundTone({ answerStatus: "skipped", backgroundStatus: "related_background" }), "gap");
  assert.equal(backgroundTone({ backgroundStatus: "related_background" }), "ready");
  assert.equal(backgroundTone({ backgroundStatus: "not_mentioned" }), "gap");
});

test("概览只汇总真实要求：条数、覆盖与缺口、行动与追问数量", () => {
  const summary = overviewSummary(preparation());
  assert.equal(summary.requirementCount, 1);
  assert.equal(summary.coveredCount, 1);
  assert.equal(summary.gapCount, 0);
  assert.deepEqual(summary.covered.map((item) => item.requirement), ["扎实的计算机基础知识"]);
  assert.equal(summary.followupCount, 0);
  /* 旧报告不猜追问，6 条原始行动都按建议计数。 */
  assert.equal(summary.actionCount, 6);
});

test("已加入每日安排只认这份报告导入的条目", () => {
  const titles = importedTitles([
    { source_task_id: "task-a", title: "差距自查 · 扎实的计算机基础知识" },
    { source_task_id: "task-b", title: "差距自查 · 扎实的计算机基础知识" },
    { source_task_id: null, title: "面试练习 · 扎实的计算机基础知识" },
  ], "task-a");
  assert.equal(titles.has("差距自查 · 扎实的计算机基础知识"), true);
  assert.equal(titles.has("面试练习 · 扎实的计算机基础知识"), false);
});

test("跨报告已加入状态使用后端相同的要求哈希与岗位绑定", async () => {
  const [row] = actionRows(preparation());
  const encoded = new TextEncoder().encode(JSON.stringify({ requirement: row!.requirement }));
  const digest = await crypto.subtle.digest("SHA-256", encoded);
  const requirement_sha256 = Array.from(new Uint8Array(digest), (value) => value.toString(16).padStart(2, "0")).join("");
  const result = await importedActionKeys([{ id: "item-1", source_task_id: "task-a", title: row!.scheduleTitle, focus: { role_id: id, requirement_sha256 } }], [row!], id);
  assert.equal(result.has(row!.key), true);
  assert.equal((await importedActionKeys([{ id: "item-2", source_task_id: "task-b", title: row!.scheduleTitle }], [row!], id, "task-a")).has(row!.key), false);
});

test("旧报告导入兼容状态仍使用同一 kind:line key", async () => {
  const [row] = actionRows(preparation());
  const result = await importedActionKeys([{ id: "item-3", source_task_id: "task-a", title: row!.scheduleTitle }], [row!], id, "task-a");
  assert.equal(result.has(row!.key), true);
  assert.equal(result.has(row!.scheduleTitle), false);
});

test("相同来源与索引的追问只保留一次", () => {
  const value = preparation();
  value.sections[0]!.items.push({ ...value.sections[0]!.items[0]! });
  const item = focusItems(value)[0]!;
  assert.equal(new Set(item.followups.map((entry) => entry.id)).size, item.followups.length);
});

test("后端给出 short_title 时优先使用", () => {
  const item = focusItems(preparation())[0]!;
  assert.equal(focusShortTitle(item), "扎实的计算机基础知识");
  assert.equal(focusShortTitle({ ...item, shortTitle: "计算机基础" }), "计算机基础");
});

test("已加入条目同时返回每日安排里的真实 id，供撤销使用", async () => {
  const [row] = actionRows(preparation());
  const encoded = new TextEncoder().encode(JSON.stringify({ requirement: row!.requirement }));
  const digest = await crypto.subtle.digest("SHA-256", encoded);
  const requirement_sha256 = Array.from(new Uint8Array(digest), (value) => value.toString(16).padStart(2, "0")).join("");
  const ids = await importedActionIds(
    [{ id: "item-1", source_task_id: "task-a", title: row!.scheduleTitle, focus: { role_id: id, requirement_sha256 } }],
    [row!], id,
  );
  assert.equal(ids.get(row!.key), "item-1");
  assert.equal((await importedActionKeys([{ id: "item-1", source_task_id: "task-a", title: row!.scheduleTitle }], [row!], id, "task-a")).has(row!.key), true);
});

test("练习要点只在自然句末或冒号边界拆分，找不到断点就不拆", () => {
  const short = splitAdvice("整理回答提纲");
  assert.deepEqual(short, { head: "整理回答提纲", rest: "" });
  const long = splitAdvice(`先讲清缓存旁路策略的读写顺序。${"再补充删除失败后的异步重试与对账兜底，".repeat(4)}`);
  assert.equal(long.head, "先讲清缓存旁路策略的读写顺序。");
  assert.ok(long.rest.startsWith("再补充删除失败后的异步重试"));
  /* 没有句末边界：整句原样展示，宁可不加粗也不把词劈成两半。 */
  const noBreak = splitAdvice("讲".repeat(80));
  assert.deepEqual(noBreak, { head: "讲".repeat(80), rest: "" });
  /* 冒号也是自然断点。 */
  const colonBody = "先讲做法，再讲结果，最后讲取舍与兜底，以及上线后的观测指标和回滚条件";
  const colon = splitAdvice(`${"围绕项目整理回答".repeat(4)}：${colonBody}`);
  assert.ok(colon.head.endsWith("："));
  assert.equal(colon.rest, colonBody);
  /* 断点太靠前（不足一个完整短句）不算数，避免拆出孤零零的半句。 */
  const tinyText = `做。${"再补充删除失败后的异步重试与对账兜底，".repeat(4)}`;
  assert.deepEqual(splitAdvice(tinyText), { head: tinyText, rest: "" });
  /* 英文句子也不硬切。 */
  const english = `Explain how ${"cache aside ".repeat(20)}works end to end without losing a single word of it`;
  assert.deepEqual(splitAdvice(english), { head: english, rest: "" });
});

test("报告只移出本任务中尚未处理的建议", () => {
  const practice = { source_task_id: id, status: "suggested" as const, priority: 2, user_override: false };
  assert.ok(removableReportPractice(practice, id));
  assert.equal(removableReportPractice(practice, "another"), false);
  assert.equal(removableReportPractice({ ...practice, user_override: true }, id), false);
  assert.equal(removableReportPractice({ ...practice, priority: 1 }, id), false);
  for (const status of ["accepted", "skipped", "completed"] as const) {
    assert.equal(removableReportPractice({ ...practice, status }, id), false);
  }
});
