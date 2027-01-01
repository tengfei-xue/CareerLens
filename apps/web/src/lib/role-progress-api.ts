import { roleRequest } from "./roles-api.ts";
import { isRecord, TASK_ID_PATTERN } from "./workspace-store.ts";
import type { BoardColumn } from "./role-board-store.ts";

const stages = { "关注中": "watching", "准备中": "preparing", "已投递": "applied" } as const;
const columns = { watching: "关注中", preparing: "准备中", applied: "已投递" } as const;
export type Progress = { column: BoardColumn; revision: number };
export type Board = Record<string, Progress>;
export type BoardChange = Progress & { roleId: string };

export const outcomes = { pending: "等待反馈", passed: "通过", rejected: "未通过", offer: "收到录用通知" };
export const rejectionReasons = {
  technical: "技术能力", experience: "项目经验", communication: "沟通表达",
  role_fit: "岗位匹配", hiring_change: "招聘计划调整", other: "其他",
};
export type Review = {
  id: string;
  revision: number;
  round_name: string;
  interview_date: string;
  outcome: keyof typeof outcomes;
  rejection_reason?: keyof typeof rejectionReasons | null;
  notes: string;
  next_practice: string;
};

function validId(value: unknown): value is string {
  return typeof value === "string" && TASK_ID_PATTERN.test(value);
}

function revision(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0;
}

function parseBoard(value: unknown): Board {
  if (!isRecord(value) || !Array.isArray(value.items)) throw new Error("岗位进度格式异常");
  const result: Board = {};
  for (const item of value.items) {
    if (!isRecord(item) || !validId(item.role_id) || result[item.role_id] || !revision(item.revision) ||
        typeof item.stage !== "string" || !Object.hasOwn(columns, item.stage)) throw new Error("岗位进度格式异常");
    result[item.role_id] = { revision: item.revision, column: columns[item.stage as keyof typeof columns] };
  }
  return result;
}

export function boardColumns(board: Board): Record<string, BoardColumn> {
  const merged: Record<string, BoardColumn> = {};
  for (const [id, value] of Object.entries(board)) merged[id] = value.column;
  return merged;
}

export function pendingStages(board: Board, local: Record<string, BoardColumn>, active: { id: string; source_kind: string }[]): BoardChange[] {
  // Platform IDs can be deterministic across accounts. Only browser-created random IDs are eligible.
  return active.filter(({ id, source_kind }) => source_kind !== "platform" && validId(id) && id[14] === "4" &&
      !board[id] && local[id] && local[id] !== "关注中")
    .map(({ id }) => ({ roleId: id, column: local[id], revision: 0 }));
}

export async function fetchBoard(signal?: AbortSignal) {
  const timeout = AbortSignal.timeout(10000);
  return parseBoard(await roleRequest("/v1/roles/board", { signal: signal ? AbortSignal.any([signal, timeout]) : timeout }));
}

function put(data: unknown): RequestInit {
  return { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) };
}

export async function saveBoard(changes: BoardChange[]) {
  const items = changes.map(({roleId, column, revision}) => ({ role_id: roleId, stage: stages[column], expected_revision: revision }));
  const board = parseBoard(await roleRequest("/v1/roles/board", put({ items })));
  if (Object.keys(board).length !== items.length || changes.some(({ roleId, column }) => board[roleId]?.column !== column)) {
    throw new Error("岗位进度保存结果异常");
  }
  return board;
}

function parseReview(value: unknown): Review {
  if (!isRecord(value) || !validId(value.id) || !revision(value.revision) ||
      typeof value.interview_date !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value.interview_date) ||
      typeof value.round_name !== "string" || !value.round_name.trim() || typeof value.notes !== "string" ||
      typeof value.next_practice !== "string" || typeof value.outcome !== "string" || !Object.hasOwn(outcomes, value.outcome)) {
    throw new Error("复盘格式异常");
  }
  const reason = value.rejection_reason;
  if (reason != null && (value.outcome !== "rejected" || typeof reason !== "string" || !Object.hasOwn(rejectionReasons, reason))) {
    throw new Error("复盘原因异常");
  }
  const { id, revision: savedRevision, round_name, interview_date, outcome, notes, next_practice } = value;
  return { id, revision: savedRevision, round_name, interview_date, outcome: outcome as Review["outcome"], notes, next_practice,
    ...(reason != null ? { rejection_reason: reason as keyof typeof rejectionReasons } : {}) };
}

