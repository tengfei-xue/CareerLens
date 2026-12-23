"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertCircle, CheckCircle2, Eye, EyeOff, Loader2, Plus, RefreshCw, X,
} from "lucide-react";
import { BTN_PRIMARY, SAAS_INPUT } from "../ui/saas-surface";
import { cn } from "../ui/lib/utils";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "../ui/shadcn/dialog";
import { useConfirm } from "../ui/use-confirm";
import { endAccountSession } from "../../lib/account-session";
import { resetWorkspaceAccess } from "../../lib/workspace-access";
import { personalExportErrorMessage, requestPersonalExport, savePersonalExport } from "../../lib/privacy-api";
import { clearLocalData } from "../../lib/privacy-storage";
import {
  DEFAULT_CONTEXT_PRIVACY, DEFAULT_PREPARATION, DAILY_MINUTES, FEEDBACK_TONES,
  fetchPreferences, PreferencesApiError, savePreferences,
  type ContextPrivacyPreferences, type DailyMinutes, type FeedbackTone, type Preferences,
  type PreparationPreferences,
} from "../../lib/preferences-api";
import {
  fetchModelProviders, fetchProviderModels, ModelProviderApiError,
  saveModelProvider, testModelProvider,
  type ModelProvider, type ModelProvidersView, type ProbeOutcome, type ProviderId,
} from "../../lib/model-providers-api";
import {
  AccountSettingsApiError, changeAccountPassword, clearResearchHistory, deleteAccount,
  fetchAccountAvatarBlob, fetchAccountSettings, requestEmailChange, saveAccountProfile,
  uploadAccountAvatar, verifyEmailChange, type AccountSettings,
} from "../../lib/account-settings-api";

const CARD = "rounded-[16px] bg-white shadow-[0_2px_6px_rgba(15,23,42,0.03),0_1px_2px_rgba(15,23,42,0.04),0_0_0_1px_rgba(15,23,42,0.06)]";
const BTN_SECONDARY = "inline-flex items-center justify-center gap-1.5 rounded-lg border border-slate-900/[0.13] bg-white text-[13px] font-medium text-slate-800 transition-colors duration-[140ms] hover:bg-[#f8fafc] disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-45";
const CHIP = "inline-flex h-8 cursor-pointer items-center rounded-full border border-slate-900/[0.1] bg-white px-3.5 text-[12.5px] font-medium text-slate-600 transition-colors duration-[130ms] hover:border-slate-900/[0.22] hover:text-slate-900 disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-45";
const CHIP_ACTIVE = "border-[#0066ff]/40 bg-[#eff6ff] font-semibold text-[#0058db]";
const DAY_CHIP = "inline-flex size-[34px] cursor-pointer items-center justify-center rounded-lg border border-slate-900/[0.1] bg-white text-[12.5px] font-medium text-slate-600 transition-colors duration-[130ms] hover:border-slate-900/[0.22]";
const DAY_ACTIVE = "border-[#0066ff]/40 bg-[#eff6ff] font-semibold text-[#0058db]";
const TOGGLE = "relative h-[22px] w-[38px] shrink-0 cursor-pointer rounded-full border-0 bg-slate-300 p-0.5 transition-colors duration-[160ms] after:block after:size-[18px] after:rounded-full after:bg-white after:shadow-[0_1px_2px_rgba(15,23,42,0.2)] after:transition-transform after:duration-[160ms] after:content-[''] disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-45";
const TOGGLE_ON = "bg-[#0066ff] after:translate-x-4";
const LABEL = "text-[13.5px] font-semibold text-slate-900";
const HINT = "text-[12.5px] leading-[1.6] text-slate-500";
const HAIRLINE = "border-slate-900/[0.06]";
/* divide-y 只给宽度，颜色退回 currentColor（近黑）；必须显式配 divide-* 才不会出黑线。 */
const DIVIDE = "divide-slate-900/[0.06]";
const INPUT = cn(SAAS_INPUT, "border-slate-900/[0.12]");
const DANGER_LINK = "cursor-pointer rounded-lg border-0 bg-transparent px-2.5 py-1.5 font-medium text-red-600/80 transition-colors duration-[140ms] hover:bg-red-50 hover:text-red-600 disabled:cursor-not-allowed disabled:opacity-50";
/* 细滚动条：Firefox 走 scrollbar-width，Chromium 走伪元素；默认的粗灰条会压在圆角边缘上。 */
const THIN_SCROLL = "[scrollbar-width:thin] [scrollbar-color:rgba(15,23,42,0.16)_transparent] [&::-webkit-scrollbar]:w-1.5 [&::-webkit-scrollbar-track]:bg-transparent [&::-webkit-scrollbar-thumb]:rounded-full [&::-webkit-scrollbar-thumb]:bg-slate-900/15";

const WEEKDAYS = [
  { value: 1, label: "一" }, { value: 2, label: "二" }, { value: 3, label: "三" },
  { value: 4, label: "四" }, { value: 5, label: "五" }, { value: 6, label: "六" },
  { value: 7, label: "日" },
] as const;

export type SettingsTab = "model" | "prefs" | "account";

function Toggle({ checked, onChange, label, disabled }: {
  checked: boolean; onChange: (next: boolean) => void; label: string; disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={cn(TOGGLE, checked && TOGGLE_ON)}
    />
  );
}

/* ───────────────────────── 模型配置 ───────────────────────── */

