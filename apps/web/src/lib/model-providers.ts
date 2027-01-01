// Mirrors CHAT_MODEL_ROUTES in packages/core/src/cr_core/research/model_providers.py.
// Adding a provider means one entry here plus the backend registry entry and its migration.
export const MODEL_ROUTES = [
  { provider: "deepseek", model: "deepseek-flash", endpoint_id: "deepseek-beta-chat-completions", label: "DeepSeek" },
  { provider: "zhipu", model: "glm-5.3-flash", endpoint_id: "zhipu-paas-chat-completions", label: "智谱" },
  { provider: "qiniu", model: "deepseek/deepseek-v4.1-flash-1017", endpoint_id: "qiniu-openai-chat-completions", label: "七牛云" },
  { provider: "qiniu", model: "deepseek/deepseek-v4.1-flash-1214", endpoint_id: "qiniu-openai-chat-completions", label: "七牛云" },
  // 用户在「设置 · 模型配置」里启用的自有服务：台账只记这条受审计路由，
  // 具体服务商、模型、地址与密钥在执行时才解析，不会写进方案。
  { provider: "custom", model: "byok-openai-compatible", endpoint_id: "byok-openai-compatible-chat-completions", label: "自定义服务" },
] as const;

type RegisteredRoute = (typeof MODEL_ROUTES)[number];

export type ModelRoute = {
  [Provider in RegisteredRoute["provider"]]: Pick<Extract<RegisteredRoute, { provider: Provider }>, "provider" | "model" | "endpoint_id">;
}[RegisteredRoute["provider"]];

export function modelRoute(provider: unknown, model: unknown, endpointId: unknown): ModelRoute | null {
  const route = MODEL_ROUTES.find(
    (candidate) => candidate.provider === provider && candidate.model === model && candidate.endpoint_id === endpointId,
  );
  return route ? { provider: route.provider, model: route.model, endpoint_id: route.endpoint_id } as ModelRoute : null;
}

export function providerLabel(provider: string): string {
  if (provider === "openai") return "OpenAI";
  if (provider === "qwen") return "通义千问";
  return MODEL_ROUTES.find((route) => route.provider === provider)?.label ?? provider;
}

export function formatMicroCny(value: number): string {
  return `¥${(value / 1_000_000).toFixed(6).replace(/0+$/, "").replace(/\.$/, "")}`;
}
