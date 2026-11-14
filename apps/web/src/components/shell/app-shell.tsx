"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import Icon from "../ui/icon";
import PrimaryNav, { currentNavItem } from "./primary-nav";

type Crumb = { href?: string; label: string };

const TASK_SECTIONS: Array<{ suffix: string; label: string }> = [
  { suffix: "/plan", label: "计划确认" },
  { suffix: "/report", label: "研究报告" },
  { suffix: "/sources", label: "研究资料" },
  { suffix: "/recovery", label: "失败与恢复" },
];

export function crumbsFor(pathname: string): Crumb[] {
  if (pathname === "/") return [{ label: "总览" }];
  if (pathname === "/research/history") return [{ label: "研究历史" }];
  if (pathname === "/research/new") return [{ href: "/research/history", label: "研究历史" }, { label: "新建研究" }];
  if (pathname === "/roles/compare") return [{ href: "/roles", label: "目标岗位" }, { label: "比较岗位" }];
  if (pathname === "/preparation") return [{ label: "准备工作" }];
  if (pathname === "/admin/operations") return [{ href: "/settings", label: "设置与隐私" }, { label: "运维诊断" }];
  const taskMatch = /^\/research\/([^/]+)(.*)$/.exec(pathname);
  if (taskMatch) {
    const [, taskId, rest] = taskMatch;
    const section = TASK_SECTIONS.find((item) => item.suffix === rest);
    return [
      { href: "/research/history", label: "研究历史" },
      { href: `/research/${taskId}`, label: `任务 ${taskId!.slice(0, 8)}` },
      ...(section ? [{ label: section.label }] : []),
    ];
  }
  const item = currentNavItem(pathname);
  return [{ label: item?.label ?? "工作区" }];
}

type HealthState = "unknown" | "ready" | "down";

function ServiceState() {
  const [state, setState] = useState<HealthState>("unknown");

  const check = useCallback(async () => {
    try {
      const response = await fetch("/api/health", { cache: "no-store", signal: AbortSignal.timeout(6000) });
      setState(response.ok ? "ready" : "down");
    } catch {
      setState("down");
    }
  }, []);

  useEffect(() => {
    void check();
    const timer = window.setInterval(() => {
      if (!document.hidden) void check();
    }, 60000);
    return () => window.clearInterval(timer);
  }, [check]);

  const label = state === "ready" ? "本地工作区可用" : state === "down" ? "研究服务暂不可用" : "正在检查服务";
  const tone = state === "ready" ? "is-ready" : state === "down" ? "is-down" : "";
  return (
    <span className={`sync-state ${tone}`.trim()} role="status" aria-live="polite">
      <i aria-hidden="true" />
      {label}
    </span>
  );
}

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname() ?? "/";
  const [navOpen, setNavOpen] = useState(false);
  const mainRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    setNavOpen(false);
  }, [pathname]);

  const crumbs = crumbsFor(pathname);

  return (
    <div className="app-shell" data-nav-open={navOpen ? "true" : "false"}>
      <a className="skip-link" href="#workspace-content">
        跳到主要内容
      </a>

      <aside className="rail" id="workspace-rail" data-open={navOpen ? "true" : "false"} aria-label="工作区侧栏">
        <Link className="rail-brand" href="/">
          <span className="rail-mark" aria-hidden="true">CR</span>
          <span className="rail-wordmark">
            CR / PERSONAL AGENT
            <small>求职研究空间</small>
          </span>
        </Link>

        <div className="rail-workspace">
          <span className="rail-avatar" aria-hidden="true">本</span>
          <span>
            <strong>本地工作区</strong>
            <small>单一受信任身份</small>
          </span>
        </div>

        <PrimaryNav pathname={pathname} onNavigate={() => setNavOpen(false)} />

        <div className="rail-foot">
          <p className="rail-note">
            <Icon name="shield" size={13} />
            <span>只显示服务端返回的真实状态</span>
          </p>
          <div className="rail-identity">
            <span className="rail-avatar" aria-hidden="true">本</span>
            <span>
              <strong>本机用户</strong>
              <small>v1 受控本地身份</small>
            </span>
          </div>
        </div>
      </aside>

      <div className="main-column">
        <header className="topbar">
          <div className="crumbs">
            <button
              className="btn btn-icon mobile-nav-toggle"
              type="button"
              aria-expanded={navOpen}
              aria-controls="workspace-rail"
              aria-label={navOpen ? "收起导航" : "展开导航"}
              onClick={() => setNavOpen((open) => !open)}
            >
              <Icon name={navOpen ? "close" : "menu"} />
            </button>
            {crumbs.map((crumb, index) => (
              <span key={`${crumb.label}-${index}`} className="crumbs-part">
                {index > 0 && <span className="crumb-slash" aria-hidden="true">/</span>}
                {crumb.href ? <Link href={crumb.href}>{crumb.label}</Link> : <strong>{crumb.label}</strong>}
              </span>
            ))}
          </div>
          <div className="top-actions">
            <ServiceState />
            <Link className="btn btn-icon" href="/settings" aria-label="设置与隐私" title="设置与隐私">
              <Icon name="gear" />
            </Link>
            <span className="rail-avatar" aria-hidden="true">本</span>
          </div>
        </header>

        <main className="content" id="workspace-content" tabIndex={-1} ref={mainRef}>
          {children}
        </main>
      </div>
    </div>
  );
}
