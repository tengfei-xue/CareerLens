"use client";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { fetchOperationsAccess } from "../../lib/operations-api";
import Icon from "../ui/icon";

export default function AccountMenu() {
  const [allowed, setAllowed] = useState(false);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);
  return <details className="account-menu" onToggle={(event) => {
    active.current?.abort();
    if (!event.currentTarget.open) return;
    const controller = new AbortController(); active.current = controller;
    setAllowed(false);
    void fetchOperationsAccess(controller.signal).then((access) => {
      if (!controller.signal.aborted) setAllowed(access.allowed);
    }).catch(() => { if (!controller.signal.aborted) setAllowed(false); });
  }}>
    <summary aria-label="账户菜单"><span className="rail-avatar" aria-hidden="true">本</span><Icon name="chevron" size={14} /></summary>
    <div className="account-menu-content"><p>本机工作区</p><Link href="/settings">个人设置</Link>
      {allowed ? <Link href="/admin/operations">管理员控制台</Link> : null}
    </div>
  </details>;
}
