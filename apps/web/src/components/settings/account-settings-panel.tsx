"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Eye, EyeOff, Loader2, X } from "lucide-react";
import { BTN_PRIMARY } from "../ui/saas-surface";
import { cn } from "../ui/lib/utils";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "../ui/shadcn/dialog";
import { useConfirm } from "../ui/use-confirm";
import { useUnsavedGuard } from "./unsaved-guard";
import { notifyAccountChanged } from "../../lib/account-events";
import { endAccountSession } from "../../lib/account-session";
import { resetWorkspaceAccess } from "../../lib/workspace-access";
import { personalExportErrorMessage, requestPersonalExport, savePersonalExport } from "../../lib/privacy-api";
import { clearLocalData } from "../../lib/privacy-storage";
import { deletionObstacles, personalDeletionErrorMessage, requestDeletionPreview } from "../../lib/personal-deletion-api";
import ModelUsagePanel from "./model-usage-panel";
import PrivacyAuthorizationList from "./privacy-authorization-list";
import {
  DEFAULT_CONTEXT_PRIVACY,
  fetchPreferences,
  PreferencesApiError,
  savePreferences,
  type ContextPrivacyPreferences,
  type Preferences,
} from "../../lib/preferences-api";
import {
  AccountSettingsApiError,
  changeAccountPassword,
  clearResearchHistory,
  deleteAccount,
  fetchAccountAvatarBlob,
  fetchAccountSettings,
  saveAccountProfile,
  uploadAccountAvatar,
  type AccountSettings,
} from "../../lib/account-settings-api";
import { useSettingsToast } from "./settings-toast";
import { settingsErrorMessage } from "../../lib/settings-api-error";
import { SaveButton, Toggle, CARD, BTN_SECONDARY, HINT, HAIRLINE, INPUT } from "./settings-controls";

const DANGER_LINK = "cursor-pointer rounded-lg border-0 bg-transparent px-2.5 py-1.5 font-medium text-red-600/80 transition-colors duration-[140ms] hover:bg-red-50 hover:text-red-600 disabled:cursor-not-allowed disabled:opacity-50";

/* 浏览器报出的 MIME 不统一（Windows 上 JPG 常是 image/pjpeg，部分系统干脆为空），
   所以扩展名也放行，真实类型由后端按文件头判断。 */
const AVATAR_ACCEPT = ".jpg,.jpeg,.png,.webp,image/jpeg,image/jpg,image/png,image/webp";
const CLOSE_ICON = "cursor-pointer rounded-lg border-0 bg-transparent p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 disabled:cursor-not-allowed";
const MODEL_USAGE_OPEN_KEY = "cr:settings:model-usage-open";
const MODEL_AUTHORIZATIONS_OPEN_KEY = "cr:settings:model-authorizations-open";

function readDisclosure(key: string): boolean {
  try { return window.localStorage.getItem(key) === "1"; } catch { return false; }
}

function writeDisclosure(key: string, open: boolean): void {
  try { window.localStorage.setItem(key, open ? "1" : "0"); } catch { /* storage can be unavailable */ }
}

function PasswordDialog({ onClose, onUpdated }: {
  onClose: () => void;
  onUpdated: (next: AccountSettings, notice: string) => void;
}) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [showCurrent, setShowCurrent] = useState(false);
  const [showNext, setShowNext] = useState(false);
  const [loginRequired, setLoginRequired] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!current || next.length < 12) return;
    setBusy(true); setError(null);
    try {
      const result = await changeAccountPassword(current, next);
      if (!result.session_created) {
        resetWorkspaceAccess();
        setCurrent("");
        setNext("");
        setLoginRequired(true);
        return;
      }
      onUpdated(result, "登录密码已更新");
      onClose();
    } catch (cause) {
      setError(settingsErrorMessage(cause, "密码修改未完成，请重试。"));
    } finally { setBusy(false); }
  }

  if (loginRequired) return (
    <Dialog open>
      <DialogContent className="max-w-[440px] gap-4 rounded-2xl p-6" showCloseButton={false}>
        <DialogTitle>登录密码已更新</DialogTitle>
        <DialogDescription>请使用新密码重新登录。</DialogDescription>
        <a href="/auth" className={cn(BTN_PRIMARY, "h-9 px-4")}>返回登录</a>
      </DialogContent>
    </Dialog>
  );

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

