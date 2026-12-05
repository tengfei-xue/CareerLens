"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Button } from "../../../components/ui/shadcn/button";
import { Surface, SurfaceHead } from "../../../components/ui/page-header";
import { ListRow } from "../../../components/ui/list-row";
import SettingsSection from "../../../components/settings/settings-section";
import { ErrorNotice, LoadingRegion } from "../../../components/ui/states";
import { API_CREDENTIALS, API_ORIGIN } from "../../../lib/api-credentials";
import { endAccountSession } from "../../../lib/account-session";
import { fetchOperationsAccess, OperationsApiError } from "../../../lib/operations-api";

const SECTION = "py-0";
const DATA_USE = "m-0 grid [&>div]:grid [&>div]:grid-cols-[minmax(0,160px)_minmax(0,1fr)] [&>div]:gap-x-6 [&>div]:gap-y-1 [&>div]:border-b [&>div]:border-line-quiet [&>div]:py-2.5 [&>div]:last:border-b-0 max-[720px]:[&_>div]:grid-cols-[minmax(0,1fr)] [&_dt]:text-13 [&_dt]:font-(--weight-control) [&_dt]:text-ink-muted [&_dd]:m-0 [&_dd]:min-w-0 [&_dd]:text-13 [&_dd]:leading-[1.6] [&_dd]:text-ink-secondary [&_dd]:[overflow-wrap:anywhere]";
const RELATED = "flex min-w-0 flex-wrap items-center justify-between gap-x-8 gap-y-2 border-t border-line pt-4";

type AccountState = "loading" | "oidc" | "controlled_local" | "signed_out" | "unassigned" | "unavailable";

export default function AccountSecurityPage() {
  const [state, setState] = useState<AccountState>("loading");
  const [attempt, setAttempt] = useState(0);
  const [loggingOut, setLoggingOut] = useState(false);
  const [logoutFailed, setLogoutFailed] = useState(false);
  const logoutActive = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    setState("loading");
    void fetchOperationsAccess(controller.signal).then(({ identity_mode: mode }) => {
      if (!controller.signal.aborted) setState(mode);
    }).catch((error: unknown) => {
      if (controller.signal.aborted) return;
      if (API_CREDENTIALS === "include" && error instanceof OperationsApiError && error.status === 401) {
        setState("signed_out");
      } else if (API_CREDENTIALS === "include" && error instanceof OperationsApiError && error.status === 403) {
        setState("unassigned");
      } else {
        setState("unavailable");
      }
    });
    return () => controller.abort();
  }, [attempt]);

  async function logout() {
    if (logoutActive.current) return;
    logoutActive.current = true;
    setLoggingOut(true);
    setLogoutFailed(false);
    try {
      await endAccountSession();
      window.location.replace("/");
    } catch {
      setLogoutFailed(true);
      setLoggingOut(false);
      logoutActive.current = false;
    }
  }

  const canEndSession = state === "oidc" || state === "unassigned";
  return (
    <div className="flex w-full min-w-0 flex-1 flex-col gap-6 *:min-w-0">
      <SettingsSection
        description="查看当前登录方式与工作区访问状态。"
        actions={canEndSession ? (
          <Button variant="destructive" type="button" disabled={loggingOut} onClick={() => void logout()}>
            {loggingOut ? "正在退出…" : "退出登录"}
          </Button>
        ) : null}
      />
      {logoutFailed ? <ErrorNotice>未能确认已退出，请重新尝试退出。</ErrorNotice> : null}
      {state === "loading" ? <LoadingRegion label="正在读取账户状态…" /> : null}
      {state === "unavailable" ? <ErrorNotice title="账户状态暂不可用" actions={
        <Button variant="secondary" onClick={() => setAttempt(value => value + 1)}>重新读取</Button>
      }>请检查服务连接后重试。</ErrorNotice> : null}
    {state === "signed_out" ? <Surface>
      <SurfaceHead title="尚未登录" note="登录后可访问你的工作区数据。" />
      <section className={SECTION}>
        <Button asChild><a href={API_ORIGIN + "/auth/login"}>登录</a></Button>
      </section>
    </Surface> : null}
    {state === "oidc" || state === "controlled_local" || state === "unassigned" ? (
      <>
        <Surface labelledBy="session-heading">
          <SurfaceHead id="session-heading" title="当前会话" note="密码与登录凭据由你的组织管理。" />
          <section className={SECTION}>
            <dl className={DATA_USE}>
              <div><dt>登录方式</dt><dd>{state === "controlled_local" ? "本地工作区" : "组织账号登录"}</dd></div>
              <div><dt>状态</dt><dd>{
                state === "controlled_local" ? "本地访问已启用" : state === "unassigned" ? "账户没有可用的工作区" : "已登录"
              }</dd></div>
              <div><dt>可访问范围</dt><dd>仅当前工作区。其他工作区的背景、岗位与任务不可见。</dd></div>
            </dl>
            <div className="mt-5 border-t border-line-quiet pt-4">
              <p className="m-0 max-w-[62ch] text-13 leading-(--line-prose) text-ink-secondary">保存背景或偏好不代表同意把资料发送给模型；每次准备开始前都需要确认处理范围。</p>
            </div>
          </section>
        </Surface>
        <Surface labelledBy="workspace-heading">
          <SurfaceHead id="workspace-heading" title="工作区里有什么" note="以下内容都属于当前工作区，随账户一起访问。" />
          <section className={SECTION}>
            {[
              { label: "个人背景", detail: "经历、技能与求职方向", href: "/profile" },
              { label: "目标岗位", detail: "已保存的岗位与能力差距", href: "/roles" },
              { label: "准备任务与成果", detail: "方案、执行记录与报告", href: "/research/history" },
              { label: "学习资料与长期记忆", detail: "收藏、笔记与已确认事实", href: "/sources" },
            ].map((item) => (
              <ListRow
                key={item.href}
                interactive
                title={<Link className="text-ink no-underline underline-offset-3 hover:text-action hover:underline" href={item.href}>{item.label}</Link>}
                detail={item.detail}
                actions={<Link className="text-12 text-ink-secondary no-underline underline-offset-3 hover:text-action hover:underline" href={item.href}>打开</Link>}
              />
            ))}
          </section>
        </Surface>
        <footer className={RELATED}>
          <span className="text-12 text-ink-muted">相关设置</span>
          <div className="flex flex-wrap items-center gap-x-6 gap-y-1">
            <Link className="text-13 font-(--weight-control) text-ink-secondary no-underline underline-offset-3 hover:text-action hover:underline" href="/settings/privacy">数据与隐私</Link>
            <Link className="text-13 font-(--weight-control) text-ink-secondary no-underline underline-offset-3 hover:text-action hover:underline" href="/settings">使用偏好</Link>
          </div>
        </footer>
      </>
    ) : null}
  </div>
  );
}
