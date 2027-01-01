import { SettingsApiError } from "./settings-api-error.ts";
import { API_CREDENTIALS, API_ORIGIN as ORIGIN } from "./api-credentials.ts";
import { readFetch } from "./read-retry.ts";
import { sessionFetch } from "./session-fetch.ts";

/* 后端 user_model_provider_settings 的 provider 枚举与内置地址都在服务端，
   前端不复制一份默认值，避免两处漂移。 */
export const PROVIDER_IDS = [
  "platform",
  "deepseek",
  "openai",
  "qwen",
  "zhipu",
  "custom",
] as const;

export type ProviderId = (typeof PROVIDER_IDS)[number];
export type CredentialSource = "user" | "environment" | "missing";

export type ModelProvider = {
  provider: ProviderId;
  label: string;
  enabled: boolean;
  base_url: string | null;
  models: string[];
  active_model: string | null;
  has_api_key: boolean;
  api_key_masked: string | null;
  credential_source: CredentialSource;
  revision: number;
  updated_at: string | null;
};

export type SavedProvider = ModelProvider & {
  deactivated?: Pick<ModelProvider, "provider" | "revision" | "updated_at">;
};

export type PreparationBudget = {
  status: "available" | "expired" | "blocked" | "pending" | "exhausted";
  request_limit: number;
  remaining: number;
  cost_limit_micro: number;
  held_cost_micro: number;
  per_request_micro: number;
  expires_at: string;
};

type ConfigurationStatus = "configured" | "missing" | "invalid";

export type ModelProvidersView = {
  embedding?: { status: ConfigurationStatus; model: string | null };
  preparation_budget?: PreparationBudget;
  preparation_policy?: ConfigurationStatus | "offline";
  providers: ModelProvider[];
  active_provider: ProviderId;
  fallback_provider: ProviderId;
};

/* api_key 传空串是后端约定的「保留已存密钥」哨兵；省略则完全不碰密钥。 */
export type SaveModelProviderInput = {
  enabled: boolean;
  base_url?: string | null;
  api_key?: string;
  models?: string[];
  active_model?: string | null;
  expected_revision?: number;
  expected_active_provider?: ProviderId;
};

export type ProbeInput = {
  base_url?: string | null;
  api_key?: string;
};

export type ProbeOutcome = {
  ok: boolean;
  code: string;
  message: string;
  upstream_status: number | null;
  models_count: number;
};

export class ModelProviderApiError extends SettingsApiError {
  constructor(status: number, code = "", message = "模型服务商请求未完成") {
    super(status, code, message);
    this.name = "ModelProviderApiError";
  }
}

