"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AlertCircle, CheckCircle2, Eye, EyeOff, Loader2, Plus, RefreshCw, X } from "lucide-react";
import { cn } from "../ui/lib/utils";
import { useGuardRequest, useUnsavedGuard } from "./unsaved-guard";
import {
  fetchModelProviders,
  ModelProviderApiError,
  fetchProviderModels,
  saveModelProvider,
  testModelProvider,
  type ModelProvider,
  type ModelProvidersView,
  type PreparationBudget,
  type SavedProvider,
  type ProbeOutcome,
  type ProviderId,
  applyProviderSave,
} from "../../lib/model-providers-api";
import { formatMicroCny } from "../../lib/model-providers";
import { useSettingsToast } from "./settings-toast";
import { settingsErrorMessage } from "../../lib/settings-api-error";
import { SaveButton, Toggle, CARD, BTN_SECONDARY, HINT, HAIRLINE, DIVIDE, INPUT } from "./settings-controls";

/* 细滚动条：Firefox 走 scrollbar-width，Chromium 走伪元素；默认的粗灰条会压在圆角边缘上。 */
const THIN_SCROLL = "[scrollbar-width:thin] [scrollbar-color:rgba(15,23,42,0.16)_transparent] [&::-webkit-scrollbar]:w-1.5 [&::-webkit-scrollbar-track]:bg-transparent [&::-webkit-scrollbar-thumb]:rounded-full [&::-webkit-scrollbar-thumb]:bg-slate-900/15";

function BudgetRows({ budget }: { budget: PreparationBudget }) {
  const status = { available: "可用", pending: "尚未生效", blocked: "已停用", expired: "已到期", exhausted: "已用完" };
  return <>
    <dt>面试额度</dt>
    <dd className="m-0 text-slate-900">
      {budget.status === "available" ? <>{budget.remaining} / {budget.request_limit} 次可用</> : status[budget.status]}
      {" · "}{new Date(budget.expires_at).toLocaleString("zh-CN")} 到期
    </dd>
    <dt>预算上限</dt>
    <dd className="m-0 text-slate-900">
      单次 {formatMicroCny(budget.per_request_micro)} · 总计 {formatMicroCny(budget.cost_limit_micro)}
      {budget.held_cost_micro > 0 && <> · 待核对预留 {formatMicroCny(budget.held_cost_micro)}</>}
    </dd>
  </>;
}

