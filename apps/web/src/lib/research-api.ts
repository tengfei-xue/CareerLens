const API_ORIGIN = "http://127.0.0.1:8000";

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number) {
    super(`Research API returned ${status}`);
    this.status = status;
  }
}

export type ResearchStatus = {
  id: string;
  goal: string;
  status: string;
  current_run_id: string | null;
  version: number;
  cancel_requested: boolean;
  pause_requested: boolean;
  generation: number | null;
  run_status: string | null;
  error_code: string | null;
};

export type RequestIdentity = { taskId: string; goal: string; sourceUrls: string[] };
const TASK_STATUSES = new Set(["queued", "running", "paused", "succeeded", "partial", "failed", "cancelled"]);

export function resolveRequestIdentity(
  previous: RequestIdentity | null,
  goal: string,
  sourceUrls: string[],
  createId: () => string = () => crypto.randomUUID(),
  intent: "retry" | "new" = "retry",
): RequestIdentity {
  if (intent === "retry" && previous?.goal === goal &&
      JSON.stringify(previous.sourceUrls) === JSON.stringify(sourceUrls)) return previous;
  return { taskId: createId(), goal, sourceUrls: [...sourceUrls] };
}

type CreatedTask = { task_id: string; run_id: string; generation: number };
type Claim = { id: string; type: string; review_status: string; text: string; citation_ids: string[] };
export type ResearchReport = {
  body_json: { adapter: string; goal: string; claims: Claim[]; unknowns: string[] };
  citations: Array<{
    ordinal: number;
    source_id: string;
    source_version_id: string;
    chunk_id: string;
    quote: string;
    locator_json: Record<string, unknown>;
  }>;
};

async function request(path: string, init?: RequestInit): Promise<unknown> {
  const response = await fetch(`${API_ORIGIN}${path}`, { ...init, cache: "no-store" });
  if (!response.ok) throw new ApiError(response.status);
  return response.json();
}

function record(value: unknown): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) throw new Error("Invalid response");
  return value as Record<string, unknown>;
}

function string(value: unknown): value is string { return typeof value === "string"; }

export async function createResearchTask(taskId: string, goal: string, sourceUrls: string[]): Promise<CreatedTask> {
  const data = record(await request("/v1/research-tasks", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ task_id: taskId, goal, source_urls: sourceUrls }),
  }));
  if (!string(data.task_id) || !string(data.run_id) || typeof data.generation !== "number") throw new Error("Invalid response");
  return { task_id: data.task_id, run_id: data.run_id, generation: data.generation };
}

export async function fetchResearchStatus(taskId: string): Promise<ResearchStatus> {
  const data = record(await request(`/v1/research-tasks/${encodeURIComponent(taskId)}`));
  if (!string(data.id) || !string(data.goal) || !string(data.status) || !TASK_STATUSES.has(data.status)) {
    throw new Error("Invalid response");
  }
  return {
    id: data.id,
    goal: data.goal,
    status: data.status,
    current_run_id: string(data.current_run_id) ? data.current_run_id : null,
    version: typeof data.version === "number" ? data.version : 0,
    cancel_requested: data.cancel_requested === true,
    pause_requested: data.pause_requested === true,
    generation: typeof data.generation === "number" ? data.generation : null,
    run_status: string(data.run_status) ? data.run_status : null,
    error_code: string(data.error_code) ? data.error_code : null,
  };
}

export async function fetchResearchReport(taskId: string): Promise<ResearchReport> {
  const data = record(await request(`/v1/research-tasks/${encodeURIComponent(taskId)}/report`));
  const body = record(data.body_json);
  if (!string(body.adapter) || !string(body.goal) || !Array.isArray(body.claims) || !Array.isArray(body.unknowns) || !Array.isArray(data.citations)) {
    throw new Error("Invalid response");
  }
  const claims = body.claims.map((raw): Claim => {
    const claim = record(raw);
    if (!string(claim.id) || !string(claim.type) || !string(claim.review_status) || !string(claim.text) ||
        !Array.isArray(claim.citation_ids) || !claim.citation_ids.every(string)) throw new Error("Invalid response");
    return { id: claim.id, type: claim.type, review_status: claim.review_status, text: claim.text, citation_ids: claim.citation_ids };
  });
  const citations = data.citations.map((raw) => {
    const citation = record(raw);
    if (typeof citation.ordinal !== "number" || !string(citation.source_id) || !string(citation.source_version_id) ||
        !string(citation.chunk_id) || !string(citation.quote)) throw new Error("Invalid response");
    return { ordinal: citation.ordinal, source_id: citation.source_id, source_version_id: citation.source_version_id,
      chunk_id: citation.chunk_id, quote: citation.quote, locator_json: record(citation.locator_json) };
  });
  if (!body.unknowns.every(string)) throw new Error("Invalid response");
  return { body_json: { adapter: body.adapter, goal: body.goal, claims, unknowns: body.unknowns }, citations };
}
