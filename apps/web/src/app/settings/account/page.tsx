"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Button } from "../../../components/ui/shadcn/button";
import { Surface, SurfaceHead } from "../../../components/ui/page-header";
import SettingsSection from "../../../components/settings/settings-section";
import { ErrorNotice, LoadingRegion } from "../../../components/ui/states";
import { API_CREDENTIALS, API_ORIGIN } from "../../../lib/api-credentials";
import { endAccountSession } from "../../../lib/account-session";
import { fetchOperationsAccess, OperationsApiError } from "../../../lib/operations-api";

const SECTION = "px-5 py-4";
const ROW = "grid grid-cols-[minmax(0,220px)_minmax(0,1fr)] items-start gap-x-6 gap-y-2 max-[720px]:grid-cols-[minmax(0,1fr)] max-[720px]:gap-y-1";
const DATA_USE = "m-0 grid gap-4 [&>div]:grid [&>div]:grid-cols-[minmax(0,220px)_minmax(0,1fr)] [&>div]:gap-x-6 [&>div]:gap-y-2 max-[720px]:[&_>div]:grid-cols-[minmax(0,1fr)] max-[720px]:[&_>div]:gap-y-1 [&_dt]:text-14 [&_dt]:font-(--weight-control) [&_dd]:m-0 [&_dd]:min-w-0 [&_dd]:text-13 [&_dd]:leading-(--line-prose) [&_dd]:text-ink-secondary [&_dd]:[overflow-wrap:anywhere]";
const WORKSPACE_ROW = "flex min-w-0 items-baseline justify-between gap-x-6 border-b border-line-quiet py-3 last:border-b-0";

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

  return <div className="grid min-w-0 gap-4">
    <SettingsSection description="查看当前登录方式与工作区访问状态。" />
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
    {state === "oidc" || state === "controlled_local" || state === "unassigned" ? <>
      <Surface>
        <SurfaceHead title="当前会话" note="密码与登录凭据由你的组织管理。" />
        <section className={SECTION}>
          <dl className={DATA_USE}>
            <div><dt>登录方式</dt><dd>{state === "controlled_local" ? "本地工作区" : "组织账号登录"}</dd></div>
            <div><dt>状态</dt><dd>{
              state === "controlled_local" ? "本地访问已启用" : state === "unassigned" ? "账户没有可用的工作区" : "已登录"
            }</dd></div>
            <div><dt>可访问范围</dt><dd>仅当前工作区。其他工作区的背景、岗位与任务不可见。</dd></div>
          </dl>
        </section>
      </Surface>
      <div className="grid min-w-0 items-start gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,340px)]">
        <Surface>
          <SurfaceHead title="工作区里有什么" note="以下内容都属于当前工作区，随账户一起访问。" />
          <section className={SECTION}>
            <ul className="m-0 grid list-none gap-0 p-0">
              {[
                { label: "个人背景", detail: "经历、技能与求职方向", href: "/profile" },
                { label: "目标岗位", detail: "已保存的岗位与能力差距", href: "/roles" },
                { label: "准备任务与成果", detail: "方案、执行记录与报告", href: "/research/history" },
                { label: "学习资料与长期记忆", detail: "收藏、笔记与已确认事实", href: "/sources" },
              ].map((item) => (
                <li className={WORKSPACE_ROW} key={item.href}>
                  <span className="min-w-0">
                    <Link className="text-13 font-(--weight-control) text-ink underline-offset-3 hover:text-action hover:underline" href={item.href}>{item.label}</Link>
                    <span className="mt-0.5 block text-12 text-ink-muted">{item.detail}</span>
                  </span>
                  <Link className="flex-none text-12 text-ink-secondary underline-offset-3 hover:text-action hover:underline" href={item.href}>打开</Link>
                </li>
              ))}
            </ul>
          </section>
        </Surface>
        <Surface>
          <SurfaceHead title="数据与访问" note="查看资料的用途、授权记录和清理方式。" />
          <section className={SECTION}>
            <p className="m-0 text-13 leading-(--line-prose) text-ink-secondary">保存背景或偏好不代表同意把资料发送给模型；每次准备开始前都需要确认处理范围。</p>
            <div className="mt-3 flex flex-wrap items-center gap-x-5 gap-y-2">
              <Button variant="link" asChild><Link href="/settings/privacy">查看数据与隐私</Link></Button>
              <Button variant="link" asChild><Link href="/settings">使用偏好</Link></Button>
            </div>
          </section>
        </Surface>
      </div>
      {state !== "controlled_local" ? <Surface>
        <SurfaceHead title="结束会话" note="退出后需要重新登录才能访问工作区。" />
        <section className={SECTION}>
          <div className={ROW}>
            <span className="text-13 text-ink-secondary">退出当前工作区会话</span>
            <div className="min-w-0">
              <Button variant="secondary" type="button" disabled={loggingOut} onClick={() => void logout()}>
                {loggingOut ? "正在退出…" : "退出登录"}
              </Button>
              {logoutFailed ? <ErrorNotice>暂时无法确认已退出，请重试。</ErrorNotice> : null}
            </div>
          </div>
        </section>
      </Surface> : null}
    </> : null}
  </div>;
}
