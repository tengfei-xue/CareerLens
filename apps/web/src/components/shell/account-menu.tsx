"use client";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { API_CREDENTIALS, API_ORIGIN } from "../../lib/api-credentials";
import { fetchOperationsAccess, OperationsApiError } from "../../lib/operations-api";
import Icon from "../ui/icon";

const oidc = API_CREDENTIALS === "include";

export default function AccountMenu() {
  const [state, setState] = useState<"checking" | "allowed" | "denied" | "signed_out" | "unassigned" | "error">("checking");
  const [signingOut, setSigningOut] = useState(false);
  const [logoutError, setLogoutError] = useState(false);
  const logoutActive = useRef(false);
  const active = useRef<AbortController | null>(null);
  const check = useCallback(() => {
    active.current?.abort();
    const controller = new AbortController(); active.current = controller;
    setState("checking");
    void fetchOperationsAccess(controller.signal).then((access) => {
      if (!controller.signal.aborted) setState(access.allowed ? "allowed" : "denied");
    }).catch((error: unknown) => {
      if (controller.signal.aborted) return;
      if (oidc && error instanceof OperationsApiError && error.status === 401) setState("signed_out");
      else if (oidc && error instanceof OperationsApiError && error.status === 403) setState("unassigned");
      else setState("error");
    });
  }, []);
  useEffect(() => {
    if (oidc) check();
    return () => active.current?.abort();
  }, [check]);
  async function logout() {
    if (logoutActive.current) return;
    logoutActive.current = true;
    setSigningOut(true); setLogoutError(false);
    try {
      const response = await fetch(API_ORIGIN + "/auth/logout", {
        method: "POST", credentials: API_CREDENTIALS, cache: "no-store", redirect: "error",
        signal: AbortSignal.timeout(10000),
      });
      if (response.status !== 204) throw new Error("Logout not confirmed");
      window.location.replace("/");
    } catch {
      setLogoutError(true); setSigningOut(false); logoutActive.current = false;
    }
  }
  if (state === "signed_out") return <a className="btn btn-primary" href={API_ORIGIN + "/auth/login"}>登录</a>;
  const canLogout = oidc && (state === "allowed" || state === "denied" || state === "unassigned");
  return <details className="account-menu" onToggle={(event) => {
    if (event.currentTarget.open && !logoutActive.current) check();
    else if (!oidc) active.current?.abort();
  }}>
    <summary aria-label="账户菜单"><span className="rail-avatar" aria-hidden="true">{oidc ? <Icon name="person" size={17} /> : "本"}</span><Icon name="chevron" size={14} /></summary>
    <div className="account-menu-content"><p>{oidc ? "账户" : "本机工作区"}</p>
      {(!oidc || state === "allowed" || state === "denied") ? <Link href="/settings">个人设置</Link> : null}
      {state === "checking" ? <p role="status">{oidc ? "正在检查登录状态…" : "正在检查管理权限…"}</p> : null}
      {state === "allowed" ? <Link href="/admin/operations">管理员控制台</Link> : null}
      {state === "unassigned" ? <p role="status">当前账户没有可用的工作区</p> : null}
      {state === "error" ? <div className="account-access-error"><p role="status">{oidc ? "暂时无法检查登录状态" : "暂时无法检查管理权限"}</p><button type="button" className="admin-text-button" onClick={check}>{oidc ? "重新检查登录状态" : "重新检查管理权限"}</button></div> : null}
      {canLogout ? <div className="account-access-error">
        <button type="button" className="admin-text-button" disabled={signingOut} onClick={() => void logout()}>{signingOut ? "正在退出…" : "退出登录"}</button>
        {logoutError ? <p role="alert">暂时无法确认已退出，请重试。</p> : null}
      </div> : null}
    </div>
  </details>;
}