function object(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function isProviderId(value: unknown): value is ProviderId {
  return typeof value === "string" && (PROVIDER_IDS as readonly string[]).includes(value);
}

function parseProvider(value: unknown): ModelProvider {
  if (!object(value) || !isProviderId(value.provider) || typeof value.label !== "string" ||
      typeof value.enabled !== "boolean" || !Array.isArray(value.models) ||
      !Number.isSafeInteger(value.revision) || (value.revision as number) < 0) {
    throw new ModelProviderApiError(0, "INVALID_PROVIDER", "模型服务商数据格式无法识别");
  }
  return {
    provider: value.provider,
    label: value.label,
    enabled: value.enabled,
    base_url: typeof value.base_url === "string" ? value.base_url : null,
    models: value.models.filter((item): item is string => typeof item === "string"),
    active_model: typeof value.active_model === "string" ? value.active_model : null,
    has_api_key: value.has_api_key === true,
    api_key_masked: typeof value.api_key_masked === "string" ? value.api_key_masked : null,
    credential_source: value.credential_source === "user" || value.credential_source === "environment"
      ? value.credential_source
      : "missing",
    revision: value.revision as number,
    updated_at: typeof value.updated_at === "string" ? value.updated_at : null,
  };
}

async function fail(response: Response): Promise<ModelProviderApiError> {
  let code = "";
  let message = "模型服务商请求未完成";
  try {
    const data: unknown = await response.json();
    if (object(data) && object(data.error)) {
      if (typeof data.error.code === "string" && /^[A-Z_]{1,80}$/.test(data.error.code)) code = data.error.code;
      /* 后端已把错误码翻成人话，直接透出，不在前端再写一套映射。 */
      if (typeof data.error.message === "string" && data.error.message.trim()) message = data.error.message;
    }
  } catch { /* 非 JSON 响应退回状态码。 */ }
  return new ModelProviderApiError(response.status, code, message);
}

async function send(path: string, init: RequestInit): Promise<Response> {
  const timeout = AbortSignal.timeout(20000);
  const response = await sessionFetch(ORIGIN + path, {
    cache: "no-store", credentials: API_CREDENTIALS, signal: timeout, ...init,
  });
  if (!response.ok) throw await fail(response);
  return response;
}

function isConfigurationStatus(value: unknown): value is ConfigurationStatus {
  return value === "configured" || value === "missing" || value === "invalid";
}

function parseBudget(value: unknown): PreparationBudget | undefined {
  if (value === undefined) return;
  if (!object(value) || typeof value.status !== "string" ||
      !["available", "expired", "blocked", "pending", "exhausted"].includes(value.status) ||
      typeof value.expires_at !== "string" || !Number.isFinite(Date.parse(value.expires_at)) ||
      ![value.request_limit, value.remaining, value.cost_limit_micro, value.held_cost_micro, value.per_request_micro]
        .every((n) => typeof n === "number" && Number.isSafeInteger(n) && n >= 0)) {
    throw new ModelProviderApiError(0, "INVALID_BUDGET", "面试预算数据格式无法识别");
  }
  return value as PreparationBudget;
}

export async function fetchModelProviders(): Promise<ModelProvidersView> {
  const response = await readFetch(ORIGIN + "/v1/settings/model-providers", {
    cache: "no-store", credentials: API_CREDENTIALS,
  });
  if (!response.ok) throw await fail(response);
  const data: unknown = await response.json();
  if (!object(data) || !Array.isArray(data.providers)) {
    throw new ModelProviderApiError(0, "INVALID_PROVIDERS", "模型服务商数据格式无法识别");
  }
  const providers = data.providers.map(parseProvider);
  const { embedding, preparation_policy } = data;
  if (providers.length !== PROVIDER_IDS.length ||
      new Set(providers.map((item) => item.provider)).size !== PROVIDER_IDS.length ||
      (preparation_policy !== undefined && preparation_policy !== "offline" && !isConfigurationStatus(preparation_policy))) {
    throw new ModelProviderApiError(0, "INVALID_PROVIDERS", "模型服务商数据格式无法识别");
  }
  let retrieval: ModelProvidersView["embedding"];
  if (embedding !== undefined) {
    if (!object(embedding) || !isConfigurationStatus(embedding.status) ||
        (embedding.model !== null && typeof embedding.model !== "string")) {
      throw new ModelProviderApiError(0, "INVALID_PROVIDERS", "检索模型数据格式无法识别");
    }
    retrieval = { status: embedding.status, model: embedding.model };
  }
  return {
    providers,
    embedding: retrieval,
    preparation_budget: parseBudget(data.preparation_budget),
    preparation_policy,
    active_provider: isProviderId(data.active_provider) ? data.active_provider : "platform",
    fallback_provider: isProviderId(data.fallback_provider) ? data.fallback_provider : "platform",
  };
}

// A completed save is authoritative even if the following list refresh fails.
export function applyProviderSave(view: ModelProvidersView, saved: SavedProvider): ModelProvidersView {
  const { deactivated, ...provider } = saved;
  const active = saved.enabled ? saved.provider
    : view.active_provider === saved.provider ? view.fallback_provider : view.active_provider;
  return {
    ...view,
    active_provider: active,
    providers: view.providers.map((item) => ({
      ...(item.provider === saved.provider ? provider : item),
      ...(item.provider === deactivated?.provider ? deactivated : {}),
      enabled: item.provider === active,
    })),
  };
}

export async function saveModelProvider(
  provider: ProviderId,
  input: SaveModelProviderInput,
): Promise<SavedProvider> {
  const response = await send(`/v1/settings/model-providers/${provider}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  const data: unknown = await response.json();
  const saved = parseProvider(data);
  const previous = object(data) ? data.deactivated : undefined;
  if (object(previous) && isProviderId(previous.provider) && previous.provider !== saved.provider &&
      typeof previous.revision === "number" && Number.isSafeInteger(previous.revision) && previous.revision > 0 &&
      typeof previous.updated_at === "string") {
    return { ...saved, deactivated: {
      provider: previous.provider, revision: previous.revision, updated_at: previous.updated_at,
    } };
  }
  return saved;
}

export async function testModelProvider(provider: ProviderId, input: ProbeInput = {}): Promise<ProbeOutcome> {
  const response = await send(`/v1/settings/model-providers/${provider}/test`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  const data: unknown = await response.json();
  if (!object(data) || typeof data.ok !== "boolean" || typeof data.message !== "string") {
    throw new ModelProviderApiError(0, "INVALID_PROBE", "检测结果格式无法识别");
  }
  return {
    ok: data.ok,
    code: typeof data.code === "string" ? data.code : "",
    message: data.message,
    upstream_status: typeof data.upstream_status === "number" ? data.upstream_status : null,
    models_count: Number.isSafeInteger(data.models_count) ? (data.models_count as number) : 0,
  };
}

export async function fetchProviderModels(provider: ProviderId, input?: ProbeInput): Promise<string[]> {
  const response = input
    ? await send(`/v1/settings/model-providers/${provider}/models`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(input),
      })
    : await readFetch(ORIGIN + `/v1/settings/model-providers/${provider}/models`, {
        cache: "no-store", credentials: API_CREDENTIALS,
      });
  if (!response.ok) throw await fail(response);
  const data: unknown = await response.json();
  if (!object(data) || !Array.isArray(data.models)) {
    throw new ModelProviderApiError(0, "INVALID_MODELS", "模型列表格式无法识别");
  }
  return data.models.filter((item): item is string => typeof item === "string");
}
