import { API_CREDENTIALS, API_ORIGIN as ORIGIN } from "./api-credentials.ts";
import { sessionFetch } from "./session-fetch.ts";
const MAX_BYTES = 16 * 1024 * 1024;
export type PersonalExport = { blob: Blob; filename: string };

export class PersonalExportApiError extends Error {
  readonly status: number;
  readonly code: string;
  constructor(status: number, code = "") {
    super("个人数据导出未完成");
    this.status = status; this.code = code;
  }
}

function object(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

export async function requestPersonalExport(signal?: AbortSignal): Promise<PersonalExport> {
  const timeout = AbortSignal.timeout(40000);
  const response = await sessionFetch(ORIGIN + "/v1/privacy/export", {
    method: "POST", cache: "no-store", credentials: API_CREDENTIALS,
    signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
  });
  if (!response.ok) {
    let code = "";
    try {
      const body = await response.json();
      if (typeof body?.error?.code === "string" && /^[A-Z_]{1,80}$/.test(body.error.code)) code = body.error.code;
    } catch { /* Use the HTTP status when the service did not return JSON. */ }
    throw new PersonalExportApiError(response.status, code);
  }
  const invalid = () => new PersonalExportApiError(0, "INVALID_EXPORT");
  if (response.headers.get("content-type")?.split(";")[0]?.trim() !== "application/json") throw invalid();
  const blob = await response.blob();
  if (!blob.size || blob.size > MAX_BYTES) throw invalid();
  let data: unknown;
  try { data = JSON.parse(await blob.text()); } catch { throw invalid(); }
  if (!object(data) || data.schema_version !== "cr-personal-export-v1" ||
      data.scope !== "current_user_in_current_workspace" ||
      typeof data.snapshot_at !== "string" || !Number.isFinite(Date.parse(data.snapshot_at)) ||
      !object(data.sections) || !object(data.section_counts)) throw invalid();
  const sections = data.sections, counts = data.section_counts;
  if (!Object.keys(sections).length || Object.keys(sections).length !== Object.keys(counts).length ||
      Object.entries(sections).some(([key, rows]) => !Array.isArray(rows) || rows.length > 10000 || counts[key] !== rows.length)) throw invalid();
  return { blob, filename: "cr-personal-data.json" };
}

export function savePersonalExport(file: PersonalExport): void {
  const url = URL.createObjectURL(file.blob);
  const link = document.createElement("a");
  try {
    link.href = url; link.download = file.filename; link.hidden = true;
    document.body.append(link); link.click();
  } finally {
    link.remove();
    // Allow the browser to accept the download before releasing its in-memory URL.
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}

export function personalExportErrorMessage(cause: unknown): string {
  if (cause instanceof PersonalExportApiError) {
    if (cause.code === "INVALID_EXPORT") return "导出文件校验未通过，未开始下载。请重试。";
    if (cause.status === 413) return "数据超出单次导出上限，未生成文件。你仍可在报告页逐份导出。";
    if (cause.status === 429) return "已有导出正在生成，请稍后重试。";
    if (cause.status === 403) return "当前工作区访问未获允许，请检查本机身份与访问地址。";
    if (cause.status === 404) return "当前服务尚未启用个人数据导出，请检查服务版本和本机工作区配置。";
    if (cause.code === "PERSONAL_EXPORT_TIMEOUT") return "生成导出文件超时，未开始下载。请稍后重试。";
  }
  return "暂时无法导出个人数据，未开始下载。请检查服务连接后重试。";
}
