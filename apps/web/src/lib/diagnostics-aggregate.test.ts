import assert from "node:assert/strict";
import { test } from "node:test";
import {
  classifyRequirement,
  diagnosticGaps,
  diagnosticsKpis,
  dimensionSummaries,
  nextStepAdvice,
  priorityRoles,
  roleDiagnostic,
  snapshotDelta,
  type RoleDiagnosticInput,
} from "./diagnostics-aggregate.ts";
import type { RoleRequirement } from "./roles-api.ts";

const requirement = (line: number, text: string, hit: boolean, skills: string[] = []): RoleRequirement => ({
  line,
  text,
  status: hit ? "related_background" : "not_mentioned",
  profile_entries: hit ? [{ id: `e${line}`, title: "Java 后端开发实习生" }] : [],
  ...(skills.length ? { skill_coverage: skills.map((name) => ({ name, mentioned: hit })) } : {}),
});

const role = (roleId: string, status: string, requirements: RoleRequirement[]): RoleDiagnosticInput => ({
  roleId,
  title: `岗位 ${roleId}`,
  company: `公司 ${roleId}`,
  location: "上海",
  status,
  requirements,
  comparison: "ready",
});

test("要求按原文归到能力维度，认不出的归到其他要求", () => {
  assert.equal(classifyRequirement(requirement(1, "熟练掌握 Java 与 Spring Boot", true)), "backend");
  assert.equal(classifyRequirement(requirement(2, "熟悉 MySQL 索引与 Redis 缓存", true)), "db");
  assert.equal(classifyRequirement(requirement(3, "有 Kafka 消息积压处理经验", false)), "mq");
  assert.equal(classifyRequirement(requirement(4, "有高并发与限流降级实战", false)), "dist");
  assert.equal(classifyRequirement(requirement(5, "有 LangChain / RAG 落地经验", false)), "ai");
  assert.equal(classifyRequirement(requirement(6, "熟悉 JVM 调优与线上排查", false)), "sys");
  assert.equal(classifyRequirement(requirement(7, "本科及以上学历", false)), "other");
  /* 纯 ASCII 关键词要求词边界：PowerBuilder 里不能误命中 AI。 */
  assert.equal(classifyRequirement(requirement(8, "熟悉 PowerBuilder 开发", false)), "other");
});

test("单元格状态只由真实要求条目决定", () => {
  const view = roleDiagnostic(role("r1", "关注中", [
    requirement(1, "熟练掌握 Java", true),
    requirement(2, "熟悉 MySQL", true),
    requirement(3, "有 Kafka 经验", false),
    requirement(4, "有高并发与限流降级经验", false),
    requirement(5, "有 JVM 调优经验", false),
  ]));
  assert.equal(view.cells.backend.level, "strong");
  assert.equal(view.cells.db.level, "strong");
  assert.equal(view.cells.mq.level, "gap");
  assert.equal(view.cells.dist.level, "gap");
  assert.equal(view.cells.sys.level, "gap");
  assert.equal(view.cells.ai.level, "na");
  assert.equal(view.hits, 2);
  assert.equal(view.gaps, 3);
  assert.equal(view.score, 40);

  const partial = roleDiagnostic(role("r2", "准备中", [
    requirement(1, "熟练掌握 Java", true),
    requirement(2, "熟悉 Spring 生态", false),
  ]));
  assert.equal(partial.cells.backend.level, "partial");
});

test("维度覆盖度与岗位要求占比按真实条目汇总", () => {
  const summaries = dimensionSummaries([
    roleDiagnostic(role("r1", "关注中", [requirement(1, "熟练掌握 Java", true), requirement(2, "有 Kafka 经验", false)])),
    roleDiagnostic(role("r2", "准备中", [requirement(1, "熟练掌握 Java", true)])),
  ]);
  const backend = summaries.find((item) => item.dimension === "backend");
  assert.equal(backend?.coverage, 100);
  assert.equal(backend?.demand, 100);
  assert.equal(backend?.requirementCount, 2);
  const mq = summaries.find((item) => item.dimension === "mq");
  assert.equal(mq?.coverage, 0);
  assert.equal(mq?.demand, 50);
  /* 没有任何要求的维度不出现在图里。 */
  assert.equal(summaries.some((item) => item.dimension === "ai"), false);
});

