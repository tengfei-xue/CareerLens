import { API_CREDENTIALS, API_ORIGIN } from "./api-credentials.ts";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const PAGE_LIMIT = 20;
const MAX_RESPONSE_CHARS = 256 * 1024;
const STATUSES = new Set(["active", "expired", "closed", "processed", "possibly_sent"] as const);

export type ModelAuthorizationStatus = "active" | "expired" | "closed" | "processed" | "possibly_sent";
export type ModelAuthorization = {
  run_id: string;
  task_id: string;
  confirmed_at: string;
  expires_at: string;
  provider: string;
  model: string;
  purpose: string;
  data_categories: string[];
  status: ModelAuthorizationStatus;
};
export type ModelAuthorizationPage = {
  items: ModelAuthorization[];
  next_offset: number | null;
};

export class ModelAuthorizationsApiError extends Error {
  readonly status: number;

  constructor(status: number) {
    super("模型授权记录读取失败");
    this.status = status;
  }
}

function object(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function integer(value: unknown): value is number {
  return Number.isSafeInteger(value) && Number(value) >= 0;
}

function date(value: unknown): value is string {
  return typeof value === "string" &&
    /(?:Z|[+-]\d{2}:\d{2})$/.test(value) &&
    Number.isFinite(Date.parse(value));
}

function text(value: unknown, maxLength: number): value is string {
  return typeof value === "string" &&
    value.trim().length > 0 &&
    value.length <= maxLength &&
    !value.includes("\0");
}

function status(value: unknown): value is ModelAuthorizationStatus {
  return typeof value === "string" && STATUSES.has(value as ModelAuthorizationStatus);
}

function authorization(value: unknown): ModelAuthorization {
  if (!object(value) ||
      !text(value.run_id, 36) || !UUID.test(value.run_id) ||
      !text(value.task_id, 36) || !UUID.test(value.task_id) ||
      !date(value.confirmed_at) || !date(value.expires_at) ||
      !text(value.provider, 64) || !text(value.model, 160) ||
      !text(value.purpose, 160) || !status(value.status) ||
      !Array.isArray(value.data_categories) || value.data_categories.length > 32 ||
      value.data_categories.some((category) => !text(category, 80)) ||
      new Set(value.data_categories).size !== value.data_categories.length) {
    throw new ModelAuthorizationsApiError(0);
  }
  return {
    run_id: value.run_id,
    task_id: value.task_id,
    confirmed_at: value.confirmed_at,
    expires_at: value.expires_at,
    provider: value.provider,
    model: value.model,
    purpose: value.purpose,
    data_categories: [...value.data_categories],
    status: value.status,
  };
}

export async function fetchModelAuthorizations({
  offset = 0,
  limit = PAGE_LIMIT,
  signal,
}: {
  offset?: number;
  limit?: number;
  signal?: AbortSignal;
} = {}): Promise<ModelAuthorizationPage> {
  if (!integer(offset) || !integer(limit) || limit < 1 || limit > PAGE_LIMIT) {
    throw new ModelAuthorizationsApiError(0);
  }
  const params = new URLSearchParams({ offset: String(offset), limit: String(limit) });
  const timeout = AbortSignal.timeout(12000);
  const response = await fetch(`${API_ORIGIN}/v1/privacy/model-authorizations?${params}`, {
    cache: "no-store",
    credentials: API_CREDENTIALS,
    signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
  });
  if (!response.ok) throw new ModelAuthorizationsApiError(response.status);
  if (response.headers.get("content-type")?.split(";")[0]?.trim() !== "application/json") {
    throw new ModelAuthorizationsApiError(0);
  }

  let body: string;
  try {
    body = await response.text();
  } catch {
    throw new ModelAuthorizationsApiError(0);
  }
  if (body.length > MAX_RESPONSE_CHARS) throw new ModelAuthorizationsApiError(0);

  let data: unknown;
  try {
    data = JSON.parse(body);
  } catch {
    throw new ModelAuthorizationsApiError(0);
  }
  if (!object(data) || !Array.isArray(data.items) || data.items.length > limit ||
      !(data.next_offset === null || integer(data.next_offset) && data.next_offset >= offset + data.items.length && data.next_offset > offset)) {
    throw new ModelAuthorizationsApiError(0);
  }

  const items = data.items.map(authorization);
  if (new Set(items.map((item) => item.run_id)).size !== items.length) {
    throw new ModelAuthorizationsApiError(0);
  }
  return { items, next_offset: data.next_offset as number | null };
}

export function modelAuthorizationsErrorMessage(cause: unknown): string {
  if (cause instanceof ModelAuthorizationsApiError) {
    if (cause.status === 0) return "模型授权记录格式无法识别，请刷新后重试。";
    if (cause.status === 403) return "当前工作区身份无权查看模型授权记录。";
    if (cause.status === 404) return "当前服务尚未启用模型授权记录。";
    if (cause.status === 429) return "授权记录暂时繁忙，请稍后重试。";
  }
  return "暂时无法读取模型授权记录，请检查服务连接后重试。";
}
