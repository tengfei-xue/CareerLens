"use client";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { API_CREDENTIALS, API_ORIGIN } from "../../lib/api-credentials";
import { endAccountSession } from "../../lib/account-session";
import { OperationsApiError } from "../../lib/operations-api";
import { confirmWorkspaceAccess, resetWorkspaceAccess } from "../../lib/workspace-access";
import { subscribeAccountChanged } from "../../lib/account-events";
import Icon from "../ui/icon";
import { Button } from "../ui/shadcn";

const oidc = API_CREDENTIALS === "include";

export default function AccountMenu({ compact = false }: { compact?: boolean }) {
  const [state, setState] = useState<"checking" | "allowed" | "denied" | "signed_out" | "unassigned" | "error">("checking");
  const [signingOut, setSigningOut] = useState(false);
  const [logoutError, setLogoutError] = useState(false);
  const logoutActive = useRef(false);
  const check = useCallback(() => {
    setState("checking");
    void confirmWorkspaceAccess().then((access) => {
      setState(access.allowed ? "allowed" : "denied");
    }).catch((error: unknown) => {
      if (oidc && error instanceof OperationsApiError && error.status === 401) setState("signed_out");
      else if (oidc && error instanceof OperationsApiError && error.status === 403) setState("unassigned");
      else setState("error");
    });
  }, []);
  useEffect(() => {
    if (oidc) check();
  }, [check]);
  /* 设置页改完昵称或头像后重新确认一次，侧栏账户显示跟着刷新。 */
  useEffect(() => subscribeAccountChanged(() => { check(); }), [check]);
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
      <a href={API_ORIGIN + "/auth/login"}>登录</a>
    </Button>
  );
  const canLogout = oidc && (state === "allowed" || state === "denied" || state === "unassigned");
  return <details className="group relative w-full" onToggle={(event) => {
    if (event.currentTarget.open && !logoutActive.current) check();
  }}>
    <summary aria-label="账户菜单" className={compact
      ? "flex min-h-(--control-h) w-full cursor-pointer list-none items-center gap-2 rounded-control px-2 py-1 text-sidebar-ink hover:bg-sidebar-hover outline-none focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/25 [&::-webkit-details-marker]:hidden"
      : "flex min-h-(--control-h) cursor-pointer list-none items-center gap-2 rounded-control px-2 py-1 text-ink hover:bg-surface-muted outline-none focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/25 [&::-webkit-details-marker]:hidden"}>
      <span className="grid size-[28px] flex-none place-items-center rounded-pill bg-surface-muted text-[13px] font-(--weight-section) text-ink-secondary" aria-hidden="true"><Icon name="person" size={16} /></span>
      <span className="min-w-0 flex-1 truncate text-13 font-semibold text-sidebar-ink max-lg:hidden">{oidc ? "账户" : "本机账户"}</span>
      <Icon name="chevron" size={14} className="flex-none text-sidebar-muted max-lg:hidden" />
    </summary>
    <div className="absolute bottom-full left-0 z-35 mb-2 hidden w-52 rounded-control border border-line bg-paper p-2 shadow-(--shadow-float) group-open:block">
      <p className="mx-2 mb-2 mt-1 text-12 text-ink-muted">{oidc ? "账户" : "本机测试身份，未启用账号登录。"}</p>
      <Link className="flex min-h-(--control-h) items-center rounded-control px-3 py-2 text-14 text-ink no-underline hover:bg-surface-muted" href="/settings?tab=account">账户与隐私</Link>
      {oidc && (state === "allowed" || state === "denied") ? <Link className="flex min-h-(--control-h) items-center rounded-control px-3 py-2 text-14 text-ink no-underline hover:bg-surface-muted" href="/settings">个人设置</Link> : null}
      {state === "checking" ? <p className="mx-2 mb-2 mt-1 text-12 text-ink-muted" role="status">{oidc ? "正在检查登录状态…" : "正在检查管理权限…"}</p> : null}
      {state === "allowed" ? <Link className="flex min-h-(--control-h) items-center rounded-control px-3 py-2 text-14 text-ink no-underline hover:bg-surface-muted" href="/admin/operations">管理员控制台</Link> : null}
      {state === "unassigned" ? <p className="mx-2 mb-2 mt-1 text-12 text-ink-muted" role="status">当前账户没有可用的工作区</p> : null}
      {state === "error" ? <div className="border-t border-line-quiet p-2"><p className="m-0" role="status">{oidc ? "暂时无法检查登录状态" : "暂时无法检查管理权限"}</p><Button type="button" variant="link" className="mt-1 text-12" onClick={check}>{oidc ? "重新检查登录状态" : "重新检查管理权限"}</Button></div> : null}
      {canLogout ? <div className="border-t border-line-quiet p-2">
        <Button type="button" variant="link" className="text-12" disabled={signingOut} onClick={() => void logout()}>{signingOut ? "正在退出…" : "退出登录"}</Button>
        {logoutError ? <p className="m-0 text-12 text-danger" role="alert">暂时无法确认已退出，请重试。</p> : null}
      </div> : null}
    </div>
  </details>;
}