test("跨岗位短板去重、过滤软素质套话，并按影响岗位数排序", () => {
  const gaps = diagnosticGaps([
    roleDiagnostic(role("r1", "关注中", [
      requirement(1, "熟悉 Kafka 消息可靠性投递", false),
      requirement(2, "有较强的责任心和团队精神", false),
      requirement(3, "熟练掌握 Java", true),
    ])),
    roleDiagnostic(role("r2", "准备中", [
      requirement(1, "熟悉 Kafka 消息可靠性投递", false),
      requirement(2, "加分项（非必需）", false),
    ])),
    roleDiagnostic(role("r3", "已就绪", [
      requirement(1, "熟悉 JVM 调优", false),
    ])),
  ]);
  assert.equal(gaps.length, 2);
  assert.equal(gaps[0]?.text, "熟悉 Kafka 消息可靠性投递");
  assert.equal(gaps[0]?.roleIds.length, 2);
  assert.equal(gaps[0]?.priority, "high");
  assert.equal(gaps[0]?.dimensionLabel, "消息队列与异步");
  assert.equal(gaps[1]?.priority, "medium");
  assert.equal(gaps.some((gap) => gap.text.includes("责任心")), false);
  assert.equal(gaps.some((gap) => gap.text.includes("加分项")), false);
});

test("KPI 与排行只统计有对照结果的岗位", () => {
  const roles = [
    roleDiagnostic(role("r1", "关注中", [requirement(1, "熟练掌握 Java", true), requirement(2, "有 Kafka 经验", false)])),
    roleDiagnostic({ ...role("r2", "准备中", []), comparison: "loading" }),
  ];
  const kpis = diagnosticsKpis(roles);
  assert.equal(kpis.score, 50);
  assert.equal(kpis.roleCount, 2);
  assert.equal(kpis.coverage, 50);
  assert.equal(kpis.hits, 1);
  assert.equal(kpis.total, 2);
  assert.deepEqual(priorityRoles(roles).map((item) => item.roleId), ["r1"]);
  assert.equal(nextStepAdvice(null).includes("没有待补充"), true);
});

test("最近一次变化与上一次快照逐项相减", () => {
  const latest = { id: "s2", at: "2026-12-19T10:00:00Z", score: 85, roles: 5, hits: 36, gaps: 5, scope: "全部目标" };
  const previous = { id: "s1", at: "2026-12-15T10:00:00Z", score: 78, roles: 4, hits: 28, gaps: 8, scope: "全部目标" };
  assert.deepEqual(snapshotDelta(latest, previous), { score: 7, hits: 8, gaps: -3, roles: 1 });
  assert.deepEqual(snapshotDelta(latest, null), { score: null, hits: 0, gaps: 0, roles: 0 });
  assert.equal(snapshotDelta(null, previous), null);
});

test("岗位矩阵和单岗得分只统计可练习要求，原始要求仍可查阅", () => {
  const view = roleDiagnostic(role("id", "已投递", [
    { ...requirement(1, "本科", false), constraint: true },
    { ...requirement(2, "善于沟通", false), soft_skill: true },
    requirement(3, "熟练掌握 Java", true),
  ]));
  assert.equal(view.score, 100);
  assert.equal(view.requirements.length, 3);
  assert.equal(view.total, 1);
  assert.equal(view.cells.other.rows.length, 0);
  assert.equal(classifyRequirement({ ...requirement(1, "Java", true), dimension: "sys" }), "sys");
  assert.equal(view.cells.backend.rows[0]?.key, "id:3");
});