export default function ModelSettings() {
  const [view, setView] = useState<ModelProvidersView | null>(null);
  const [selected, setSelected] = useState<ProviderId>("platform");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const busy = useRef(false);
  const guardRequest = useGuardRequest();

  const load = useCallback(async () => {
    if (busy.current) return;
    busy.current = true; setLoading(true); setError(null);
    try { setView(await fetchModelProviders()); }
    catch (cause) {
      setError(settingsErrorMessage(cause, "暂时无法读取模型服务商配置，请检查服务连接后重试。"));
    } finally { busy.current = false; setLoading(false); }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const current: ModelProvider | null = view?.providers.find((item) => item.provider === selected) ?? null;

  if (loading) {
    return (
      <section className={cn(CARD, "p-6")}>
        <p className="m-0 flex items-center gap-2 text-[13px] text-slate-500" role="status">
          <Loader2 className="size-4 animate-spin" aria-hidden="true" />正在读取模型服务商配置…
        </p>
      </section>
    );
  }

  if (error || !view || !current) {
    return (
      <section className={cn(CARD, "p-6")}>
        <p className="m-0 text-[13px] text-rose-600" role="alert">{error ?? "模型服务商配置暂不可用。"}</p>
        <button type="button" onClick={() => void load()} className={cn(BTN_SECONDARY, "mt-3 h-9 px-4")}>重新读取</button>
      </section>
    );
  }

  return (
    <section className={cn(CARD, "overflow-hidden")}>
      <div className="grid min-h-[420px] grid-cols-1 md:grid-cols-[224px_minmax(0,1fr)]">
        <div className={cn("space-y-1 border-b bg-[#fafbfc] p-3 md:border-b-0 md:border-r", HAIRLINE)}>
          <div className="px-2.5 pb-1 pt-1.5 text-[11px] font-semibold text-slate-400">服务商</div>
          <div className="px-2.5 pb-1.5 text-[11px] leading-[1.5] whitespace-nowrap text-slate-400">「使用中」为当前全局生效</div>
          {view.providers.map((item) => (
            <button
              key={item.provider}
              type="button"
              onClick={() => { if (item.provider !== selected) guardRequest(() => setSelected(item.provider)); }}
              className={cn(
                "flex w-full cursor-pointer items-center justify-between gap-2 rounded-[10px] border-0 bg-transparent px-3 py-[9px] text-left text-[13px] font-medium text-slate-600 transition-colors duration-[120ms] hover:bg-slate-900/[0.04] hover:text-slate-900",
                item.provider === selected && "bg-[#eff6ff] font-semibold text-[#0058db]",
              )}
            >
              <span className="truncate">{item.label}</span>
              {/* 绿点只表示「当前全局生效」，与右栏的启用开关不是一回事。 */}
              {item.provider === view.active_provider ? (
                <span className="flex shrink-0 items-center gap-1.5" title="当前全局生效的服务商">
                  <span className="text-[10.5px] font-medium text-emerald-700">使用中</span>
                  <span className="size-2 rounded-full bg-emerald-500" aria-hidden="true" />
                </span>
              ) : null}
            </button>
          ))}
        </div>

        <ProviderEditor
          key={current.provider + ":" + current.revision}
          current={current}
          view={view}
          onReload={() => guardRequest(() => void load())}
          onSaved={(saved, refreshed) => setView(refreshed ?? applyProviderSave(view, saved))}
        />
      </div>
    </section>
  );
}

const configurationText = { configured: "已配置", missing: "未配置", invalid: "配置无效" };
const policyText = { ...configurationText, missing: "未配置，可用基础方案", offline: "离线模式" };

function ProviderEditor({ current, view, onSaved, onReload }: {
  onReload: () => void;
  view: ModelProvidersView;
  current: ModelProvider;
  onSaved: (saved: SavedProvider, refreshed: ModelProvidersView | null) => void;
}) {
  const selected = current.provider;
  const [draftKey, setDraftKey] = useState("");
  const [showKey, setShowKey] = useState(false);
  const [draftUrl, setDraftUrl] = useState(current.base_url ?? "");
  const [editingUrl, setEditingUrl] = useState(selected === "custom");
  const [draftModels, setDraftModels] = useState(current.models);
  const [draftActive, setDraftActive] = useState(current.active_model);
  const [draftEnabled, setDraftEnabled] = useState(current.enabled);
  const [newModel, setNewModel] = useState("");
  const [modelQuery, setModelQuery] = useState("");

  const [probing, setProbing] = useState(false);
  const [probe, setProbe] = useState<ProbeOutcome | null>(null);
  const [probeError, setProbeError] = useState<string | null>(null);
  const [fetchingModels, setFetchingModels] = useState(false);
  const [modelsError, setModelsError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const showToast = useSettingsToast();

  /* 检测、获取模型、保存共用一条反馈通道：任何一次操作开始前都清掉上一条，
     避免「连接成功」和「保存失败」同时挂在页面上。 */
  const lookup = useRef(0);
  function clearFeedback() {
    lookup.current += 1;
    setProbing(false); setFetchingModels(false);
    setConflict(false);
    setProbe(null); setProbeError(null); setModelsError(null); setSaveError(null);
  }

  /* 改动草稿后不能再挂着保存失败，否则和未保存改动自相矛盾。 */
  function markEdited() {
    if (!conflict) setSaveError(null);
  }

  const isPlatform = selected === "platform";

  /* 草稿回退到后端最后一次读到的状态；还原后不留「已保存」也不留错误。 */
  function revert() {
    setDraftKey(""); setShowKey(false);
    setDraftUrl(current.base_url ?? "");
    setEditingUrl(current.provider === "custom");
    setDraftModels([...current.models]);
    setDraftActive(current.active_model);
    setDraftEnabled(current.enabled);
    setNewModel(""); setModelQuery("");
    clearFeedback();
  }

  /* 只有真正改了东西才允许保存；只展开地址、只切显隐都不算改动。 */
  const fieldsChanged =
    draftKey.trim() !== "" ||
    draftUrl.trim() !== (current.base_url ?? "").trim() ||
    draftModels.length !== current.models.length ||
    [...draftModels].sort().join("\n") !== [...current.models].sort().join("\n") ||
    draftActive !== current.active_model;
  const dirty = fieldsChanged || draftEnabled !== current.enabled;

  const query = modelQuery.trim().toLowerCase();
  const visibleModels = query ? draftModels.filter((model) => model.toLowerCase().includes(query)) : draftModels;

  async function runProbe() {
    if (probing || saving || isPlatform) return;
    clearFeedback();
    setProbing(true);
    const request = lookup.current;
    try {
      const outcome = await testModelProvider(selected, {
        ...(draftUrl.trim() ? { base_url: draftUrl.trim() } : {}),
        ...(draftKey.trim() ? { api_key: draftKey.trim() } : {}),
      });
      if (request === lookup.current) setProbe(outcome);
    } catch (cause) {
      if (request === lookup.current) setProbeError(settingsErrorMessage(cause, "检测未完成，请检查服务连接后重试。"));
    } finally { if (request === lookup.current) setProbing(false); }
  }

  async function loadModels() {
    if (fetchingModels || saving || isPlatform) return;
    clearFeedback();
    setFetchingModels(true);
    const request = lookup.current;
    try {
      const models = await fetchProviderModels(selected, {
        ...(draftUrl.trim() ? { base_url: draftUrl.trim() } : {}),
        ...(draftKey.trim() ? { api_key: draftKey.trim() } : {}),
      });
      if (request !== lookup.current) return;
      setDraftModels((previous) => Array.from(new Set([...previous, ...models])));
      setDraftActive((previous) => previous ?? models[0] ?? null);
      markEdited();
    } catch (cause) {
      if (request === lookup.current) setModelsError(settingsErrorMessage(cause, "模型列表获取未完成，请检查服务连接后重试。"));
    } finally { if (request === lookup.current) setFetchingModels(false); }
  }

  function addManualModel() {
    const value = newModel.trim();
    if (!value || !/^[\x21-\x7e]{1,200}$/.test(value)) return;
    setDraftModels((previous) => (previous.includes(value) ? previous : [...previous, value]));
    setDraftActive(value); setNewModel(""); markEdited();
  }

  function removeModel(model: string) {
    setDraftModels((previous) => previous.filter((item) => item !== model));
    setDraftActive((previous) => (previous === model ? null : previous));
    markEdited();
  }

  async function persist(enabledOverride?: boolean, successToast = "模型配置已保存"): Promise<boolean> {
    if (saving) return false;
    const enabled = enabledOverride ?? draftEnabled;
    /* 开关变化先 setState 再立即保存，这次调用拿到的还是旧闭包，所以按目标值单独判断改动。 */
    if (!fieldsChanged && enabled === current.enabled) return false;
    setSaving(true); clearFeedback();
    try {
      const saved = await saveModelProvider(selected, {
        enabled,
        base_url: isPlatform ? null : (draftUrl.trim() || null),
        /* 空串是后端约定的「保留已存密钥」哨兵，只在用户真的填了新密钥时才带值。 */
        ...(draftKey.trim() ? { api_key: draftKey.trim() } : {}),
        models: draftModels,
        active_model: draftActive,
        expected_revision: current.revision,
        expected_active_provider: view.active_provider,
      });
      /* 启用一家会自动停用其他家，左侧状态点必须以后端为准，所以保存后重新读一次列表。 */
      let refreshed: ModelProvidersView | null = null;
      try { refreshed = await fetchModelProviders(); }
      catch { /* 读不回最新列表时，按后端「启用即停用其他」的约定在本地同步。 */ }
      onSaved(saved, refreshed);
      setDraftKey(""); setShowKey(false);
      showToast(successToast);
      return true;
    } catch (cause) {
      setConflict(cause instanceof ModelProviderApiError && cause.status === 409);
      setSaveError(settingsErrorMessage(cause, "保存未完成，请检查服务连接后重试。"));
      return false;
    } finally { setSaving(false); }
  }

  function save(): Promise<boolean> {
    return persist();
  }

  /* 「设为默认」不是第二个需要再点保存的草稿：切换开关就直接保存并生效，
     保存成功后以服务端返回的 active_provider 为准刷新左侧「使用中」。 */
  function toggleDefault(next: boolean) {
    if (saving) return;
    setDraftEnabled(next); markEdited();
    void persist(next, next ? `已将「${current.label}」设为默认服务商` : `已停用「${current.label}」，回退到平台默认`).then((saved) => {
      if (!saved) setDraftEnabled(current.enabled);
    });
  }

  useUnsavedGuard({ dirty, saving, save, revert });

  return (
    <div className="flex flex-col justify-between gap-6 p-6">
      <fieldset disabled={saving} className="m-0 min-w-0 border-0 space-y-5">
        <div className="flex items-center justify-between gap-4">
          <div className="min-w-0">
            <h2 className="m-0 text-[16px] font-semibold text-slate-900">{current.label}</h2>
            <p className={cn(HINT, "mt-0.5")}>
              {isPlatform
                ? current.has_api_key ? "平台密钥已配置" : "平台密钥未配置"
                : current.provider === "custom"
                  ? "支持任意 OpenAI 兼容接口地址。"
                  : "使用你自己的 API Key，生成报告时优先调用。"}
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-2.5">
            <span className="text-[12px] text-slate-500">设为默认</span>
            <Toggle
              checked={draftEnabled}
              onChange={toggleDefault}
              disabled={saving || conflict || (isPlatform && current.enabled)}
              label={`把${current.label}设为默认服务商`}
            />
          </div>
        </div>

        {isPlatform ? (
          <dl className={cn("m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-3 rounded-xl border bg-[#fafbfc] p-4 text-[13px] text-slate-600", HAIRLINE)}>
            <dt>对话模型</dt>
            <dd className="m-0 break-all text-slate-900">{current.active_model ?? "未指定"}</dd>
            {view.embedding && (
              <>
                <dt>检索模型</dt>
                <dd className="m-0 break-all text-slate-900">
                  {view.embedding.model === "local" ? "本地模型" : view.embedding.model}
                  {view.embedding.model ? " · " : ""}{configurationText[view.embedding.status]}
                </dd>
              </>
            )}
            {view.preparation_policy && (
              <>
                <dt>面试模型策略</dt>
                <dd className="m-0 text-slate-900">{policyText[view.preparation_policy]}</dd>
              </>
            )}
            {view.preparation_budget && <BudgetRows budget={view.preparation_budget} />}
          </dl>
        ) : (
          <>
            <div className={cn("space-y-1.5 border-t pt-1", HAIRLINE)}>
              <div className="flex items-center justify-between pt-3">
                <label htmlFor="provider-key" className="text-[12.5px] font-medium text-slate-700">API 密钥</label>
                <span className="text-[11px] text-slate-400">加密保存，不明文回传</span>
              </div>
              <div className="flex items-center gap-2">
                <div className="relative min-w-0 flex-1">
                  <input
                    id="provider-key"
                    type={showKey ? "text" : "password"}
                    value={draftKey}
                    autoComplete="off"
                    onChange={(event) => { setDraftKey(event.target.value); clearFeedback(); }}
                    placeholder={current.has_api_key ? (current.api_key_masked ?? "已保存密钥，留空则保持不变") : "输入 API Key（如 sk-...）"}
                    className={cn(INPUT, "h-10 pr-10 font-mono text-[13px]")}
                  />
                  <button
                    type="button"
                    onClick={() => setShowKey((value) => !value)}
                    aria-label={showKey ? "隐藏密钥" : "显示密钥"}
                    className="absolute right-2.5 top-1/2 -translate-y-1/2 cursor-pointer border-0 bg-transparent p-1 text-slate-400 hover:text-slate-700"
                  >
                    {showKey ? <EyeOff className="size-4" aria-hidden="true" /> : <Eye className="size-4" aria-hidden="true" />}
                  </button>
                </div>
                <button
                  type="button"
                  onClick={() => void runProbe()}
                  disabled={probing || saving}
                  title="验证密钥与接口连通性，不会改动已保存的配置"
                  className={cn(BTN_SECONDARY, "h-10 shrink-0 px-4")}
                >
                  {probing ? <><Loader2 className="size-3.5 animate-spin" aria-hidden="true" />检测中</> : "检测"}
                </button>
              </div>
              {current.has_api_key ? (
                <p className="m-0 pt-0.5 text-[11.5px] text-slate-400">
                  {current.credential_source === "environment" ? "当前使用部署环境配置的密钥。" : "已保存密钥，留空表示保持不变。"}
                </p>
              ) : null}
              {probe?.ok ? (
                <p className="m-0 flex items-center gap-1 pt-0.5 text-[12px] text-emerald-700" role="status">
                  <CheckCircle2 className="size-3.5 shrink-0" aria-hidden="true" />{probe.message}
                  {probe.models_count ? `（可用模型 ${probe.models_count} 个）` : ""}
                </p>
              ) : null}
              {probe && !probe.ok ? (
                <p className="m-0 flex items-center gap-1 pt-0.5 text-[12px] text-rose-600" role="alert">
                  <AlertCircle className="size-3.5 shrink-0" aria-hidden="true" />{probe.message}
                </p>
              ) : null}
              {probeError ? (
                <p className="m-0 flex items-center gap-1 pt-0.5 text-[12px] text-rose-600" role="alert">
                  <AlertCircle className="size-3.5 shrink-0" aria-hidden="true" />{probeError}
                </p>
              ) : null}
            </div>

            <div className="space-y-1.5">
              <div className="flex items-center justify-between">
                <label htmlFor="provider-url" className="text-[12.5px] font-medium text-slate-700">API 地址</label>
                {current.provider !== "custom" ? (
                  <button
                    type="button"
                    onClick={() => setEditingUrl((value) => !value)}
                    className="cursor-pointer border-0 bg-transparent p-0 text-[11.5px] text-[#0066ff] hover:underline"
                  >
                    {editingUrl ? "收起" : "修改地址"}
                  </button>
                ) : null}
              </div>
              {editingUrl || current.provider === "custom" ? (
                <input
                  id="provider-url"
                  type="url"
                  value={draftUrl}
                  onChange={(event) => { setDraftUrl(event.target.value); clearFeedback(); }}
                  placeholder="https://api.example.com/v1"
                  className={cn(INPUT, "h-10 font-mono text-[13px]")}
                />
              ) : (
                <div className={cn("truncate rounded-lg border bg-[#fafbfc] px-3 py-2 font-mono text-[12.5px] text-slate-500", HAIRLINE)}>
                  {draftUrl || "未设置"}
                </div>
              )}
            </div>

            <div className={cn("space-y-2.5 border-t pt-1", HAIRLINE)}>
              <div className="flex items-center justify-between gap-2 pt-3">
                <span className="text-[12.5px] font-medium text-slate-700">模型列表</span>
                <button
                  type="button"
                  onClick={() => void loadModels()}
                  disabled={fetchingModels || saving}
                  title="向上游刷新可用模型，追加到下方列表"
                  className="inline-flex cursor-pointer items-center gap-1 border-0 bg-transparent p-0 text-[12.5px] font-medium text-[#0066ff] hover:underline disabled:pointer-events-none disabled:opacity-45"
                >
                  <RefreshCw className={cn("size-3.5", fetchingModels && "animate-spin")} aria-hidden="true" />
                  {fetchingModels ? "获取中…" : "获取模型列表"}
                </button>
              </div>
              <p className="m-0 text-[11.5px] text-slate-400">「检测」只验证密钥与连通性；「获取模型列表」才会刷新可用模型。</p>
              {modelsError ? (
                <p className="m-0 flex items-center gap-1 text-[12px] text-rose-600" role="alert">
                  <AlertCircle className="size-3.5 shrink-0" aria-hidden="true" />{modelsError}
                </p>
              ) : null}

              {draftModels.length ? (
                <div className="mt-2 space-y-2.5">
                  {draftModels.length >= 6 ? (
                    <input
                      type="search"
                      value={modelQuery}
                      onChange={(event) => setModelQuery(event.target.value)}
                      placeholder="筛选模型…"
                      aria-label="筛选模型"
                      className={cn(INPUT, "h-9 text-[12.5px]")}
                    />
                  ) : null}
                  <div className={cn("max-h-[260px] divide-y overflow-y-auto rounded-xl border", DIVIDE, HAIRLINE, THIN_SCROLL)}>
                    {visibleModels.length ? visibleModels.map((model) => {
                    const active = draftActive === model;
                    return (
                      <div key={model} className="flex items-center justify-between gap-2 bg-white px-3.5 py-2.5">
                        <button
                          type="button"
                          onClick={() => { setDraftActive(model); markEdited(); }}
                          className="flex min-w-0 cursor-pointer items-center gap-2.5 border-0 bg-transparent p-0 text-left"
                        >
                          <span className={cn("flex size-3.5 shrink-0 items-center justify-center rounded-full border", active ? "border-[#0066ff]" : "border-slate-300")}>
                            {active ? <span className="size-2 rounded-full bg-[#0066ff]" /> : null}
                          </span>
                          <span className={cn("truncate font-mono text-[12.5px]", active ? "font-medium text-slate-900" : "text-slate-600")}>{model}</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => removeModel(model)}
                          aria-label={`移除模型 ${model}`}
                          className="cursor-pointer border-0 bg-transparent p-1 text-slate-300 hover:text-rose-500"
                        >
                          <X className="size-3.5" aria-hidden="true" />
                        </button>
                      </div>
                    );
                    }) : (
                      <p className="m-0 bg-white px-3.5 py-3 text-[12.5px] text-slate-400">没有匹配「{modelQuery.trim()}」的模型。</p>
                    )}
                  </div>
                </div>
              ) : (
                <div className={cn("rounded-xl border border-dashed bg-[#fafbfc] px-3.5 py-3 text-[12.5px] text-slate-400", HAIRLINE)}>
                  暂无模型，点击右上「获取模型列表」或在下方手动添加。
                </div>
              )}

              <div className="flex items-center gap-2">
                <input
                  type="text"
                  value={newModel}
                  onChange={(event) => setNewModel(event.target.value)}
                  onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); addManualModel(); } }}
                  placeholder="手动添加模型 ID…"
                  aria-label="手动添加模型 ID"
                  className={cn(INPUT, "h-9 font-mono text-[12.5px]")}
                />
                <button type="button" onClick={addManualModel} className={cn(BTN_SECONDARY, "h-9 shrink-0 px-3.5 text-[12.5px]")}>
                  <Plus className="size-3.5" aria-hidden="true" />添加
                </button>
              </div>
            </div>
          </>
        )}
      </fieldset>

      <div className={cn("-mx-6 -mb-6 flex items-center justify-between gap-3 border-t bg-[#fafbfc] px-6 py-4", HAIRLINE)}>
        {saveError ? (
          <span className="flex min-w-0 items-start gap-1 text-[12px] leading-[1.5] text-rose-600" role="alert">
            <AlertCircle className="mt-[1px] size-3.5 shrink-0" aria-hidden="true" />{saveError}
          </span>
        ) : dirty ? (
          <span className="text-[12px] text-slate-400">有未保存的改动</span>
        ) : (
          <span className="text-[12px] text-slate-400">更换服务商后，使用原配置的方案需重新确认。</span>
        )}
        <div className="flex shrink-0 items-center gap-2">
          {conflict ? (
            <button type="button" onClick={onReload} className={cn(BTN_SECONDARY, "h-9 px-4 text-[13px]")}>重新读取</button>
          ) : dirty ? (
            <button type="button" onClick={revert} disabled={saving} className={cn(BTN_SECONDARY, "h-9 px-4 text-[13px]")}>还原</button>
          ) : null}
          {!conflict && <SaveButton idle={!dirty} busy={saving} onClick={() => void save()} />}
        </div>
      </div>
    </div>
  );
}
