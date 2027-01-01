import assert from "node:assert/strict";
import test from "node:test";
import { boardColumns, fetchBoard, fetchReviews, fetchRoleInsights, pendingStages, practiceFromReview, saveBoard, saveReview, type Review } from "./role-progress-api.ts";

const roleId = "10000000-0000-4000-8000-000000000001";
const review: Review = { id: "20000000-0000-4000-8000-000000000002", revision: 1, round_name: "一面", interview_date: "2026-02-28", outcome: "pending", notes: "个人笔记", next_practice: "练习" };

test("已同步的关注状态优先，仅导入当前账号仍在看板的旧分组", () => {
  const platform = "10000000-0000-5000-8000-000000000001";
  const board = { [roleId]: { column: "关注中", revision: 3 } } as const;
  const local = { [roleId]: "已投递", [platform]: "准备中" } as const;
  assert.deepEqual(boardColumns(board), { [roleId]: "关注中" });
  const roles = [{ id: roleId, source_kind: "manual" }, { id: platform, source_kind: "platform" }];
  assert.deepEqual(pendingStages(board, local, roles), []);
  assert.deepEqual(pendingStages({}, local, roles), [{ roleId, column: "已投递", revision: 0 }]);
  assert.deepEqual(pendingStages({}, local, [{ id: platform, source_kind: "manual" }]), []);
  assert.deepEqual(pendingStages({}, local, [{ id: roleId, source_kind: "platform" }]), []);
  assert.deepEqual(pendingStages({}, local, []), []);
});

test("保存看板按岗位提交预期版本，缺失或错误的回执应失败", async (t) => {
  const changes = [{ roleId, column: "已投递" as const, revision: 3 }];
  const item = { role_id: roleId, stage: "applied", revision: 4 };
  const request = t.mock.method(globalThis, "fetch", async (_url: string, init: RequestInit) => {
    assert.equal(init.method, "PUT");
    assert.deepEqual(JSON.parse(String(init.body)), { items: [{ role_id: roleId, stage: "applied", expected_revision: 3 }] });
    return Response.json({ items: [item] });
  });
  assert.deepEqual(await saveBoard(changes), { [roleId]: { column: "已投递", revision: 4 } });
  request.mock.mockImplementation(async () => Response.json({ items: [] }));
  await assert.rejects(saveBoard(changes));
  request.mock.mockImplementation(async () => Response.json({ items: [{ ...item, stage: "other" }] }));
  await assert.rejects(fetchBoard());
  request.mock.mockImplementation(async () => Response.json({ items: [item, item] }));
  await assert.rejects(fetchBoard());
});

test("复盘编辑绑定版本，加入练习只传记录标识和版本", async (t) => {
  const request = t.mock.method(globalThis, "fetch", async (url: string, init: RequestInit) => {
    assert.ok(String(url).endsWith("/" + roleId + "/reviews/" + review.id));
    assert.equal(JSON.parse(String(init.body)).expected_revision, 1);
    return Response.json({ ...review, revision: 2 });
  });
  const saved = await saveReview(roleId, review);
  request.mock.mockImplementation(async (url: string, init: RequestInit) => {
    assert.ok(String(url).endsWith("/" + review.id + "/practice?expected_revision=2"));
    assert.equal(init.method, "POST");
    assert.equal(init.body, undefined);
    return Response.json({ item_id: roleId });
  });
  await practiceFromReview(roleId, saved);
});

test("复盘刷新后保留日程关联，编辑请求只提交可写内容", async (t) => {
  const request = t.mock.method(globalThis, "fetch", async () => Response.json({
    items: [{ ...review, practice_added: true }], has_more: false,
  }));
  const page = await fetchReviews(roleId, 0);
  assert.deepEqual(page.items, [{ review, added: true }]);
  request.mock.mockImplementation(async (_url: RequestInfo | URL, init?: RequestInit) => {
    const payload = JSON.parse(String(init?.body));
    assert.ok(!("practice_added" in payload));
    return Response.json(review);
  });
  await saveReview(roleId, page.items[0]!.review);
});

test("岗位汇总一次读取可用报告与优先练习，拒绝越界统计和非法标识", async (t) => {
  const summary = {
    applied: 2, interviewed: 1, pending: 0, passed: 2, rejected: 1, offers: 1,
    reasons: { technical: 1 }, reports: [{ role_id: roleId, task_id: review.id }],
    priorities: [{ id: review.id, role_id: roleId, revision: 2, next_practice: "复习并发", occurrences: 3 }],
  };
  const request = t.mock.method(globalThis, "fetch", async (url: string) => {
    assert.ok(String(url).endsWith("/v1/roles/insights"));
    return Response.json(summary);
  });
  const read = () => fetchRoleInsights(new AbortController().signal);
  const data = await read();
  assert.equal(request.mock.callCount(), 1);
  assert.equal(data.reports.get(roleId), "/research/" + review.id + "/report");
  assert.deepEqual(data.priorities, summary.priorities);
  assert.deepEqual(data.reasons, [{ label: "技术能力", count: 1 }]);
  for (const invalid of [{ interviewed: 3 }, { offers: -1 }, { reasons: { unknown: 1 } },
    { priorities: [{ ...summary.priorities[0], revision: 0 }] }, { reports: [{ role_id: roleId, task_id: "../" }] }]) {
    request.mock.mockImplementation(async () => Response.json({ ...summary, ...invalid }));
    await assert.rejects(read());
  }
});

test("只有未通过的面试可以填写反馈原因", async (t) => {
  const feedback: Review = { ...review, outcome: "rejected", rejection_reason: "communication" };
  const request = t.mock.method(globalThis, "fetch", async () => Response.json(feedback));
  assert.deepEqual(await saveReview(roleId, feedback), feedback);
  request.mock.mockImplementation(async () => Response.json({ ...feedback, outcome: "offer" }));
  await assert.rejects(saveReview(roleId, feedback));
});
