"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { API_CREDENTIALS, API_ORIGIN } from "../../lib/api-credentials";
import { fetchOperationsAccess, OperationsApiError } from "../../lib/operations-api";
import { Button } from "../ui/shadcn";

const oidc = API_CREDENTIALS === "include";
type GateState = "checking" | "signed_in" | "signed_out" | "error";

export default function AuthGate({ children }: { children: ReactNode }) {
  const [state, setState] = useState<GateState>(oidc ? "checking" : "signed_in");
  const active = useRef<AbortController | null>(null);

  const check = useCallback(() => {
    active.current?.abort();
    const controller = new AbortController();
    active.current = controller;
    setState("checking");
    void fetchOperationsAccess(controller.signal)
      .then(() => { if (!controller.signal.aborted) setState("signed_in"); })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        if (error instanceof OperationsApiError && error.status === 401) setState("signed_out");
        else if (error instanceof OperationsApiError && error.status === 403) setState("signed_in");
        else setState("error");
      });
  }, []);

  useEffect(() => {
    if (oidc) check();
    return () => active.current?.abort();
  }, [check]);

  if (!oidc || state === "signed_in") return <>{children}</>;

  return <main className="grid min-h-screen place-items-center bg-canvas px-6 py-16">
    <div className="w-full max-w-[520px]">
      <div className="flex items-center gap-2.5">
        <span className="grid size-8 place-items-center rounded-[9px] bg-action text-12 font-semibold tracking-tight text-white" aria-hidden="true">CL</span>
        <span className="text-14 font-(--weight-section) text-ink">个人工作区</span>
      </div>
      {state === "checking" ? <p className="mt-8 text-14 text-ink-secondary" role="status">正在确认登录状态…</p> : null}
      {state === "error" ? <div className="mt-8">
        <h1 className="m-0 text-26 font-(--weight-title) leading-[1.2] tracking-[-0.02em] text-ink">暂时无法确认登录状态</h1>
        <p className="m-0 mt-3 text-14 leading-[1.7] text-ink-secondary">请检查网络后重试。</p>
        <Button className="mt-6" type="button" onClick={check}>重新确认</Button>
      </div> : null}
      {state === "signed_out" ? <div className="mt-8">
        <h1 className="m-0 text-balance text-30 font-(--weight-title) leading-[1.18] tracking-[-0.03em] text-ink">把岗位要求变成可练习的面试准备</h1>
        <p className="m-0 mt-3 max-w-[46ch] text-14 leading-[1.7] text-ink-secondary">导入简历、选择目标岗位，系统会对照岗位要求整理重点，并为每条结论保留资料出处。</p>
        <Button size="lg" className="mt-7" asChild>
          <a href={API_ORIGIN + "/auth/login"}>登录或创建账户</a>
        </Button>
        <p className="m-0 mt-4 text-12 leading-[1.6] text-ink-muted">首次使用新用户名会自动创建独立工作区。</p>
      </div> : null}
    </div>
  </main>;
}
