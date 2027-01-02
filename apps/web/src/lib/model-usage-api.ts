import { API_CREDENTIALS, API_ORIGIN } from "./api-credentials.ts";
import { readFetch } from "./read-retry.ts";

export const usageLabels = {
  RESERVED: "已预留", UNKNOWN: "结果待核对", REPORTED: "用量已上报，待核对", RECONCILED: "已结算",
};
export type UsageItem = {
  task_id: string; run_id: string; operation_id: string; created_at: string;
  provider: string; model: string; cost_status: keyof typeof usageLabels;
  held_cost_micro: string; reported_estimate_micro: string | null; invoice_cost_micro: string | null;
  reported_input_tokens: number | null; reported_output_tokens: number | null;
};
export type UsagePage = {
  summary: { requests: number; pending: number; held_micro: string; settled_micro: string };
  items: UsageItem[]; offset: number;
};
export const USAGE_PAGE_SIZE = 10;

const uuid = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;
function amount(value: unknown): value is string {
  return typeof value === "string" && /^(0|[1-9][0-9]{0,37})$/.test(value);
}
function count(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}
function validItem(row: UsageItem) {
  if (!row || !Object.hasOwn(usageLabels, row.cost_status) || !amount(row.held_cost_micro) ||
    ![row.task_id, row.run_id, row.operation_id].every((id) => typeof id === "string" && uuid.test(id)) ||
    ![row.model, row.provider].every((v) => typeof v === "string" && v.length > 0 && v.length <= 64) ||
    typeof row.created_at !== "string" || !Number.isFinite(Date.parse(row.created_at))) return false;
  const reported = row.reported_estimate_micro !== null;
  if (reported && !amount(row.reported_estimate_micro) || !reported && row.cost_status === "REPORTED") return false;
  if (![row.reported_input_tokens, row.reported_output_tokens].every((v) => reported ? count(v) : v === null)) return false;
  return row.cost_status === "RECONCILED"
    ? row.held_cost_micro === "0" && amount(row.invoice_cost_micro) : row.invoice_cost_micro === null;
}

export async function fetchModelUsage(offset: number, signal: AbortSignal): Promise<UsagePage> {
  if (!count(offset)) throw new Error("页码无效");
  const response = await readFetch(`${API_ORIGIN}/v1/privacy/model-usage?limit=${USAGE_PAGE_SIZE}&offset=${offset}`, {
    cache: "no-store", credentials: API_CREDENTIALS, signal: AbortSignal.any([signal, AbortSignal.timeout(15000)]),
  });
  if (!response.ok) throw new Error("读取用量失败");
  const page: UsagePage = await response.json();
  const summary = page?.summary;
  if (!summary || !count(summary.requests) || !count(summary.pending) || summary.pending > summary.requests ||
      !amount(summary.held_micro) || !amount(summary.settled_micro) || page.offset !== offset ||
      !Array.isArray(page.items) || page.items.length !== Math.max(0, Math.min(summary.requests - offset, USAGE_PAGE_SIZE)) ||
      !page.items.every(validItem)) throw new Error("用量格式无效");
  return page;
}

export function usageMoney(micro: string): string {
  const digits = micro.padStart(7, "0");
  return `¥${digits.slice(0, -6)}.${digits.slice(-6)}`;
}

export function usageReceipt(row: UsageItem) {
  const { task_id, run_id, operation_id, created_at, provider, model, cost_status, held_cost_micro,
    reported_estimate_micro, invoice_cost_micro, reported_input_tokens, reported_output_tokens } = row;
  const receipt = { currency: "CNY", task_id, run_id, operation_id, created_at, provider, model, cost_status,
    held_cost_micro, reported_estimate_micro, invoice_cost_micro, reported_input_tokens, reported_output_tokens };
  return {
    blob: new Blob([JSON.stringify(receipt, null, 2)], { type: "application/json" }),
    filename: `model-usage-${operation_id}.json`,
  };
}
