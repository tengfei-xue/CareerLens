import assert from "node:assert/strict";
import test from "node:test";
import { applyProviderSave, fetchModelProviders, PROVIDER_IDS, ModelProviderApiError, type ModelProvider } from "./model-providers-api.ts";
import { AccountSettingsApiError } from "./account-settings-api.ts";
import { settingsErrorMessage } from "./settings-api-error.ts";

function provider(id: ModelProvider["provider"], enabled: boolean): ModelProvider {
  return {
    provider: id, label: id, enabled, base_url: null, models: [], active_model: null,
    has_api_key: false, api_key_masked: null, credential_source: "missing", revision: 1, updated_at: null,
  };
}

test("failed settings refresh still shows the saved provider and correct fallback", () => {
  const platform = provider("platform", true);
  const custom = provider("custom", false);
  const enabled = applyProviderSave({
    providers: [platform, custom, provider("openai", false)],
    active_provider: "platform", fallback_provider: "platform",
  }, { ...custom, enabled: true, revision: 2 });
  assert.equal(enabled.active_provider, "custom");
  assert.deepEqual(enabled.providers.map((item) => item.enabled), [false, true, false]);
  assert.equal(enabled.providers[1]?.revision, 2);
  assert.equal(applyProviderSave(enabled, provider("openai", false)).active_provider, "custom");
  const disabled = applyProviderSave(enabled, { ...custom, revision: 3 });
  assert.equal(disabled.active_provider, "platform");
  assert.deepEqual(disabled.providers.map((item) => item.enabled), [true, false, false]);
  assert.equal(platform.enabled, true);
});

test("account and model settings share safe error messages", () => {
  for (const ApiError of [ModelProviderApiError, AccountSettingsApiError]) {
    assert.equal(settingsErrorMessage(new ApiError(409, "CONFLICT", "需要刷新"), "重试"), "需要刷新");
    assert.equal(settingsErrorMessage(new ApiError(503, "UNAVAILABLE", "internal"), "重试"), "重试");
    assert.equal(settingsErrorMessage(new ApiError(422, "INVALID_REQUEST", "internal"), "重试"), "重试");
  }
  assert.equal(settingsErrorMessage(new Error("internal"), "重试"), "重试");
});

test("model settings retain the platform status across saves and reject ambiguous snapshots", async (t) => {
  const providers = PROVIDER_IDS.map((id) => provider(id, id === "platform"));
  const embedding = { status: "configured", model: "jina-embeddings-v5-text-small" };
  const data = { providers, embedding, preparation_policy: "missing" };
  let body: unknown = data;
  t.mock.method(globalThis, "fetch", async () => Response.json(body));
  const view = await fetchModelProviders();
  const saved = applyProviderSave(view, provider("custom", true));
  assert.deepEqual(saved.embedding, embedding);
  assert.equal(saved.preparation_policy, "missing");
  for (body of [
    { ...data, providers: providers.map(() => providers[0]) },
    { ...data, embedding: { ...embedding, status: "ok" } },
    { ...data, preparation_policy: false },
  ]) await assert.rejects(fetchModelProviders(), ModelProviderApiError);
  body = { providers };
  assert.equal((await fetchModelProviders()).embedding, undefined);
});
