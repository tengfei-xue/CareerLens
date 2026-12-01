"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "../../../components/ui/shadcn/button";
import PageHeader from "../../../components/ui/page-header";
import { ErrorNotice, LoadingRegion } from "../../../components/ui/states";
import { API_CREDENTIALS, API_ORIGIN } from "../../../lib/api-credentials";
import { endAccountSession } from "../../../lib/account-session";
import { fetchOperationsAccess, OperationsApiError } from "../../../lib/operations-api";

const SECTION = "py-6 border-t border-line-quiet first:border-t-0 [&>h2]:text-16 [&>h2]:font-(--weight-section)";
const ROW = "grid grid-cols-[minmax(0,220px)_minmax(0,1fr)] items-start gap-x-6 gap-y-2 max-[720px]:grid-cols-[minmax(0,1fr)] max-[720px]:gap-y-1";
const DATA_USE = "m-0 grid gap-4 [&>div]:grid [&>div]:grid-cols-[minmax(0,220px)_minmax(0,1fr)] [&>div]:gap-x-6 [&>div]:gap-y-2 max-[720px]:[&_>div]:grid-cols-[minmax(0,1fr)] max-[720px]:[&_>div]:gap-y-1 [&_dt]:text-14 [&_dt]:font-(--weight-control) [&_dd]:m-0 [&_dd]:min-w-0 [&_dd]:text-13 [&_dd]:leading-(--line-prose) [&_dd]:text-ink-secondary [&_dd]:[overflow-wrap:anywhere]";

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

  return <>
    <PageHeader title="账户与安全" />
    {state === "loading" ? <LoadingRegion label="正在读取账户状态…" /> : null}
    {state === "unavailable" ? <ErrorNotice title="账户状态暂不可用" actions={
      <Button variant="secondary" onClick={() => setAttempt(value => value + 1)}>重新读取</Button>
    }>请检查服务连接后重试。</ErrorNotice> : null}
    {state === "signed_out" ? <section className={SECTION} aria-labelledby="session-heading">
      <h2 id="session-heading">尚未登录</h2>
      <Button asChild><a href={API_ORIGIN + "/auth/login"}>登录</a></Button>
    </section> : null}
    {state === "oidc" || state === "controlled_local" || state === "unassigned" ? <>
      <section className={SECTION} aria-labelledby="session-heading">
        <div className={ROW}>
          <h2 id="session-heading">当前会话</h2>
          <dl className={DATA_USE}>
            <div><dt>登录方式</dt><dd>{state === "controlled_local" ? "本地工作区" : "组织账号登录"}</dd></div>
            <div><dt>状态</dt><dd>{
              state === "controlled_local" ? "本地访问已启用" : state === "unassigned" ? "账户没有可用的工作区" : "已登录"
            }</dd></div>
          </dl>
          {state === "oidc" ? <p className="m-0 mt-2 max-w-[62ch] text-13 leading-(--line-prose) text-ink-secondary">密码和登录凭据由你的组织管理。</p> : null}
        </div>
      </section>
      {state !== "controlled_local" ? <section className={SECTION} aria-labelledby="logout-heading">
        <div className={ROW}>
          <h2 id="logout-heading">结束会话</h2>
          <div className="min-w-0">
            <Button variant="secondary" type="button" disabled={loggingOut} onClick={() => void logout()}>
              {loggingOut ? "正在退出…" : "退出登录"}
            </Button>
            {logoutFailed ? <ErrorNotice>暂时无法确认已退出，请重试。</ErrorNotice> : null}
          </div>
        </div>
      </section> : null}
    </> : null}
  </>;
}
