"use client";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { LogOut, Settings2, Shield, UserRound } from "lucide-react";
import { API_CREDENTIALS } from "../../lib/api-credentials";
import { endAccountSession } from "../../lib/account-session";
import { fetchAccountAvatarBlob, fetchAccountSettings } from "../../lib/account-settings-api";
import { OperationsApiError } from "../../lib/operations-api";
import { confirmWorkspaceAccess, resetWorkspaceAccess } from "../../lib/workspace-access";
import { subscribeAccountChanged } from "../../lib/account-events";
import Icon from "../ui/icon";
import { cn } from "../ui/lib/utils";
import { Button } from "../ui/shadcn";

const sessionAuth = API_CREDENTIALS === "include";

export default function AccountMenu({ compact = false }: { compact?: boolean }) {
  const [state, setState] = useState<"checking" | "allowed" | "denied" | "signed_out" | "unassigned" | "error">("checking");
  const [signingOut, setSigningOut] = useState(false);
  const [logoutError, setLogoutError] = useState(false);
  const [displayName, setDisplayName] = useState<string | null>(null);
  const [avatarUrl, setAvatarUrl] = useState<string | null>(null);
  const logoutActive = useRef(false);
  const avatarObjectUrl = useRef<string | null>(null);
  const accountRequest = useRef(0);
  const accessRequest = useRef(0);
  const showAvatar = useCallback((blob: Blob | null) => {
    const next = blob ? URL.createObjectURL(blob) : null;
    if (avatarObjectUrl.current) URL.revokeObjectURL(avatarObjectUrl.current);
    avatarObjectUrl.current = next;
    /* blob 地址每次拉取都是全新 URL，天然绕开旧图缓存，不需要再拼版本参数。 */
    setAvatarUrl(next);
  }, []);
  useEffect(() => () => {
    if (avatarObjectUrl.current) URL.revokeObjectURL(avatarObjectUrl.current);
  }, []);
  const loadAccount = useCallback(() => {
    const request = accountRequest.current + 1;
    accountRequest.current = request;
    void fetchAccountSettings().then((account) => {
      if (accountRequest.current !== request) return;
      setDisplayName(account.display_name || null);
      if (!account.has_avatar) { showAvatar(null); return; }
      void fetchAccountAvatarBlob().then((blob) => {
        if (accountRequest.current === request) showAvatar(blob);
      }).catch(() => { if (accountRequest.current === request) showAvatar(null); });
    }).catch(() => { /* 账户信息读不到时保持现状，不打断权限状态展示。 */ });
  }, [showAvatar]);
  const check = useCallback(() => {
    const request = ++accessRequest.current;
    setState("checking");
    void confirmWorkspaceAccess().then((access) => {
      if (accessRequest.current !== request) return;
      setState(access.allowed ? "allowed" : "denied");
    }).catch((error: unknown) => {
      if (accessRequest.current !== request) return;
      if (sessionAuth && error instanceof OperationsApiError && error.status === 401) setState("signed_out");
      else if (sessionAuth && error instanceof OperationsApiError && error.status === 403) setState("unassigned");
      else setState("error");
    });
  }, []);
  useEffect(() => {
    if (sessionAuth) check();
  }, [check]);
  /* 设置页改完昵称或头像后重新确认权限，并真实拉取一次账户信息刷新侧栏显示。 */
  useEffect(() => subscribeAccountChanged(() => {
    check();
    if (sessionAuth) loadAccount();
  }), [check, loadAccount]);
  useEffect(() => {
    if (sessionAuth) loadAccount();
  }, [loadAccount]);
  async function logout() {
    if (logoutActive.current) return;
    logoutActive.current = true;
    setSigningOut(true); setLogoutError(false);
    try {
      await endAccountSession();
      resetWorkspaceAccess();
      window.location.replace("/");
    } catch {
      setLogoutError(true); setSigningOut(false); logoutActive.current = false;
    }
  }
  if (state === "signed_out") return (
    /* 内容区已经有一个实心的登录主按钮；侧栏这个是同一个动作的入口，
       不能再占一个主按钮层级，否则页面上同时出现两个“最重要的事”。 */
    <Button asChild variant="link" className="w-full justify-start px-2 text-13">
      <a href="/auth">登录</a>
    </Button>
  );
  const canLogout = sessionAuth && (state === "allowed" || state === "denied" || state === "unassigned");
  const name = displayName || "账户";
  const initial = name.trim().slice(0, 1).toUpperCase();
  const itemClass = "flex min-h-(--control-h) items-center gap-2.5 rounded-lg px-3 py-2 text-[13px] font-medium text-slate-700 no-underline hover:bg-slate-900/[0.04]";
  return <details className="group relative w-full" onToggle={(event) => {
    if (event.currentTarget.open && !logoutActive.current) check();
  }}>
    <summary aria-label="账户菜单" className={compact
      ? "flex min-h-(--control-h) w-full cursor-pointer list-none items-center gap-2 rounded-control px-2 py-1 text-sidebar-ink hover:bg-sidebar-hover outline-none focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/25 [&::-webkit-details-marker]:hidden"
      : "flex min-h-(--control-h) cursor-pointer list-none items-center gap-2 rounded-control px-2 py-1 text-ink hover:bg-surface-muted outline-none focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/25 [&::-webkit-details-marker]:hidden"}>
      <span className="grid size-[28px] flex-none place-items-center overflow-hidden rounded-full bg-slate-100 text-[12.5px] font-semibold text-slate-600" aria-hidden="true">
        {avatarUrl ? <img src={avatarUrl} alt="" className="size-full object-cover" /> : <span>{initial}</span>}
      </span>
      <span className="min-w-0 flex-1 truncate text-13 font-semibold text-sidebar-ink max-lg:hidden">{name}</span>
      <Icon name="chevron" size={14} className="flex-none text-sidebar-muted max-lg:hidden" />
    </summary>
    <div className="absolute bottom-full left-0 z-35 mb-2 hidden w-56 rounded-xl border border-slate-900/[0.08] bg-white p-1.5 shadow-lg group-open:block">
      <div className="flex items-center gap-2.5 px-3 py-2">
        <span className="grid size-[28px] flex-none place-items-center overflow-hidden rounded-full bg-slate-100 text-[12.5px] font-semibold text-slate-600" aria-hidden="true">
          {avatarUrl ? <img src={avatarUrl} alt="" className="size-full object-cover" /> : <span>{initial}</span>}
        </span>
        <span className="min-w-0 truncate text-[13px] font-semibold text-slate-900">{name}</span>
      </div>
      <Link className={itemClass} href="/settings?tab=model">
        <Settings2 size={16} className="flex-none text-slate-500" aria-hidden="true" />
        <span>模型配置</span>
      </Link>
      <Link className={itemClass} href="/settings?tab=account">
        <UserRound size={16} className="flex-none text-slate-500" aria-hidden="true" />
        <span>账户与隐私</span>
      </Link>
      {state === "checking" ? <p className="mx-3 mb-2 mt-1 text-12 text-slate-500" role="status">{sessionAuth ? "正在检查登录状态…" : "正在检查管理权限…"}</p> : null}
      {state === "allowed" ? <Link className={itemClass} href="/admin/operations">
        <Shield size={16} className="flex-none text-slate-500" aria-hidden="true" />
        <span>管理员控制台</span>
      </Link> : null}
      {state === "unassigned" ? <p className="mx-2 mb-2 mt-1 text-12 text-ink-muted" role="status">当前账户没有可用的工作区</p> : null}
      {state === "error" ? <div className="border-t border-line-quiet p-2"><p className="m-0" role="status">{sessionAuth ? "暂时无法检查登录状态" : "暂时无法检查管理权限"}</p><Button type="button" variant="link" className="mt-1 text-12" onClick={check}>{sessionAuth ? "重新检查登录状态" : "重新检查管理权限"}</Button></div> : null}
      {canLogout ? <div className={cn("mt-1 border-t border-slate-900/[0.06] p-1.5")}>
        <button type="button" disabled={signingOut} onClick={() => void logout()} className="flex min-h-(--control-h) w-full items-center gap-2.5 rounded-lg px-3 py-2 text-[13px] font-medium text-slate-600 no-underline hover:bg-rose-50 hover:text-rose-600 disabled:cursor-not-allowed disabled:opacity-60">
          <LogOut size={16} className="flex-none" aria-hidden="true" />
          <span>{signingOut ? "正在退出…" : "退出登录"}</span>
        </button>
        {logoutError ? <p className="m-0 text-12 text-danger" role="alert">暂时无法确认已退出，请重试。</p> : null}
      </div> : null}
    </div>
  </details>;
}
