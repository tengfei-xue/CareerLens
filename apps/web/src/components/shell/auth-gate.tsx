"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { API_CREDENTIALS } from "../../lib/api-credentials";
import { redirectToLogin } from "../../lib/login-redirect";
import { OperationsApiError } from "../../lib/operations-api";
import { subscribeSessionExpired } from "../../lib/session-fetch";
import { confirmWorkspaceAccess, readWorkspaceAccess, resetWorkspaceAccess } from "../../lib/workspace-access";
import { Button } from "../ui/shadcn";

const sessionAuth = API_CREDENTIALS === "include";
export type GateState = "checking" | "signed_in" | "signed_out" | "error";

/* 登录状态确认期间页面不能是空白的：用户至少要能看到自己在哪个产品里、
   导航里有哪些入口。闸门只在内容区生效，外壳照常渲染。 */
export function useWorkspaceGate(): [GateState, () => void] {
  const [state, setState] = useState<GateState>(sessionAuth ? "checking" : "signed_in");
  const generation = useRef(0);
  const check = useCallback(() => {
    if (!sessionAuth) return;
    const request = ++generation.current;
    // 上次确认过登录状态就直接把页面画出来，同时在后台重新确认；
    // 从没确认过才让内容区等一下。
    const known = readWorkspaceAccess() !== null;
    setState(known ? "signed_in" : "checking");
    void confirmWorkspaceAccess()
      .then(() => { if (generation.current === request) setState("signed_in"); })
      .catch((error: unknown) => {
        if (generation.current !== request) return;
        if (error instanceof OperationsApiError && error.status === 401) { setState("signed_out"); redirectToLogin(); }
        else if (error instanceof OperationsApiError && error.status === 403) setState("signed_in");
        // 已经画出来的页面不因为一次网络抖动被整片换成报错；只有后端明确说未登录才切回去。
        else setState(known ? "signed_in" : "error");
      });
  }, []);
  useEffect(() => {
    check();
    return () => { generation.current += 1; };
  }, [check]);
  useEffect(() => subscribeSessionExpired(() => {
    resetWorkspaceAccess();
    check();
  }), [check]);
  return [state, check];
}

export function SignedOutPanel() {
  return (
    <div className="max-w-[520px] py-10">
      <h1 className="m-0 text-balance text-30 font-(--weight-title) leading-[1.18] tracking-[-0.03em] text-ink">把岗位要求变成可练习的面试准备</h1>
      <p className="m-0 mt-3 max-w-[46ch] text-14 leading-[1.7] text-ink-secondary">导入简历、选择目标岗位，系统会对照岗位要求整理重点，并为每条结论保留资料出处。</p>
      <Button size="lg" className="mt-7" asChild>
        <a href="/auth">登录或创建账户</a>
      </Button>
      <p className="m-0 mt-4 text-12 leading-[1.6] text-ink-muted">首次使用新用户名会自动创建独立工作区。</p>
    </div>
  );
}

export function GateErrorPanel({ onRetry }: { onRetry: () => void }) {
  return (
    <div className="max-w-[520px] py-10">
      <h1 className="m-0 text-26 font-(--weight-title) leading-[1.2] tracking-[-0.02em] text-ink">暂时无法确认登录状态</h1>
      <p className="m-0 mt-3 text-14 leading-[1.7] text-ink-secondary">请检查网络后重试。</p>
      <Button className="mt-6" type="button" onClick={() => { resetWorkspaceAccess(); onRetry(); }}>重新确认</Button>
    </div>
  );
}

export default function AuthGate({ children }: { children: ReactNode }) {
  const [state, check] = useWorkspaceGate();
  if (!sessionAuth || state === "signed_in") return <>{children}</>;

  return <main className="grid min-h-screen place-items-center bg-canvas px-6 py-16">
    <div className="w-full max-w-[520px]">
      <div className="flex items-center gap-2.5">
        <span className="grid size-8 place-items-center rounded-[9px] bg-action text-12 font-semibold tracking-tight text-white" aria-hidden="true">CL</span>
        <span className="text-14 font-(--weight-section) text-ink">个人工作区</span>
      </div>
      {state === "checking" ? <p className="mt-8 text-14 text-ink-secondary" role="status">正在确认登录状态…</p> : null}
      {state === "error" ? <div className="mt-8"><GateErrorPanel onRetry={check} /></div> : null}
      {state === "signed_out" ? <div className="mt-8"><SignedOutPanel /></div> : null}
    </div>
  </main>;
}