export default function AccountSettingsPanel() {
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
  const [accountActionError, setAccountActionError] = useState<string | null>(null);
  const [passwordOpen, setPasswordOpen] = useState(false);
  const [signingOut, setSigningOut] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [dangerNotice, setDangerNotice] = useState<string | null>(null);
  const [dangerError, setDangerError] = useState<string | null>(null);
  const [usageOpen, setUsageOpen] = useState(false);
  const [authorizationsOpen, setAuthorizationsOpen] = useState(false);
  const [usageBlocked, setUsageBlocked] = useState(false);
  const [checking, setChecking] = useState(false);
  const previewRequest = useRef<AbortController | null>(null);
  const usageSection = useRef<HTMLDetailsElement>(null);

  useEffect(() => {
    setUsageOpen(readDisclosure(MODEL_USAGE_OPEN_KEY));
    setAuthorizationsOpen(readDisclosure(MODEL_AUTHORIZATIONS_OPEN_KEY));
  }, []);

  const [preference, setPreference] = useState<Preferences | null>(null);
  const [preferenceLoading, setPreferenceLoading] = useState(true);
  const [preferenceError, setPreferenceError] = useState<string | null>(null);
  const [privacy, setPrivacy] = useState<ContextPrivacyPreferences>(DEFAULT_CONTEXT_PRIVACY);
  const [savingPrivacy, setSavingPrivacy] = useState(false);
  const [privacyActionError, setPrivacyActionError] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [exportNotice, setExportNotice] = useState<string | null>(null);
  const [exportFailed, setExportFailed] = useState(false);
  const showToast = useSettingsToast();

  const fileInput = useRef<HTMLInputElement | null>(null);
  const avatarObjectUrl = useRef<string | null>(null);
  const exportRequest = useRef<AbortController | null>(null);
  const accountBusy = useRef(false);
  const preferenceBusy = useRef(false);
  const sessionAuth = account?.auth_method === "local";

  const loadAccount = useCallback(async () => {
    if (accountBusy.current) return;
    accountBusy.current = true; setAccountLoading(true); setAccountError(null); setAccountConflict(false);
    try {
      const value = await fetchAccountSettings();
      setAccount(value); setNameDraft(value.display_name);
    } catch (cause) {
      setAccountError(settingsErrorMessage(cause, "暂时无法读取账户信息，请检查服务连接后重试。"));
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
    return () => { exportRequest.current?.abort(); previewRequest.current?.abort(); };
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
    setUploadingAvatar(true); setAvatarError(null); setAccountActionError(null);
    try {
      setAccount(await uploadAccountAvatar(file));
      setAvatarVersion((value) => value + 1);
      showToast("头像已更新");
      notifyAccountChanged();
    } catch (cause) {
      setAvatarError(settingsErrorMessage(cause, "头像上传未完成，请重试。"));
    } finally { setUploadingAvatar(false); }
  }

  async function saveName(): Promise<boolean> {
    if (!account || savingName) return false;
    const value = nameDraft.trim();
    if (!value || value.length > 80) { setAccountActionError("昵称需在 1 到 80 个字符之间。"); return false; }
    setSavingName(true); setAccountActionError(null);
    try {
      const next = await saveAccountProfile(value, account.revision);
      setAccount(next); setNameDraft(next.display_name);
      showToast("昵称已保存");
      notifyAccountChanged();
      return true;
    } catch (cause) {
      setAccountActionError(settingsErrorMessage(cause, "昵称保存未完成，请重试。"));
      /* 版本冲突后旧 revision 再也存不进去，必须给一条重新读取的出路。 */
      if (cause instanceof AccountSettingsApiError && cause.status === 409) setAccountConflict(true);
      return false;
    } finally { setSavingName(false); }
  }

  const nameDirty = account !== null && nameDraft.trim() !== account.display_name;
  const revertName = useCallback(() => {
    setNameDraft(account?.display_name ?? "");
    setAccountActionError(null); setAccountConflict(false);
  }, [account]);

  useUnsavedGuard({ dirty: nameDirty, saving: savingName, save: saveName, revert: revertName });

  async function updatePrivacy(next: ContextPrivacyPreferences) {
    if (!preference || savingPrivacy) return;
    setSavingPrivacy(true); setPrivacyActionError(null);
    try {
      const result = await savePreferences(
        preference.revision,
        { time_budget_seconds: preference.time_budget_seconds, timezone: preference.timezone },
        preference.reminders, preference.learning_updates, undefined, next,
      );
      setPreference(result); setPrivacy({ ...result.privacy }); showToast("已保存");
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
    if (signingOut || !sessionAuth) return;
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

  async function confirmDeletion(scope: "history" | "account") {
    if (clearing || deleting || previewRequest.current) return false;
    const controller = new AbortController();
    previewRequest.current = controller;
    setChecking(true); setDangerError(null); setDangerNotice(null); setUsageBlocked(false);
    try {
      const { counts } = await requestDeletionPreview(controller.signal);
      if (controller.signal.aborted) return false;
      const obstacles = deletionObstacles(counts, scope);
      if (obstacles.length) {
        setUsageBlocked(counts.unresolved_model_usage > 0);
        setDangerError(obstacles.join(" "));
        return false;
      }
      const impact = `当前工作区有 ${counts.tasks} 个准备任务、${counts.reports} 份报告、${counts.preparation_drafts} 份草案和 ${counts.preparation_schedules} 份日程。`;
      return await confirm({
        title: scope === "history" ? "清空历史记录与报告？" : "确定注销账户？",
        description: impact + (scope === "history"
          ? "以上历史记录会被永久清空，个人背景与目标岗位保留。"
          : "注销将永久删除账户及所有活跃工作区中的个人数据，包括已保存的 API 密钥。此操作无法恢复。"),
        confirmLabel: scope === "history" ? "确认清空" : "确认注销",
        danger: true,
      });
    } catch (cause) {
      if (!controller.signal.aborted) setDangerError(personalDeletionErrorMessage(cause));
      return false;
    } finally {
      previewRequest.current = null;
      if (!controller.signal.aborted) setChecking(false);
    }
  }

  async function clearHistory() {
    if (!(await confirmDeletion("history"))) return;
    setClearing(true); setDangerError(null); setDangerNotice(null);
    try {
      const result = await clearResearchHistory();
      setUsageOpen(false);
      setAuthorizationsOpen(false);
      /* 服务端记录已删除，本浏览器里指向这些任务的访问记录也要一起清掉，否则列表会留死链。 */
      const localCleared = clearLocalData("tasks");
      setDangerNotice(
        `已清空 ${result.tasks} 个准备任务、${result.reports} 份报告、${result.preparation_drafts} 份准备草案、${result.schedules} 条每日安排。个人背景与目标岗位保留。`
        + (localCleared ? "本浏览器的任务访问记录也已清理。" : "本浏览器的任务访问记录未能清理，可稍后刷新页面。"),
      );
    } catch (cause) {
      setDangerError(settingsErrorMessage(cause, "清空未完成，请检查连接后重试。"));
    } finally { setClearing(false); }
  }

  async function removeAccount() {
    if (!(await confirmDeletion("account"))) return;
    setDeleting(true); setDangerError(null); setDangerNotice(null);
    try {
      await deleteAccount();
      clearLocalData("all");
      resetWorkspaceAccess();
      window.location.replace("/");
    } catch (cause) {
      setDeleting(false);
      setDangerError(settingsErrorMessage(cause, "注销未完成，请检查连接后重试。"));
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
                    accept={AVATAR_ACCEPT}
                    className="sr-only"
                    onChange={(event) => {
                      const file = event.target.files?.[0];
                      event.target.value = "";
                      if (file) void uploadAvatar(file);
                    }}
                  />
                  <div className="min-w-0">
                    <div className="truncate text-[15.5px] font-semibold text-slate-900">{account.display_name || "未设置昵称"}</div>
                    {account.email ? <div className={cn(HINT, "mt-0.5 truncate")}>{account.email}</div> : null}
                    <div className="mt-0.5 text-[11.5px] text-slate-400">点击头像更换 · 支持 JPG / PNG / WebP</div>
                    {avatarError ? (
                      <p className="m-0 mt-1 text-[12px] leading-[1.5] text-rose-600" role="alert">{avatarError}</p>
                    ) : null}
                  </div>
                </div>
                {/* 本机身份没有可退出的会话：直接隐藏按钮，不留一行占位解释。 */}
                {sessionAuth ? (
                  <button type="button" onClick={() => void signOut()} disabled={signingOut} className={cn(BTN_SECONDARY, "h-9 px-4")}>
                    {signingOut ? "正在退出…" : "退出登录"}
                  </button>
                ) : null}
              </div>

              {/* 宽屏下昵称与密码并排：左栏放输入与保存，右栏放密码行，不让按钮贴着卡片最右沿。 */}
              <div className={cn("grid grid-cols-1 gap-x-10 border-t md:grid-cols-2", HAIRLINE)}>
                <div className="flex flex-col justify-between gap-3 py-4 sm:flex-row sm:items-end">
                  <div className="flex min-w-0 flex-col gap-1.5">
                    <label htmlFor="account-name" className="text-[12.5px] text-slate-500">显示昵称</label>
                    <input
                      id="account-name"
                      type="text"
                      value={nameDraft}
                      disabled={savingName}
                      maxLength={80}
                      onChange={(event) => { setNameDraft(event.target.value); setAccountActionError(null); setAccountConflict(false); }}
                      className={cn(INPUT, "h-9 sm:w-[260px]")}
                    />
                  </div>
                  <div className="flex shrink-0 items-center gap-3 self-start sm:self-end">
                    {nameDirty ? (
                      <button type="button" onClick={revertName} disabled={savingName} className={cn(BTN_SECONDARY, "h-9 px-4 text-[13px]")}>还原</button>
                    ) : null}
                    <SaveButton idle={!nameDirty} busy={savingName} onClick={() => void saveName()} />
                  </div>
                </div>

                {/* 只有后端明确说「本机密码可改」才渲染整行；托管或未配置密码时不给占位解释。 */}
                {account.password_change_mode === "local" ? (
                  <div className="flex items-center justify-between gap-4 border-t py-4 md:border-t-0">
                    <div className="min-w-0">
                      <div className="text-[12.5px] text-slate-500">登录密码</div>
                      <p className="m-0 mt-0.5 text-[13.5px] font-medium text-slate-900">已设置</p>
                      <p className="m-0 mt-0.5 text-[12px] leading-[1.6] text-slate-400">可在此修改登录密码。</p>
                    </div>
                    <button
                      type="button"
                      onClick={() => setPasswordOpen(true)}
                      className={cn(BTN_SECONDARY, "h-8 shrink-0 px-3 text-[12.5px]")}
                    >
                      修改密码
                    </button>
                  </div>
                ) : null}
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
        </div>
      </section>

      <section className={cn(CARD, "overflow-hidden")}>
        <div className="p-6 sm:p-7">
          {preferenceLoading ? (
            <p className="m-0 flex items-center gap-2 text-[13px] text-slate-500" role="status">
              <Loader2 className="size-4 animate-spin" aria-hidden="true" />正在读取隐私偏好…
            </p>
          ) : preferenceError || !preference ? (
            <div>
              <p className="m-0 text-[13px] text-rose-600" role="alert">{preferenceError ?? "隐私偏好暂不可用。"}</p>
              <button type="button" onClick={() => void loadPreference()} className={cn(BTN_SECONDARY, "mt-3 h-9 px-4")}>重新读取</button>
            </div>
          ) : (
            /* 宽屏下两个开关并排：每条只在半栏内左右对齐，不让开关和文案隔着半个屏幕。 */
            <div className="grid grid-cols-1 gap-x-10 gap-y-4 md:grid-cols-2">
              <div className={cn("flex items-center justify-between gap-6 pb-4 md:border-r md:pb-0 md:pr-8", HAIRLINE)}>
                <div>
                  <div className="text-[13.5px] font-medium text-slate-900">自动使用个人背景与经历</div>
                  <div className={cn(HINT, "mt-0.5")}>关闭后，新草案将跳过已保存的个人背景和经历。</div>
                </div>
                <Toggle
                  checked={privacy.use_personal_background}
                  onChange={(next) => void updatePrivacy({ ...privacy, use_personal_background: next })}
                  label="切换个人背景"
                  disabled={savingPrivacy}
                />
              </div>
              <div className="flex items-center justify-between gap-6 pt-4 md:pt-0">
                <div>
                  <div className="text-[13.5px] font-medium text-slate-900">自动引用已收藏资料</div>
                  <div className={cn(HINT, "mt-0.5")}>关闭后，新草案只引用未收藏的已发布资料。</div>
                </div>
                <Toggle
                  checked={privacy.use_saved_sources}
                  onChange={(next) => void updatePrivacy({ ...privacy, use_saved_sources: next })}
                  label="切换收藏资料"
                  disabled={savingPrivacy}
                />
              </div>
              {privacyActionError ? (
                <p className="m-0 text-[12.5px] leading-[1.6] text-rose-600 md:col-span-2" role="alert">{privacyActionError}</p>
              ) : null}
            </div>
          )}

          <div className={cn("mt-4 flex flex-wrap items-center justify-between gap-4 border-t pt-4", HAIRLINE)}>
            <div>
              <div className="text-[13.5px] font-medium text-slate-900">导出全部数据</div>
              <div className={cn(HINT, "mt-0.5")}>打包下载你的背景、岗位、报告与每日安排（JSON）。</div>
            </div>
            <button type="button" onClick={() => void exportData()} disabled={exporting} className={cn(BTN_SECONDARY, "h-9 px-4")}>
              {exporting ? "正在生成…" : exportFailed ? "重试导出" : "导出"}
            </button>
          </div>
          <details open={authorizationsOpen} onToggle={(e) => { const open = e.currentTarget.open; setAuthorizationsOpen(open); writeDisclosure(MODEL_AUTHORIZATIONS_OPEN_KEY, open); }} className={cn("mt-4 border-t pt-4", HAIRLINE)}>
            <summary className="cursor-pointer text-[13.5px] font-medium text-slate-900">模型授权记录</summary>
            {authorizationsOpen ? <PrivacyAuthorizationList /> : null}
          </details>
          <details ref={usageSection} open={usageOpen} onToggle={(e) => { const open = e.currentTarget.open; setUsageOpen(open); writeDisclosure(MODEL_USAGE_OPEN_KEY, open); }} className={cn("mt-4 border-t pt-4", HAIRLINE)}>
            <summary className="cursor-pointer text-[13.5px] font-medium text-slate-900">模型用量与核对凭据</summary>
            {usageOpen ? <ModelUsagePanel /> : null}
          </details>
          {exportNotice ? (
            <p className={cn("m-0 pt-4 text-[12.5px] leading-[1.6]", exportFailed ? "text-rose-600" : "text-slate-600")} role={exportFailed ? "alert" : "status"}>
              {exportNotice}
            </p>
          ) : null}
        </div>
      </section>

      <section className={cn(CARD, "px-6 py-4 sm:px-7")}>
        <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div className="min-w-0">
            <div className="text-[13.5px] font-medium text-slate-900">危险操作</div>
            <div className={cn(HINT, "mt-0.5")}>清空会删除报告、准备记录与每日安排。注销会永久删除账户和个人数据。</div>
          </div>
          <div className="flex shrink-0 items-center gap-1 text-[13px] sm:pt-0.5">
            <button type="button" onClick={() => void clearHistory()} disabled={checking || clearing || deleting} className={DANGER_LINK}>
              {clearing ? "正在清空…" : "清空历史记录与报告"}
            </button>
            <button type="button" onClick={() => void removeAccount()} disabled={checking || deleting || clearing} className={DANGER_LINK}>
              {deleting ? "正在注销…" : "注销账户"}
            </button>
          </div>
        </div>
        {checking ? <p className={HINT} role="status">正在核对清理范围…</p> : null}
        {dangerError ? <p className="m-0 mt-3 text-[12.5px] leading-[1.6] text-rose-600" role="alert">{dangerError}</p> : null}
        {usageBlocked ? <button type="button" className="mt-2 cursor-pointer text-[13px] text-blue-700" onClick={() => {
          setUsageOpen(true);
          usageSection.current?.scrollIntoView({ block: "start" });
        }}>查看模型用量</button> : null}
        {dangerNotice ? <p className="m-0 mt-3 text-[12.5px] leading-[1.6] text-emerald-700" role="status">{dangerNotice}</p> : null}
      </section>

      {confirmDialog}
      {passwordOpen ? (
        <PasswordDialog
          onClose={() => setPasswordOpen(false)}
          onUpdated={(next, notice) => {
            setAccount(next);
            setAccountActionError(null);
            showToast(notice);
            notifyAccountChanged();
          }}
        />
      ) : null}
    </div>
  );
}