function reviewPath(roleId: string, id: string) {
  return "/v1/roles/" + encodeURIComponent(roleId) + "/reviews/" + encodeURIComponent(id);
}

export async function fetchReviews(roleId: string, offset: number) {
  const value = await roleRequest("/v1/roles/" + encodeURIComponent(roleId) + "/reviews?offset=" + offset);
  if (!isRecord(value) || !Array.isArray(value.items) || typeof value.has_more !== "boolean") throw new Error("复盘列表格式异常");
  const items = value.items.map((item: unknown) => {
    if (!isRecord(item) || typeof item.practice_added !== "boolean") throw new Error("复盘练习状态异常");
    return { review: parseReview(item), added: item.practice_added };
  });
  return { items, hasMore: value.has_more };
}

export async function saveReview(roleId: string, { id, revision, ...content }: Review) {
  const review = parseReview(await roleRequest(reviewPath(roleId, id), put({ ...content, expected_revision: revision })));
  if (review.id !== id) throw new Error("复盘保存结果异常");
  return review;
}

export async function deleteReview(roleId: string, review: Review) {
  await roleRequest(reviewPath(roleId, review.id) + "?expected_revision=" + review.revision, { method: "DELETE" });
}

export async function practiceFromReview(roleId: string, review: Pick<Review, "id" | "revision">) {
  const result = await roleRequest(reviewPath(roleId, review.id) + "/practice?expected_revision=" + review.revision, { method: "POST" });
  if (!isRecord(result) || !validId(result.item_id)) throw new Error("练习保存结果异常");
}

export type PracticePriority = Pick<Review, "id" | "revision" | "next_practice"> & {
  role_id: string;
  occurrences: number;
};

function count(value: unknown): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0) throw new Error("面试统计异常");
  return value;
}

export async function fetchRoleInsights(signal: AbortSignal) {
  const data = await roleRequest("/v1/roles/insights", { signal: AbortSignal.any([signal, AbortSignal.timeout(10000)]) });
  if (!isRecord(data) || !Array.isArray(data.reports) || !Array.isArray(data.priorities) ||
      data.priorities.length > 3 || !isRecord(data.reasons)) throw new Error("岗位汇总格式异常");
  const reports = new Map<string, string>();
  for (const row of data.reports) {
    if (!isRecord(row) || !validId(row.role_id) || !validId(row.task_id) || reports.has(row.role_id)) throw new Error("报告关联异常");
    reports.set(row.role_id, "/research/" + row.task_id + "/report");
  }
  const priorities = data.priorities.map((row: unknown): PracticePriority => {
    if (!isRecord(row) || !validId(row.id) || !validId(row.role_id) || !revision(row.revision) ||
        !revision(row.occurrences) || typeof row.next_practice !== "string" || !row.next_practice.trim()) throw new Error("练习建议异常");
    return { id: row.id, role_id: row.role_id, next_practice: row.next_practice, revision: row.revision, occurrences: row.occurrences };
  });
  const reasons = Object.entries(data.reasons).map(([reason, amount]) => {
    if (!Object.hasOwn(rejectionReasons, reason)) throw new Error("复盘原因异常");
    return { label: rejectionReasons[reason as keyof typeof rejectionReasons], count: count(amount) };
  }).sort((a, b) => b.count - a.count);
  const applied = count(data.applied), interviewed = count(data.interviewed), offers = count(data.offers);
  const passed = count(data.passed), rejected = count(data.rejected), pending = count(data.pending);
  if (interviewed > applied || offers > passed || reasons.reduce((sum, item) => sum + item.count, 0) > rejected) {
    throw new Error("面试统计不一致");
  }
  return { applied, interviewed, offers, passed, rejected, pending, reports, priorities, reasons };
}

export type RoleInsights = Awaited<ReturnType<typeof fetchRoleInsights>>;
