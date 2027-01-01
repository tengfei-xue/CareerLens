"use client";

import { useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type RefObject } from "react";
import { Loader2 } from "lucide-react";
import { cn } from "../ui/lib/utils";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "../ui/shadcn/dialog";

export type UnsavedState = {
  dirty: boolean;
  saving: boolean;
  /* 返回 true 表示已落库、可以继续切换；false 表示保存失败，改动必须留在当前页。 */
  save: () => Promise<boolean>;
  revert: () => void;
};

type GuardApi = {
  bind: (owner: symbol, read: () => UnsavedState) => () => void;
  request: (proceed: () => void) => void;
};

const GuardContext = createContext<GuardApi | null>(null);

/* 面板把自己的未保存状态登记给外壳：只有一份草稿，所以后登记的覆盖先登记的，
   卸载时按 token 注销，避免旧面板的清理把新面板的登记一起带走。 */
export function useUnsavedGuard(state: UnsavedState) {
  const api = useContext(GuardContext);
  const latest = useRef(state);
  latest.current = state;
  const owner = useRef<symbol | null>(null);
  if (owner.current === null) owner.current = Symbol("unsaved-guard");
  useEffect(() => {
    if (!api) return;
    const token = owner.current as symbol;
    return api.bind(token, () => latest.current);
  }, [api]);
}

/* 面板内的切换（左侧服务商列表）也走同一套确认。 */
export function useGuardRequest(): (proceed: () => void) => void {
  const api = useContext(GuardContext);
  return useCallback((proceed: () => void) => {
    if (api) api.request(proceed);
    else proceed();
  }, [api]);
}

const BTN = "inline-flex h-9 shrink-0 items-center justify-center gap-1.5 rounded-lg px-4 text-[13px] font-medium transition-colors duration-[140ms] disabled:cursor-not-allowed";
const BTN_QUIET = "border border-slate-900/[0.13] bg-white text-slate-700 hover:bg-[#f8fafc]";
const BTN_DISCARD = "border border-slate-900/[0.13] bg-white text-rose-600 hover:bg-rose-50";
const BTN_PRIMARY = "border-0 bg-[#0066ff] text-white hover:bg-[#0058db]";

export function useUnsavedGuardHost(rootRef: RefObject<HTMLElement | null>) {
  const router = useRouter();
  const reads = useRef(new Map<symbol, () => UnsavedState>());
  const [pending, setPending] = useState<(() => void) | null>(null);
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);
  const busy = useRef(false);

  const read = useCallback((): UnsavedState | null => {
    for (const getter of reads.current.values()) return getter();
    return null;
  }, []);

  const bind = useCallback((owner: symbol, getter: () => UnsavedState) => {
    reads.current.set(owner, getter);
    return () => { reads.current.delete(owner); };
  }, []);

  const request = useCallback((proceed: () => void) => {
    const state = read();
    if (busy.current || state?.saving) return;
    if (!state?.dirty) { proceed(); return; }
    setSaving(false); setFailed(false);
    setPending(() => proceed);
  }, [read]);

  const close = useCallback(() => {
    if (busy.current) return;
    setPending(null); setFailed(false);
  }, []);

  const discard = useCallback(() => {
    if (busy.current) return;
    const proceed = pending;
    read()?.revert();
    setPending(null); setFailed(false);
    proceed?.();
  }, [pending, read]);

  const saveAndContinue = useCallback(async () => {
    if (busy.current) return;
    const proceed = pending;
    const state = read();
    if (!state) { setPending(null); proceed?.(); return; }
    busy.current = true; setSaving(true); setFailed(false);
    try {
      const saved = await state.save();
      if (!saved) { setFailed(true); return; }
      setPending(null);
      proceed?.();
    } finally {
      busy.current = false; setSaving(false);
    }
  }, [pending, read]);

  /* 刷新或关掉标签页：浏览器自己弹原生确认。 */
  useEffect(() => {
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      if (!read()?.dirty) return;
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [read]);

  /* 侧边栏等外壳链接：在捕获阶段拦下，阻止默认跳转后走同一套确认。 */
  useEffect(() => {
    const onClick = (event: MouseEvent) => {
      if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const target = event.target instanceof Element ? event.target.closest("a[href]") : null;
      if (!(target instanceof HTMLAnchorElement)) return;
      if (rootRef.current?.contains(target)) return;
      if (!read()?.dirty) return;
      event.preventDefault();
      const href = target.href;
      request(() => {
        try {
          const url = new URL(href, window.location.href);
          if (url.origin === window.location.origin) router.push(url.pathname + url.search + url.hash);
          else window.location.assign(href);
        } catch { window.location.assign(href); }
      });
    };
    document.addEventListener("click", onClick, true);
    return () => document.removeEventListener("click", onClick, true);
  }, [read, request, rootRef, router]);

  const api = useMemo(() => ({ bind, request }), [bind, request]);

  const dialog = (
    <Dialog open={pending !== null} onOpenChange={(open) => { if (!open) close(); }}>
      <DialogContent className="max-w-[460px] gap-4 rounded-2xl p-6" showCloseButton={false}>
        <div>
          <DialogTitle className="text-[16px] text-slate-900">有未保存的改动</DialogTitle>
          <DialogDescription className="mt-1 text-[12.5px] leading-[1.6] text-slate-500">
            当前页有还没保存的改动，直接切换会丢失。可以先保存再继续。
          </DialogDescription>
        </div>
        {failed ? (
          <p className="m-0 text-[12.5px] leading-[1.6] text-rose-600" role="alert">
            保存未完成，改动仍保留在当前页。
          </p>
        ) : null}
        <div className="flex flex-wrap items-center justify-end gap-2.5">
          <button type="button" onClick={close} disabled={saving} className={cn(BTN, BTN_QUIET)}>留在此页</button>
          <button type="button" onClick={discard} disabled={saving} className={cn(BTN, BTN_DISCARD)}>放弃改动并切换</button>
          <button type="button" onClick={() => void saveAndContinue()} disabled={saving} className={cn(BTN, BTN_PRIMARY)}>
            {saving ? <><Loader2 className="size-3.5 animate-spin" aria-hidden="true" />正在保存…</> : "保存并继续"}
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );

  return { api, request, dialog };
}

export const UnsavedGuardProvider = GuardContext.Provider;
