"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "../../../components/ui/shadcn/button";
import { Surface, SurfaceHead } from "../../../components/ui/page-header";
import SettingsSection from "../../../components/settings/settings-section";
import { ErrorNotice, LoadingRegion } from "../../../components/ui/states";
import { API_CREDENTIALS, API_ORIGIN } from "../../../lib/api-credentials";
import { endAccountSession } from "../../../lib/account-session";
import { OperationsApiError } from "../../../lib/operations-api";
import { confirmWorkspaceAccess, resetWorkspaceAccess } from "../../../lib/workspace-access";

const SECTION = "py-0";
const DATA_USE = "m-0 grid [&>div]:grid [&>div]:grid-cols-[minmax(0,160px)_minmax(0,1fr)] [&>div]:items-baseline [&>div]:gap-x-8 [&>div]:gap-y-1 [&>div]:border-b [&>div]:border-line-quiet [&>div]:py-3.5 [&>div]:last:border-b-0 max-[720px]:[&_>div]:grid-cols-[minmax(0,1fr)] [&_dt]:text-15 [&_dt]:text-ink [&_dd]:m-0 [&_dd]:min-w-0 [&_dd]:text-14 [&_dd]:leading-[1.6] [&_dd]:text-ink-secondary [&_dd]:[overflow-wrap:anywhere]";

type AccountState = "loading" | "oidc" | "controlled_local" | "signed_out" | "unassigned" | "unavailable";

export default function AccountSecurityPage() {
  const [state, setState] = useState<AccountState>("loading");
  const [attempt, setAttempt] = useState(0);
  const [loggingOut, setLoggingOut] = useState(false);
  const [logoutFailed, setLogoutFailed] = useState(false);
  const logoutActive = useRef(false);

  useEffect(() => {
    let active = true;
    setState("loading");
    void confirmWorkspaceAccess().then(({ identity_mode: mode }) => {
      if (active) setState(mode);
    }).catch((error: unknown) => {
      if (!active) return;
      if (API_CREDENTIALS === "include" && error instanceof OperationsApiError && error.status === 401) {
        setState("signed_out");
      } else if (API_CREDENTIALS === "include" && error instanceof OperationsApiError && error.status === 403) {
        setState("unassigned");
      } else {
        setState("unavailable");
      }
    });
    return () => { active = false; };
  }, [attempt]);

  async function logout() {
    if (logoutActive.current) return;
    logoutActive.current = true;
    setLoggingOut(true);
    setLogoutFailed(false);
    try {
      await endAccountSession();
      resetWorkspaceAccess();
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
        description="查看当前登录方式、会话可访问的范围，以及如何退出登录。"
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
      <SurfaceHead title="尚未登录" />
      <section className={SECTION}>
        <Button asChild><a href={API_ORIGIN + "/auth/login"}>登录</a></Button>
      </section>
    </Surface> : null}
    {state === "oidc" || state === "controlled_local" || state === "unassigned" ? (
      <>
        <Surface labelledBy="session-heading">
          <SurfaceHead id="session-heading" title="当前会话" />
          <section className={SECTION}>
            <dl className={DATA_USE}>
              <div><dt>登录方式</dt><dd>{state === "controlled_local" ? "本地工作区" : "组织账号登录"}</dd></div>
              <div><dt>状态</dt><dd>{
                state === "controlled_local" ? "本地访问已启用" : state === "unassigned" ? "账户没有可用的工作区" : "已登录"
              }</dd></div>
              <div><dt>可访问范围</dt><dd>仅当前工作区。其他工作区的背景、岗位与任务不可见。</dd></div>
              {state === "controlled_local" ? <div><dt>换个账号环境</dt><dd>本部署只启用一个本机身份，没有注册或切换账号的入口。想用全新账号环境测试，需要由部署者调整本机身份配置并重启服务，原有账号数据会保留。</dd></div> : null}
            </dl>
          </section>
        </Surface>
      </>
    ) : null}
  </div>
  );
}
