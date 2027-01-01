import assert from "node:assert/strict";
import test from "node:test";
import { boardColumns, fetchBoard, fetchReviews, pendingStages, practiceFromReview, saveBoard, saveReview, type Review } from "./role-progress-api.ts";

const roleId = "10000000-0000-4000-8000-000000000001";
const review: Review = { id: "20000000-0000-4000-8000-000000000002", revision: 1, round_name: "一面", interview_date: "2026-02-28", outcome: "pending", notes: "个人笔记", next_practice: "练习" };

test("已同步的关注状态优先，仅导入当前账号仍在看板的旧分组", () => {
  const board = { saved: { column: "关注中", revision: 3 } } as const;
  const local = { saved: "已投递", current: "准备中", archived: "已投递", other: "已投递" } as const;
  assert.equal(boardColumns(board, local).saved, "关注中");
  assert.deepEqual(pendingStages(board, local, [{ id: "saved" }, { id: "current" }]), [{ roleId: "current", column: "准备中", revision: 0 }]);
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