function ModelSettings() {
  const [view, setView] = useState<ModelProvidersView | null>(null);
  const [selected, setSelected] = useState<ProviderId>("platform");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [draftKey, setDraftKey] = useState("");
  const [showKey, setShowKey] = useState(false);
  const [draftUrl, setDraftUrl] = useState("");
  const [editingUrl, setEditingUrl] = useState(false);
  const [draftModels, setDraftModels] = useState<string[]>([]);
  const [draftActive, setDraftActive] = useState<string | null>(null);
  const [draftEnabled, setDraftEnabled] = useState(false);
  const [newModel, setNewModel] = useState("");
  const [modelQuery, setModelQuery] = useState("");

  const [probing, setProbing] = useState(false);
  const [probe, setProbe] = useState<ProbeOutcome | null>(null);
  const [probeError, setProbeError] = useState<string | null>(null);
  const [fetchingModels, setFetchingModels] = useState(false);
  const [modelsError, setModelsError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [savedNotice, setSavedNotice] = useState<string | null>(null);
  const busy = useRef(false);
  const noticeTimer = useRef<number | null>(null);

  useEffect(() => () => { if (noticeTimer.current) window.clearTimeout(noticeTimer.current); }, []);

  const load = useCallback(async () => {
    if (busy.current) return;
    busy.current = true; setLoading(true); setError(null);
    try { setView(await fetchModelProviders()); }
    catch (cause) {
      setError(providerErrorMessage(cause, "暂时无法读取模型服务商配置，请检查服务连接后重试。"));
    } finally { busy.current = false; setLoading(false); }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const current: ModelProvider | null = view?.providers.find((item) => item.provider === selected) ?? null;

  /* 检测、获取模型、保存共用一条反馈通道：任何一次操作开始前都清掉上一条，
     避免「连接成功」和「保存失败」同时挂在页面上。 */
  function clearFeedback() {
    setProbe(null); setProbeError(null); setModelsError(null); setSaveError(null); setSavedNotice(null);
  }

  /* 改动草稿后不能再挂着「已保存」，否则和未保存改动自相矛盾。 */
  function markEdited() {
    setSavedNotice(null); setSaveError(null);
  }

  function flashSaved(text: string) {
    if (noticeTimer.current) window.clearTimeout(noticeTimer.current);
    setSavedNotice(text);
    noticeTimer.current = window.setTimeout(() => setSavedNotice(null), 3000);
  }

  useEffect(() => {
    if (!current) return;
    setDraftKey(""); setShowKey(false);
    setDraftUrl(current.base_url ?? "");
    setEditingUrl(current.provider === "custom");
    setDraftModels([...current.models]);
    setDraftActive(current.active_model);
    setDraftEnabled(current.enabled);
    setNewModel(""); setModelQuery("");
    setProbe(null); setProbeError(null); setModelsError(null); setSaveError(null);
  }, [current?.provider, current?.revision]);

  const isPlatform = selected === "platform";

  /* 只有真正改了东西才允许保存；只展开地址、只切显隐都不算改动。 */
  const dirty = current ? (
    draftKey.trim() !== "" ||
    draftEnabled !== current.enabled ||
    draftUrl.trim() !== (current.base_url ?? "").trim() ||
    draftModels.length !== current.models.length ||
    [...draftModels].sort().join("\n") !== [...current.models].sort().join("\n") ||
    draftActive !== current.active_model
  ) : false;

  const query = modelQuery.trim().toLowerCase();
  const visibleModels = query ? draftModels.filter((model) => model.toLowerCase().includes(query)) : draftModels;

  async function runProbe() {
    if (probing || isPlatform) return;
    setProbing(true); clearFeedback();
    try {
      const outcome = await testModelProvider(selected, {
        ...(draftUrl.trim() ? { base_url: draftUrl.trim() } : {}),
        ...(draftKey.trim() ? { api_key: draftKey.trim() } : {}),
      });
      setProbe(outcome);
    } catch (cause) {
      setProbeError(providerErrorMessage(cause, "检测未完成，请检查服务连接后重试。"));
    } finally { setProbing(false); }
  }

  async function loadModels() {
    if (fetchingModels || isPlatform) return;
    setFetchingModels(true); clearFeedback();
    try {
      const models = await fetchProviderModels(selected, {
        ...(draftUrl.trim() ? { base_url: draftUrl.trim() } : {}),
        ...(draftKey.trim() ? { api_key: draftKey.trim() } : {}),
      });
      setDraftModels((previous) => Array.from(new Set([...previous, ...models])));
      setDraftActive((previous) => previous ?? models[0] ?? null);
      markEdited();
    } catch (cause) {
      setModelsError(providerErrorMessage(cause, "模型列表获取未完成，请检查服务连接后重试。"));
    } finally { setFetchingModels(false); }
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

  async function save() {
    if (!current || saving || !dirty) return;
    setSaving(true); clearFeedback();
    try {
      const saved = await saveModelProvider(selected, {
        enabled: draftEnabled,
        base_url: isPlatform ? null : (draftUrl.trim() || null),
        /* 空串是后端约定的「保留已存密钥」哨兵，只在用户真的填了新密钥时才带值。 */
        ...(draftKey.trim() ? { api_key: draftKey.trim() } : {}),
        models: draftModels,
        active_model: draftActive,
        expected_revision: current.revision,
      });
      /* 启用一家会自动停用其他家，左侧状态点必须以后端为准，所以保存后重新读一次列表。 */
      let refreshed: ModelProvidersView | null = null;
      try { refreshed = await fetchModelProviders(); }
      catch { /* 读不回最新列表时，按后端「启用即停用其他」的约定在本地同步。 */ }
      setView((previous) => refreshed ?? (previous && {
        ...previous,
        providers: previous.providers.map((item) => (
          item.provider === saved.provider ? saved : saved.enabled ? { ...item, enabled: false } : item
        )),
      }));
      setDraftKey(""); setShowKey(false);
      flashSaved(`${saved.label} 配置已保存。`);
    } catch (cause) {
      setSaveError(providerErrorMessage(cause, "保存未完成，请检查服务连接后重试。"));
    } finally { setSaving(false); }
  }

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
          <div className="px-2.5 pb-1.5 text-[11px] leading-[1.5] text-slate-400">「使用中」表示当前全局生效的服务商。</div>
          {view.providers.map((item) => (
            <button
              key={item.provider}
              type="button"
              onClick={() => setSelected(item.provider)}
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

        <div className="flex flex-col justify-between gap-6 p-6">
          <div className="space-y-5">
            <div className="flex items-center justify-between gap-4">
              <div className="min-w-0">
                <h2 className="m-0 text-[16px] font-semibold text-slate-900">{current.label}</h2>
                <p className={cn(HINT, "mt-0.5")}>
                  {isPlatform
                    ? "免配置开箱即用，由系统自动选择稳定模型。"
                    : current.provider === "custom"
                      ? "支持任意 OpenAI 兼容接口地址。"
                      : "使用你自己的 API Key，生成报告时优先调用。"}
                </p>
              </div>
              <div className="flex shrink-0 items-center gap-2.5">
                <span className="text-[12px] text-slate-500">设为默认</span>
                <Toggle
                  checked={draftEnabled}
                  onChange={(next) => { setDraftEnabled(next); markEdited(); }}
                  label={`把${current.label}设为默认服务商`}
                />
              </div>
            </div>

            {isPlatform ? (
              <div className={cn("rounded-xl border bg-[#fafbfc] p-4 text-[13px] leading-[1.7] text-slate-600", HAIRLINE)}>
                系统会为岗位匹配、方案与报告生成自动分配稳定的默认模型。如果你有自己的 API Key，可以在左侧选择对应服务商启用。
              </div>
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
                        onChange={(event) => { setDraftKey(event.target.value); markEdited(); setProbe(null); setProbeError(null); }}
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
                      disabled={probing}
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
                      onChange={(event) => { setDraftUrl(event.target.value); markEdited(); }}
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
                      disabled={fetchingModels}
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
                    <div className="space-y-2.5">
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
          </div>

          <div className={cn("-mx-6 -mb-6 flex items-center justify-between gap-3 border-t bg-[#fafbfc] px-6 py-4", HAIRLINE)}>
            {saveError ? (
              <span className="flex min-w-0 items-start gap-1 text-[12px] leading-[1.5] text-rose-600" role="alert">
                <AlertCircle className="mt-[1px] size-3.5 shrink-0" aria-hidden="true" />{saveError}
              </span>
            ) : savedNotice ? (
              <span className="flex min-w-0 items-center gap-1 text-[12px] text-emerald-700" role="status">
                <CheckCircle2 className="size-3.5 shrink-0" aria-hidden="true" />{savedNotice}
              </span>
            ) : (
              <span className="text-[12px] text-slate-400">
                {dirty ? "有未保存的改动，保存后对后续新生成的报告生效。" : "修改仅影响后续新生成的报告。"}
              </span>
            )}
            <button type="button" onClick={() => void save()} disabled={saving || !dirty} className={cn(BTN_PRIMARY, "h-9 shrink-0 px-5 text-[13px] font-medium")}>
              {saving ? "正在保存…" : "保存"}
            </button>
          </div>
        </div>
      </div>
    </section>
  );
}

/* ───────────────────────── 偏好设置 ───────────────────────── */

function PreferenceSettings() {
  const [saved, setSaved] = useState<Preferences | null>(null);
  const [draft, setDraft] = useState<PreparationPreferences>(DEFAULT_PREPARATION);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const busy = useRef(false);
  const noticeTimer = useRef<number | null>(null);

  useEffect(() => () => { if (noticeTimer.current) window.clearTimeout(noticeTimer.current); }, []);

  /* 保存成功只提示几秒就消退，不把「已保存」长期挂在底栏。 */
  function flashSaved(text: string) {
    if (noticeTimer.current) window.clearTimeout(noticeTimer.current);
    setNotice(text);
    noticeTimer.current = window.setTimeout(() => setNotice(null), 3000);
  }

  const load = useCallback(async () => {
    if (busy.current) return;
    busy.current = true; setLoading(true); setError(null);
    try {
      const value = await fetchPreferences();
      setSaved(value); setDraft({ ...value.preparation, preferred_days: [...value.preparation.preferred_days] });
      setNotice(null);
    } catch {
      setError("暂时无法读取准备偏好。请重新读取后再保存，避免覆盖已有设置。");
    } finally { busy.current = false; setLoading(false); }
  }, []);

  useEffect(() => { void load(); }, [load]);

  function change(values: Partial<PreparationPreferences>) {
    setDraft((previous) => ({ ...previous, ...values })); setNotice(null);
  }

  function toggleDay(day: number) {
    setDraft((previous) => {
      const exists = previous.preferred_days.includes(day);
      const next = exists
        ? previous.preferred_days.filter((item) => item !== day)
        : [...previous.preferred_days, day].sort((left, right) => left - right);
      /* 后端要求至少一天：不让用户把练习日清空成无法保存的状态。 */
      return next.length ? { ...previous, preferred_days: next } : previous;
    });
    setNotice(null);
  }

  async function save() {
    if (!saved || saving || busy.current || !dirty) return;
    busy.current = true; setSaving(true); setError(null); setNotice(null);
    try {
      const result = await savePreferences(
        saved.revision,
        { time_budget_seconds: saved.time_budget_seconds, timezone: saved.timezone },
        saved.reminders, saved.learning_updates, draft,
      );
      setSaved(result); setDraft({ ...result.preparation, preferred_days: [...result.preparation.preferred_days] });
      flashSaved("准备偏好已保存");
    } catch (cause) {
      const collided = cause instanceof PreferencesApiError && cause.status === 409;
      setError(collided
        ? "准备偏好已在其他位置更新。你的选择已保留，请先重新读取最新设置，再确认修改。"
        : "偏好保存未完成，已保留你的选择。请检查连接后重试。");
    } finally { busy.current = false; setSaving(false); }
  }

  const dirty = saved ? (
    draft.feedback_tone !== saved.preparation.feedback_tone ||
    draft.daily_minutes !== saved.preparation.daily_minutes ||
    draft.global_note !== saved.preparation.global_note ||
    draft.notify_report_done !== saved.preparation.notify_report_done ||
    draft.notify_overdue !== saved.preparation.notify_overdue ||
    [...draft.preferred_days].sort().join() !== [...saved.preparation.preferred_days].sort().join()
  ) : false;

  if (loading) {
    return (
      <section className={cn(CARD, "p-6")}>
        <p className="m-0 flex items-center gap-2 text-[13px] text-slate-500" role="status">
          <Loader2 className="size-4 animate-spin" aria-hidden="true" />正在读取准备偏好…
        </p>
      </section>
    );
  }

  if (error && !saved) {
    return (
      <section className={cn(CARD, "p-6")}>
        <p className="m-0 text-[13px] text-rose-600" role="alert">{error}</p>
        <button type="button" onClick={() => void load()} className={cn(BTN_SECONDARY, "mt-3 h-9 px-4")}>重新读取</button>
      </section>
    );
  }

  return (
    <section className={cn(CARD, "overflow-hidden")}>
      <div className="space-y-6 p-6 sm:p-7">
        <div className="space-y-2.5">
          <span className={LABEL}>报告反馈风格</span>
          <div className="flex flex-wrap items-center gap-2">
            {FEEDBACK_TONES.map((tone) => (
              <button
                key={tone.value}
                type="button"
                onClick={() => change({ feedback_tone: tone.value as FeedbackTone })}
                className={cn(CHIP, draft.feedback_tone === tone.value && CHIP_ACTIVE)}
              >
                {tone.label}
              </button>
            ))}
          </div>
        </div>

        <div className={cn("grid grid-cols-1 gap-6 border-t pt-6 sm:grid-cols-2", HAIRLINE)}>
          <div className="space-y-2.5">
            <span className={LABEL}>每日练习目标</span>
            <div className="flex flex-wrap items-center gap-1.5">
              {DAILY_MINUTES.map((minutes) => (
                <button
                  key={minutes}
                  type="button"
                  onClick={() => change({ daily_minutes: minutes as DailyMinutes })}
                  className={cn(CHIP, "shrink-0 whitespace-nowrap px-3 tabular-nums", draft.daily_minutes === minutes && CHIP_ACTIVE)}
                >
                  {minutes} 分钟
                </button>
              ))}
            </div>
          </div>
          <div className="space-y-2.5">
            <span className={LABEL}>偏好练习日</span>
            <div className="flex items-center gap-1.5">
              {WEEKDAYS.map((day) => (
                <button
                  key={day.value}
                  type="button"
                  onClick={() => toggleDay(day.value)}
                  aria-pressed={draft.preferred_days.includes(day.value)}
                  className={cn(DAY_CHIP, draft.preferred_days.includes(day.value) && DAY_ACTIVE)}
                >
                  {day.label}
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className={cn("space-y-2 border-t pt-6", HAIRLINE)}>
          <label htmlFor="global-note" className={LABEL}>
            全局补充要求 <span className="ml-1 font-normal text-slate-400">选填</span>
          </label>
          <textarea
            id="global-note"
            value={draft.global_note}
            maxLength={2000}
            onChange={(event) => change({ global_note: event.target.value })}
            placeholder="例如：追问尽量结合我做过的 Java 高并发项目，减少空泛八股。"
            className={cn(INPUT, "min-h-[82px] resize-none px-[13px] py-2.5 leading-[1.6]")}
          />
        </div>

        {/* 宽屏下两条提醒并排：每条只在几百像素内左右对齐，不让开关和文案隔着半个屏幕。 */}
        <div className={cn("grid grid-cols-1 divide-y border-t pt-4 md:grid-cols-2 md:gap-x-10 md:divide-y-0", DIVIDE, HAIRLINE)}>
          <div className="flex items-center justify-between gap-6 pb-4 md:pb-0">
            <div className="min-w-0">
              <div className="text-[13.5px] font-medium text-slate-900">报告生成完成提醒</div>
              <div className={cn(HINT, "mt-0.5")}>后台任务跑完后在页面内提示你查看。</div>
            </div>
            <Toggle checked={draft.notify_report_done} onChange={(next) => change({ notify_report_done: next })} label="切换报告完成提醒" />
          </div>
          <div className="flex items-center justify-between gap-6 pt-4 md:pt-0">
            <div className="min-w-0">
              <div className="text-[13.5px] font-medium text-slate-900">逾期练习轻提醒</div>
              <div className={cn(HINT, "mt-0.5")}>在「每日安排」中标出过期的待完成项。</div>
            </div>
            <Toggle checked={draft.notify_overdue} onChange={(next) => change({ notify_overdue: next })} label="切换逾期练习提醒" />
          </div>
        </div>
      </div>

      <div className={cn("flex items-center justify-end gap-3 border-t bg-[#fafbfc] px-6 py-4 sm:px-7", HAIRLINE)}>
        {error ? <span className="mr-auto text-[12px] text-rose-600" role="alert">{error}</span> : null}
        {!error && notice ? <span className="mr-auto text-[12px] text-emerald-700" role="status">{notice}</span> : null}
        {!error && !notice && dirty ? <span className="mr-auto text-[12px] text-slate-400">有未保存的改动。</span> : null}
        <button type="button" onClick={() => void save()} disabled={saving || !dirty} className={cn(BTN_PRIMARY, "h-9 shrink-0 px-5 text-[13px] font-medium")}>
          {saving ? "正在保存…" : "保存"}
        </button>
      </div>
    </section>
  );
}

/* ───────────────────────── 账户与隐私 ───────────────────────── */

const AVATAR_TYPES = ["image/jpeg", "image/png", "image/webp"];
const AVATAR_MAX_BYTES = 2 * 1024 * 1024;
const EMAIL_PATTERN = /^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}$/;
const EMAIL_CODE_PATTERN = /^[0-9]{6}$/;
const CLOSE_ICON = "cursor-pointer rounded-lg border-0 bg-transparent p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 disabled:cursor-not-allowed";

/* 后端只对可操作的业务错误给了人话；服务端故障、请求校验与网关拦截的 message 是
   内部细节，一律回落到前端自己的提示，不能原样显示给用户。 */
function accountErrorMessage(cause: unknown, fallback: string): string {
  if (cause instanceof AccountSettingsApiError) {
    if (cause.status >= 500 || cause.status === 0 ||
        cause.code === "INVALID_REQUEST" || cause.code === "HTTP_ERROR") return fallback;
    return cause.message;
  }
  if (cause instanceof Error && cause.name === "TimeoutError") return "请求超时，请检查连接后重试。";
  return fallback;
}

function providerErrorMessage(cause: unknown, fallback: string): string {
  if (cause instanceof ModelProviderApiError) {
    if (cause.status >= 500 || cause.status === 0 ||
        cause.code === "INVALID_REQUEST" || cause.code === "HTTP_ERROR") return fallback;
    return cause.message;
  }
  if (cause instanceof Error && cause.name === "TimeoutError") return "请求超时，请检查连接后重试。";
  return fallback;
}

function EmailDialog({ account, onClose, onUpdated, onUnavailable }: {
  account: AccountSettings;
  onClose: () => void;
  onUpdated: (next: AccountSettings, notice: string) => void;
  onUnavailable: () => void;
}) {
  const pending = account.email_verification_pending && account.pending_email ? account.pending_email : null;
  const [email, setEmail] = useState(pending ?? account.email ?? "");
  const [code, setCode] = useState("");
  const [sentTo, setSentTo] = useState<string | null>(pending);
  const [receipt, setReceipt] = useState<string | null>(null);
  const [step, setStep] = useState<"request" | "verify">(pending ? "verify" : "request");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function send() {
    const value = email.trim();
    if (!EMAIL_PATTERN.test(value)) { setError("请输入格式正确的邮箱地址。"); return; }
    if (value === account.email) { setError("这就是当前绑定的邮箱。"); return; }
    setBusy(true); setError(null);
    try {
      const result = await requestEmailChange(value);
      onUpdated(result, "");
      setSentTo(result.pending_email ?? value);
      setReceipt(result.message);
      setStep("verify");
    } catch (cause) {
      if (cause instanceof AccountSettingsApiError && cause.code === "EMAIL_SERVICE_NOT_CONFIGURED") {
        onUnavailable();
      }
      setError(accountErrorMessage(cause, "验证码发送未完成，请重试。"));
    } finally { setBusy(false); }
  }

  async function verify() {
    const value = code.trim();
    if (!sentTo) return;
    if (!EMAIL_CODE_PATTERN.test(value)) { setError("请输入邮件里的 6 位数字验证码。"); return; }
    setBusy(true); setError(null);
    try {
      const result = await verifyEmailChange(sentTo, value);
      onUpdated(result, `邮箱已更新为 ${result.email ?? sentTo}`);
      onClose();
    } catch (cause) {
      setError(accountErrorMessage(cause, "验证未完成，请重试。"));
    } finally { setBusy(false); }
  }

  return (
    <Dialog open onOpenChange={(next) => { if (!next && !busy) onClose(); }}>
      <DialogContent className="max-w-[440px] gap-4 rounded-2xl p-6" showCloseButton={false}>
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <DialogTitle className="text-[16px] text-slate-900">{account.email ? "更换邮箱" : "绑定邮箱"}</DialogTitle>
            <DialogDescription className="mt-0.5 text-[12.5px] text-slate-500">
              {account.email_verification_available === false
                ? "当前部署未配置邮件发信服务，暂不支持绑定或更换邮箱。"
                : step === "request"
                  ? "新邮箱会收到 6 位验证码，验证通过后才正式绑定。"
                  : receipt ?? `验证码已发送至 ${sentTo}。`}
            </DialogDescription>
          </div>
          <button type="button" aria-label="关闭" disabled={busy} onClick={onClose} className={CLOSE_ICON}>
            <X className="size-4" aria-hidden="true" />
          </button>
        </div>

        {step === "request" ? (
          <div className="space-y-1.5">
            <label htmlFor="account-email" className="text-[12.5px] font-medium text-slate-700">新邮箱</label>
            <input
              id="account-email"
              type="email"
              value={email}
              autoComplete="email"
              onChange={(event) => { setEmail(event.target.value); setError(null); }}
              placeholder="name@example.com"
              className={cn(INPUT, "h-10")}
            />
          </div>
        ) : (
          <div className="space-y-1.5">
            <label htmlFor="account-email-code" className="text-[12.5px] font-medium text-slate-700">验证码</label>
            <input
              id="account-email-code"
              inputMode="numeric"
              autoComplete="one-time-code"
              maxLength={6}
              value={code}
              onChange={(event) => { setCode(event.target.value); setError(null); }}
              placeholder="6 位数字"
              className={cn(INPUT, "h-10 font-mono tracking-[0.2em]")}
            />
            <button
              type="button"
              disabled={busy}
              onClick={() => { setStep("request"); setCode(""); setError(null); }}
              className="cursor-pointer border-0 bg-transparent p-0 text-[12px] text-[#0066ff] hover:underline disabled:cursor-not-allowed disabled:opacity-50"
            >
              换个邮箱重新发送
            </button>
          </div>
        )}

        {error ? <p className="m-0 text-[12.5px] leading-[1.6] text-rose-600" role="alert">{error}</p> : null}

        <div className="flex items-center justify-end gap-2.5">
          <button type="button" onClick={onClose} disabled={busy} className={cn(BTN_SECONDARY, "h-9 px-4")}>取消</button>
          {step === "request" ? (
            <button
              type="button"
              onClick={() => void send()}
              disabled={busy || account.email_verification_available === false}
              className={cn(BTN_PRIMARY, "h-9 px-4 text-[13px] font-medium")}
            >
              {busy ? "正在发送…" : "发送验证码"}
            </button>
          ) : (
            <button type="button" onClick={() => void verify()} disabled={busy} className={cn(BTN_PRIMARY, "h-9 px-4 text-[13px] font-medium")}>
              {busy ? "正在验证…" : "验证并绑定"}
            </button>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}

function PasswordDialog({ onClose, onUpdated }: {
  onClose: () => void;
  onUpdated: (next: AccountSettings, notice: string) => void;
}) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [showCurrent, setShowCurrent] = useState(false);
  const [showNext, setShowNext] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!current || next.length < 12) return;
    setBusy(true); setError(null);
    try {
      const result = await changeAccountPassword(current, next);
      onUpdated(result, "登录密码已更新");
      onClose();
    } catch (cause) {
      setError(accountErrorMessage(cause, "密码修改未完成，请重试。"));
    } finally { setBusy(false); }
  }

  return (
    <Dialog open onOpenChange={(open) => { if (!open && !busy) onClose(); }}>
      <DialogContent className="max-w-[440px] gap-4 rounded-2xl p-6" showCloseButton={false}>
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <DialogTitle className="text-[16px] text-slate-900">修改密码</DialogTitle>
            <DialogDescription className="mt-0.5 text-[12.5px] text-slate-500">
              新密码至少 12 位，需同时包含大小写字母、数字和符号。
            </DialogDescription>
          </div>
          <button type="button" aria-label="关闭" disabled={busy} onClick={onClose} className={CLOSE_ICON}>
            <X className="size-4" aria-hidden="true" />
          </button>
        </div>

        <div className="space-y-3">
          <div className="space-y-1.5">
            <label htmlFor="account-current-password" className="text-[12.5px] font-medium text-slate-700">当前密码</label>
            <div className="relative">
              <input
                id="account-current-password"
                type={showCurrent ? "text" : "password"}
                value={current}
                autoComplete="current-password"
                onChange={(event) => { setCurrent(event.target.value); setError(null); }}
                className={cn(INPUT, "h-10 pr-10")}
              />
              <button
                type="button"
                onClick={() => setShowCurrent((value) => !value)}
                aria-label={showCurrent ? "隐藏当前密码" : "显示当前密码"}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 cursor-pointer border-0 bg-transparent p-1 text-slate-400 hover:text-slate-700"
              >
                {showCurrent ? <EyeOff className="size-4" aria-hidden="true" /> : <Eye className="size-4" aria-hidden="true" />}
              </button>
            </div>
          </div>
          <div className="space-y-1.5">
            <label htmlFor="account-new-password" className="text-[12.5px] font-medium text-slate-700">新密码</label>
            <div className="relative">
              <input
                id="account-new-password"
                type={showNext ? "text" : "password"}
                value={next}
                autoComplete="new-password"
                onChange={(event) => { setNext(event.target.value); setError(null); }}
                className={cn(INPUT, "h-10 pr-10")}
              />
              <button
                type="button"
                onClick={() => setShowNext((value) => !value)}
                aria-label={showNext ? "隐藏新密码" : "显示新密码"}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 cursor-pointer border-0 bg-transparent p-1 text-slate-400 hover:text-slate-700"
              >
                {showNext ? <EyeOff className="size-4" aria-hidden="true" /> : <Eye className="size-4" aria-hidden="true" />}
              </button>
            </div>
          </div>
        </div>

        {error ? <p className="m-0 text-[12.5px] leading-[1.6] text-rose-600" role="alert">{error}</p> : null}

        <div className="flex items-center justify-end gap-2.5">
          <button type="button" onClick={onClose} disabled={busy} className={cn(BTN_SECONDARY, "h-9 px-4")}>取消</button>
          <button
            type="button"
            onClick={() => void submit()}
            disabled={busy || !current || next.length < 12}
            className={cn(BTN_PRIMARY, "h-9 px-4 text-[13px] font-medium")}
          >
            {busy ? "正在提交…" : "确认修改"}
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function AccountSettingsPanel() {
  const { confirm, dialog: confirmDialog } = useConfirm();
  const [account, setAccount] = useState<AccountSettings | null>(null);
  const [accountLoading, setAccountLoading] = useState(true);
  const [accountError, setAccountError] = useState<string | null>(null);
  const [accountConflict, setAccountConflict] = useState(false);
  const [nameDraft, setNameDraft] = useState("");
  const [savingName, setSavingName] = useState(false);
  const [avatarUrl, setAvatarUrl] = useState<string | null>(null);
  const [avatarVersion, setAvatarVersion] = useState(0);
  const [uploadingAvatar, setUploadingAvatar] = useState(false);
  const [avatarError, setAvatarError] = useState<string | null>(null);
  const [accountNotice, setAccountNotice] = useState<string | null>(null);
  const [accountActionError, setAccountActionError] = useState<string | null>(null);
  const [emailOpen, setEmailOpen] = useState(false);
  /* 后端明确拒绝过发信（EMAIL_SERVICE_NOT_CONFIGURED）后记住，避免再让用户填一遍。 */
  const [emailRefused, setEmailRefused] = useState(false);
  const [passwordOpen, setPasswordOpen] = useState(false);
  const [signingOut, setSigningOut] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [dangerNotice, setDangerNotice] = useState<string | null>(null);
  const [dangerError, setDangerError] = useState<string | null>(null);

  const [preference, setPreference] = useState<Preferences | null>(null);
  const [preferenceLoading, setPreferenceLoading] = useState(true);
  const [preferenceError, setPreferenceError] = useState<string | null>(null);
  const [privacy, setPrivacy] = useState<ContextPrivacyPreferences>(DEFAULT_CONTEXT_PRIVACY);
  const [savingPrivacy, setSavingPrivacy] = useState(false);
  const [privacyNotice, setPrivacyNotice] = useState<string | null>(null);
  const [privacyActionError, setPrivacyActionError] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [exportNotice, setExportNotice] = useState<string | null>(null);
  const [exportFailed, setExportFailed] = useState(false);

  const fileInput = useRef<HTMLInputElement | null>(null);
  const avatarObjectUrl = useRef<string | null>(null);
  const exportRequest = useRef<AbortController | null>(null);
  const accountBusy = useRef(false);
  const preferenceBusy = useRef(false);
  const oidc = account?.auth_method === "oidc";
  const emailUnavailable = account?.email_verification_available === false || emailRefused;

  const loadAccount = useCallback(async () => {
    if (accountBusy.current) return;
    accountBusy.current = true; setAccountLoading(true); setAccountError(null); setAccountConflict(false);
    try {
      const value = await fetchAccountSettings();
      setAccount(value); setNameDraft(value.display_name);
    } catch (cause) {
      setAccountError(accountErrorMessage(cause, "暂时无法读取账户信息，请检查服务连接后重试。"));
    } finally { accountBusy.current = false; setAccountLoading(false); }
  }, []);

  const loadPreference = useCallback(async () => {
    if (preferenceBusy.current) return;
    preferenceBusy.current = true; setPreferenceLoading(true); setPreferenceError(null);
    try {
      const value = await fetchPreferences();
      setPreference(value); setPrivacy({ ...value.privacy });
    } catch {
      setPreferenceError("暂时无法读取隐私偏好，请重新读取后再修改。");
    } finally { preferenceBusy.current = false; setPreferenceLoading(false); }
  }, []);

  useEffect(() => {
    void loadAccount();
    void loadPreference();
    return () => { exportRequest.current?.abort(); };
  }, [loadAccount, loadPreference]);

  /* 换头像时先让新图就位再释放旧图，避免中间出现一张已失效的图片地址。 */
  const showAvatar = useCallback((blob: Blob | null) => {
    const next = blob ? URL.createObjectURL(blob) : null;
    if (avatarObjectUrl.current) URL.revokeObjectURL(avatarObjectUrl.current);
    avatarObjectUrl.current = next;
    setAvatarUrl(next);
  }, []);

  useEffect(() => () => {
    if (avatarObjectUrl.current) URL.revokeObjectURL(avatarObjectUrl.current);
  }, []);

  /* 头像按字节读取；读不到时退回首字母，不因为一张头像把整张卡片标成报错。 */
  const hasAvatar = account?.has_avatar === true;
  useEffect(() => {
    if (!hasAvatar) { showAvatar(null); return; }
    let active = true;
    void fetchAccountAvatarBlob().then((blob) => {
      if (active) showAvatar(blob);
    }).catch(() => { if (active) showAvatar(null); });
    return () => { active = false; };
  }, [hasAvatar, avatarVersion, showAvatar]);

  async function uploadAvatar(file: File) {
    if (uploadingAvatar) return;
    /* 头像校验错误贴在头像下方，不占用整张卡片的底部提示区。 */
    if (!AVATAR_TYPES.includes(file.type)) { setAvatarError("头像仅支持 JPEG、PNG 或 WebP 图片。"); return; }
    if (file.size > AVATAR_MAX_BYTES) { setAvatarError("头像文件必须小于 2 MB。"); return; }
    setUploadingAvatar(true); setAvatarError(null); setAccountActionError(null); setAccountNotice(null);
    try {
      setAccount(await uploadAccountAvatar(file));
      setAvatarVersion((value) => value + 1);
      setAccountNotice("头像已更新");
    } catch (cause) {
      setAvatarError(accountErrorMessage(cause, "头像上传未完成，请重试。"));
    } finally { setUploadingAvatar(false); }
  }

  async function saveName() {
    if (!account || savingName) return;
    const value = nameDraft.trim();
    if (!value || value.length > 80) { setAccountActionError("昵称需在 1 到 80 个字符之间。"); return; }
    setSavingName(true); setAccountActionError(null); setAccountNotice(null);
    try {
      const next = await saveAccountProfile(value, account.revision);
      setAccount(next); setNameDraft(next.display_name); setAccountNotice("昵称已保存");
    } catch (cause) {
      setAccountActionError(accountErrorMessage(cause, "昵称保存未完成，请重试。"));
      /* 版本冲突后旧 revision 再也存不进去，必须给一条重新读取的出路。 */
      if (cause instanceof AccountSettingsApiError && cause.status === 409) setAccountConflict(true);
    } finally { setSavingName(false); }
  }

  async function updatePrivacy(next: ContextPrivacyPreferences) {
    if (!preference || savingPrivacy) return;
    setSavingPrivacy(true); setPrivacyActionError(null); setPrivacyNotice(null);
    try {
      const result = await savePreferences(
        preference.revision,
        { time_budget_seconds: preference.time_budget_seconds, timezone: preference.timezone },
        preference.reminders, preference.learning_updates, undefined, next,
      );
      setPreference(result); setPrivacy({ ...result.privacy }); setPrivacyNotice("已保存");
    } catch (cause) {
      const collided = cause instanceof PreferencesApiError && cause.status === 409;
      setPrivacy({ ...preference.privacy });
      setPrivacyActionError(collided
        ? "设置已在其他位置更新，请重新读取后再试。"
        : "保存未完成，请检查连接后重试。");
    } finally { setSavingPrivacy(false); }
  }

  async function exportData() {
    if (exportRequest.current) return;
    const controller = new AbortController();
    exportRequest.current = controller;
    setExporting(true); setExportFailed(false); setExportNotice("正在生成个人数据文件，请稍候…");
    try {
      const file = await requestPersonalExport(controller.signal);
      if (controller.signal.aborted) return;
      savePersonalExport(file);
      setExportNotice("已向浏览器发送下载，请检查下载列表中的 cr-personal-data.json。文件包含个人信息，请妥善保管。");
    } catch (cause) {
      if (!controller.signal.aborted) { setExportFailed(true); setExportNotice(personalExportErrorMessage(cause)); }
    } finally {
      exportRequest.current = null;
      if (!controller.signal.aborted) setExporting(false);
    }
  }

  async function signOut() {
    if (signingOut || !oidc) return;
    if (!(await confirm({
      title: "退出登录？",
      description: "退出后需要重新登录才能查看报告与准备记录。",
      confirmLabel: "退出登录",
    }))) return;
    setSigningOut(true); setAccountActionError(null);
    try {
      await endAccountSession();
      resetWorkspaceAccess();
      window.location.replace("/");
    } catch {
      setSigningOut(false);
      setAccountActionError("暂时无法确认已退出，请重试。");
    }
  }

  async function clearHistory() {
    if (clearing || deleting) return;
    if (!(await confirm({
      title: "清空历史记录与报告？",
      description: "已生成的报告、准备记录和每日安排会被清空，个人背景与目标岗位会保留。此操作不可恢复。",
      confirmLabel: "确认清空",
      danger: true,
    }))) return;
    setClearing(true); setDangerError(null); setDangerNotice(null);
    try {
      const result = await clearResearchHistory();
      /* 服务端记录已删除，本浏览器里指向这些任务的访问记录也要一起清掉，否则列表会留死链。 */
      const localCleared = clearLocalData("tasks");
      setDangerNotice(
        `已清空 ${result.tasks} 个准备任务、${result.reports} 份报告、${result.preparation_drafts} 份准备草案、${result.schedules} 条每日安排。个人背景与目标岗位保留。`
        + (localCleared ? "本浏览器的任务访问记录也已清理。" : "本浏览器的任务访问记录未能清理，可稍后刷新页面。"),
      );
    } catch (cause) {
      setDangerError(accountErrorMessage(cause, "清空未完成，请检查连接后重试。"));
    } finally { setClearing(false); }
  }

  async function removeAccount() {
    if (deleting || clearing) return;
    if (!(await confirm({
      title: "确定注销账户？",
      description: "账户及全部数据（含已保存的 API 密钥）将被永久删除，无法恢复。",
      confirmLabel: "确认注销",
      danger: true,
    }))) return;
    setDeleting(true); setDangerError(null); setDangerNotice(null);
    try {
      await deleteAccount();
      clearLocalData("all");
      resetWorkspaceAccess();
      window.location.replace("/");
    } catch (cause) {
      setDeleting(false);
      setDangerError(accountErrorMessage(cause, "注销未完成，请检查连接后重试。"));
    }
  }

  const initial = (account?.display_name || account?.email || "账").trim().slice(0, 1).toUpperCase();

  return (
    <div className="space-y-5">
      <section className={cn(CARD, "overflow-hidden")}>
        <div className="space-y-5 p-6 sm:p-7">
          {accountLoading ? (
            <p className="m-0 flex items-center gap-2 text-[13px] text-slate-500" role="status">
              <Loader2 className="size-4 animate-spin" aria-hidden="true" />正在读取账户信息…
            </p>
          ) : accountError || !account ? (
            <div>
              <p className="m-0 text-[13px] text-rose-600" role="alert">{accountError ?? "账户信息暂不可用。"}</p>
              <button type="button" onClick={() => void loadAccount()} className={cn(BTN_SECONDARY, "mt-3 h-9 px-4")}>重新读取</button>
            </div>
          ) : (
            <>
              <div className="flex flex-wrap items-center justify-between gap-4">
                <div className="flex min-w-0 items-start gap-4">
                  <div className="shrink-0">
                    <button
                      type="button"
                      onClick={() => fileInput.current?.click()}
                      disabled={uploadingAvatar}
                      aria-label="更换头像"
                      className="group relative grid size-12 cursor-pointer place-items-center overflow-hidden rounded-full border-0 bg-slate-200 text-[16px] font-semibold text-slate-700 disabled:cursor-not-allowed"
                    >
                      {avatarUrl
                        ? <img src={avatarUrl} alt="" className="size-full object-cover" />
                        : <span aria-hidden="true">{initial}</span>}
                      <span className="absolute inset-0 grid place-items-center bg-slate-900/45 text-[10.5px] font-medium text-white opacity-0 transition-opacity duration-[140ms] group-hover:opacity-100">
                        {uploadingAvatar ? "上传中" : "更换"}
                      </span>
                    </button>
                  </div>
                  <input
                    ref={fileInput}
                    type="file"
                    accept={AVATAR_TYPES.join(",")}
                    className="sr-only"
                    onChange={(event) => {
                      const file = event.target.files?.[0];
                      event.target.value = "";
                      if (file) void uploadAvatar(file);
                    }}
                  />
                  <div className="min-w-0">
                    <div className="truncate text-[15.5px] font-semibold text-slate-900">{account.display_name || "未设置昵称"}</div>
                    <div className={cn(HINT, "mt-0.5 truncate")}>{account.email ?? "未绑定邮箱"}</div>
                    <div className="mt-0.5 text-[11.5px] text-slate-400">点击头像更换 · 支持 JPG / PNG / WebP</div>
                    {avatarError ? (
                      <p className="m-0 mt-1 text-[12px] leading-[1.5] text-rose-600" role="alert">{avatarError}</p>
                    ) : null}
                  </div>
                </div>
                {/* 本机身份没有可退出的会话：直接隐藏按钮，不留一行占位解释。 */}
                {oidc ? (
                  <button type="button" onClick={() => void signOut()} disabled={signingOut} className={cn(BTN_SECONDARY, "h-9 px-4")}>
                    {signingOut ? "正在退出…" : "退出登录"}
                  </button>
                ) : null}
              </div>

              <div className={cn("divide-y border-t", DIVIDE, HAIRLINE)}>
                <div className="flex flex-col justify-between gap-3 py-4 sm:flex-row sm:items-end">
                  <div className="flex min-w-0 flex-col gap-1.5">
                    <label htmlFor="account-name" className="text-[12.5px] text-slate-500">显示昵称</label>
                    <input
                      id="account-name"
                      type="text"
                      value={nameDraft}
                      maxLength={80}
                      onChange={(event) => { setNameDraft(event.target.value); setAccountNotice(null); setAccountActionError(null); setAccountConflict(false); }}
                      className={cn(INPUT, "h-9 sm:w-[260px]")}
                    />
                  </div>
                  <button
                    type="button"
                    onClick={() => void saveName()}
                    disabled={savingName || nameDraft.trim() === account.display_name}
                    className={cn(BTN_PRIMARY, "h-9 shrink-0 self-start px-4 text-[13px] font-medium sm:self-end")}
                  >
                    {savingName ? "正在保存…" : "保存"}
                  </button>
                </div>

                <div className="flex items-center justify-between gap-4 py-4">
                  <div className="min-w-0">
                    <div className="text-[12.5px] text-slate-500">绑定邮箱</div>
                    <p className="m-0 mt-0.5 truncate text-[13.5px] font-medium text-slate-900">{account.email ?? "未绑定邮箱"}</p>
                    {account.email_verification_pending && account.pending_email ? (
                      <p className="m-0 mt-0.5 text-[12px] leading-[1.6] text-amber-700">待验证：{account.pending_email}</p>
                    ) : null}
                    {emailUnavailable ? (
                      <p className="m-0 mt-0.5 text-[12px] leading-[1.6] text-slate-400">
                        当前部署未配置邮件发信服务，暂不支持绑定或更换邮箱。
                      </p>
                    ) : null}
                  </div>
                  <button
                    type="button"
                    onClick={() => setEmailOpen(true)}
                    disabled={emailUnavailable}
                    title={emailUnavailable ? "当前部署未配置邮件发信服务" : undefined}
                    className={cn(BTN_SECONDARY, "h-8 shrink-0 px-3 text-[12.5px]")}
                  >
                    {account.email ? "更换" : "绑定邮箱"}
                  </button>
                </div>

                <div className="flex items-center justify-between gap-4 pt-4">
                  <div className="min-w-0">
                    <div className="text-[12.5px] text-slate-500">登录密码</div>
                    <p className="m-0 mt-0.5 text-[13.5px] font-medium text-slate-900">
                      {account.password_change_available ? "已设置" : oidc ? "由组织身份服务管理" : "本部署未设置登录密码"}
                    </p>
                    <p className="m-0 mt-0.5 text-[12px] leading-[1.6] text-slate-400">
                      {account.password_change_available
                        ? "可在此修改登录密码。"
                        : oidc ? "请在组织身份服务中修改密码。" : "当前部署使用受控本机身份，没有独立的登录密码。"}
                    </p>
                  </div>
                  {/* 后端未开放改密时不放一个点了必被拒的按钮。 */}
                  {account.password_change_available ? (
                    <button
                      type="button"
                      onClick={() => setPasswordOpen(true)}
                      className={cn(BTN_SECONDARY, "h-8 shrink-0 px-3 text-[12.5px]")}
                    >
                      修改密码
                    </button>
                  ) : null}
                </div>
              </div>
            </>
          )}

          {accountActionError ? (
            <p className="m-0 text-[12.5px] leading-[1.6] text-rose-600" role="alert">
              {accountActionError}
              {accountConflict ? (
                <button
                  type="button"
                  onClick={() => void loadAccount()}
                  className="ml-2 cursor-pointer border-0 bg-transparent p-0 font-medium text-[#0066ff] hover:underline"
                >
                  重新读取
                </button>
              ) : null}
            </p>
          ) : null}
          {accountNotice ? <p className="m-0 text-[12.5px] text-emerald-700" role="status">{accountNotice}</p> : null}
        </div>
      </section>

      <section className={cn(CARD, "overflow-hidden")}>
        <div className={cn("divide-y p-6 sm:p-7", DIVIDE)}>
          {preferenceLoading ? (
            <p className="m-0 flex items-center gap-2 text-[13px] text-slate-500" role="status">
              <Loader2 className="size-4 animate-spin" aria-hidden="true" />正在读取隐私偏好…
            </p>
          ) : preferenceError || !preference ? (
            <div className="pb-4">
              <p className="m-0 text-[13px] text-rose-600" role="alert">{preferenceError ?? "隐私偏好暂不可用。"}</p>
              <button type="button" onClick={() => void loadPreference()} className={cn(BTN_SECONDARY, "mt-3 h-9 px-4")}>重新读取</button>
            </div>
          ) : (
            <>
              <div className="flex items-center justify-between gap-4 pb-4">
                <div>
                  <div className="text-[13.5px] font-medium text-slate-900">自动使用个人背景与经历</div>
                  <div className={cn(HINT, "mt-0.5")}>关闭后新报告仅基于岗位 JD 生成。</div>
                </div>
                <Toggle
                  checked={privacy.use_personal_background}
                  onChange={(next) => void updatePrivacy({ ...privacy, use_personal_background: next })}
                  label="切换个人背景"
                  disabled={savingPrivacy}
                />
              </div>
              <div className="flex items-center justify-between gap-4 py-4">
                <div>
                  <div className="text-[13.5px] font-medium text-slate-900">自动引用已收藏资料</div>
                  <div className={cn(HINT, "mt-0.5")}>生成方案与报告时优先检索你的收藏资料。</div>
                </div>
                <Toggle
                  checked={privacy.use_saved_sources}
                  onChange={(next) => void updatePrivacy({ ...privacy, use_saved_sources: next })}
                  label="切换收藏资料"
                  disabled={savingPrivacy}
                />
              </div>
              {privacyActionError ? (
                <p className="m-0 py-4 text-[12.5px] leading-[1.6] text-rose-600" role="alert">{privacyActionError}</p>
              ) : null}
              {privacyNotice ? <p className="m-0 py-4 text-[12.5px] text-emerald-700" role="status">{privacyNotice}</p> : null}
            </>
          )}

          <div className="flex flex-wrap items-center justify-between gap-4 pt-4">
            <div>
              <div className="text-[13.5px] font-medium text-slate-900">导出全部数据</div>
              <div className={cn(HINT, "mt-0.5")}>打包下载你的背景、岗位、报告与每日安排（JSON）。</div>
            </div>
            <button type="button" onClick={() => void exportData()} disabled={exporting} className={cn(BTN_SECONDARY, "h-9 px-4")}>
              {exporting ? "正在生成…" : exportFailed ? "重试导出" : "导出"}
            </button>
          </div>
          {exportNotice ? (
            <p className={cn("m-0 pt-4 text-[12.5px] leading-[1.6]", exportFailed ? "text-rose-600" : "text-slate-600")} role={exportFailed ? "alert" : "status"}>
              {exportNotice}
            </p>
          ) : null}
        </div>
      </section>

      <section className={cn(CARD, "px-6 py-4 sm:px-7")}>
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="min-w-0">
            <div className="text-[13.5px] font-medium text-slate-900">危险操作</div>
            <div className={cn(HINT, "mt-0.5")}>清空会删除报告、准备记录与每日安排；注销会永久删除账户与全部数据。</div>
          </div>
          <div className="flex shrink-0 items-center gap-1 text-[13px]">
            <button type="button" onClick={() => void clearHistory()} disabled={clearing || deleting} className={DANGER_LINK}>
              {clearing ? "正在清空…" : "清空历史记录与报告"}
            </button>
            <button type="button" onClick={() => void removeAccount()} disabled={deleting || clearing} className={DANGER_LINK}>
              {deleting ? "正在注销…" : "注销账户"}
            </button>
          </div>
        </div>
        {dangerError ? <p className="m-0 mt-3 text-[12.5px] leading-[1.6] text-rose-600" role="alert">{dangerError}</p> : null}
        {dangerNotice ? <p className="m-0 mt-3 text-[12.5px] leading-[1.6] text-emerald-700" role="status">{dangerNotice}</p> : null}
      </section>

      {confirmDialog}
      {passwordOpen ? (
        <PasswordDialog
          onClose={() => setPasswordOpen(false)}
          onUpdated={(next, notice) => {
            setAccount(next);
            setAccountActionError(null);
            setAccountNotice(notice);
          }}
        />
      ) : null}
      {emailOpen && account ? (
        <EmailDialog
          account={account}
          onClose={() => setEmailOpen(false)}
          onUnavailable={() => { setEmailRefused(true); setEmailOpen(false); }}
          onUpdated={(next, notice) => {
            setAccount(next);
            setAccountActionError(null);
            setAccountNotice(notice || null);
          }}
        />
      ) : null}
    </div>
  );
}

/* ───────────────────────── 壳：3 个下划线 Tab ───────────────────────── */

const TABS: { id: SettingsTab; label: string }[] = [
  { id: "model", label: "模型配置" },
  { id: "prefs", label: "偏好设置" },
  { id: "account", label: "账户与隐私" },
];

export default function SettingsWorkspace({ tab }: { tab: SettingsTab }) {
  return (
    <div className="mx-auto w-full max-w-[1040px] px-6 pb-16 pt-9 sm:px-8">
      <header className="space-y-1">
        <h1 className="m-0 text-[24px] font-semibold leading-tight tracking-[-0.025em] text-slate-900">设置</h1>
        <p className="m-0 text-[14px] text-slate-500">管理你的模型服务、准备偏好与账户。</p>
      </header>

      <nav className="mt-6 flex flex-wrap items-center gap-7 border-b border-slate-900/[0.08]" aria-label="设置分类">
        {TABS.map((item) => (
          <Link
            key={item.id}
            href={{ pathname: "/settings", query: { tab: item.id } }}
            aria-current={item.id === tab ? "page" : undefined}
            className={cn(
              "-mb-px cursor-pointer border-0 border-b-2 bg-transparent pb-3 pt-2.5 text-[13.5px] font-medium whitespace-nowrap no-underline transition-colors duration-[130ms]",
              item.id === tab
                ? "border-[#0066ff] font-semibold text-slate-900"
                : "border-transparent text-slate-500 hover:text-slate-900",
            )}
          >
            {item.label}
          </Link>
        ))}
      </nav>

      <div className="mt-5">
        {tab === "model" ? <ModelSettings /> : null}
        {tab === "prefs" ? <PreferenceSettings /> : null}
        {tab === "account" ? <AccountSettingsPanel /> : null}
      </div>
    </div>
  );
}
