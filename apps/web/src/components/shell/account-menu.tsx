"use client";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { fetchOperationsAccess } from "../../lib/operations-api";
import Icon from "../ui/icon";

export default function AccountMenu() {
  const [state, setState] = useState<"checking" | "allowed" | "denied" | "error">("checking");
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);
  const check = () => {
    active.current?.abort();
    const controller = new AbortController(); active.current = controller;
    setState("checking");
    void fetchOperationsAccess(controller.signal).then((access) => {
      if (!controller.signal.aborted) setState(access.allowed ? "allowed" : "denied");
    }).catch(() => { if (!controller.signal.aborted) setState("error"); });
  };
  return <details className="account-menu" onToggle={(event) => {
    if (event.currentTarget.open) check(); else active.current?.abort();
  }}>
    <summary aria-label="账户菜单"><span className="rail-avatar" aria-hidden="true">本</span><Icon name="chevron" size={14} /></summary>
    <div className="account-menu-content"><p>本机工作区</p><Link href="/settings">个人设置</Link>
      {state === "checking" ? <p role="status">正在检查管理权限…</p> : null}
      {state === "allowed" ? <Link href="/admin/operations">管理员控制台</Link> : null}
      {state === "error" ? <div className="account-access-error"><p role="status">暂时无法检查管理权限</p><button type="button" className="admin-text-button" onClick={check}>重新检查管理权限</button></div> : null}
    </div>
  </details>;
}
