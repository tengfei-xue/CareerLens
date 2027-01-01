"use client";

import dynamic from "next/dynamic";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useRef, useState } from "react";
import { cn } from "../ui/lib/utils";
import { UnsavedGuardProvider, useUnsavedGuardHost } from "./unsaved-guard";
import SettingsToast, { SettingsToastContext, type SettingsToastState } from "./settings-toast";

const TABS = [
  { id: "model", label: "模型配置", Panel: dynamic(() => import("./model-settings")) },
  { id: "prefs", label: "偏好设置", Panel: dynamic(() => import("./preference-settings")) },
  { id: "account", label: "账户与隐私", Panel: dynamic(() => import("./account-settings-panel")) },
] as const;

export default function SettingsWorkspace() {
  const requested = useSearchParams().get("tab");
  const { id: tab, Panel } = TABS.find((item) => item.id === requested) ?? TABS[0];
  const rootRef = useRef<HTMLDivElement | null>(null);
  const guard = useUnsavedGuardHost(rootRef);
  const router = useRouter();
  const [toast, setToast] = useState<SettingsToastState | null>(null);
  const toastKey = useRef(0);
  /* 新提示顶掉旧提示：换 key 让同一个文案也能重新计时。 */
  const showToast = useCallback((message: string) => {
    toastKey.current += 1;
    setToast({ key: toastKey.current, message });
  }, []);
  const dismissToast = useCallback(() => setToast(null), []);

  return (
    <div ref={rootRef} className="mx-auto w-full max-w-[1040px] px-6 pb-16 pt-9 sm:px-8">
      <header className="space-y-1">
        <h1 className="m-0 text-[24px] font-semibold leading-tight tracking-[-0.025em] text-slate-900">设置</h1>
        <p className="m-0 text-[14px] text-slate-500">管理你的模型服务、准备偏好与账户。</p>
      </header>

      <nav className="mt-6 flex flex-wrap items-center gap-7 border-b border-slate-900/[0.08]" aria-label="设置分类">
        {TABS.map((item) => (
          <a
            key={item.id}
            href={`/settings?tab=${item.id}`}
            aria-current={item.id === tab ? "page" : undefined}
            onClick={(event) => {
              if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return;
              event.preventDefault();
              if (item.id === tab) return;
              guard.request(() => router.push(`/settings?tab=${item.id}`));
            }}
            className={cn(
              "-mb-px cursor-pointer border-0 border-b-2 bg-transparent pb-3 pt-2.5 text-[13.5px] font-medium whitespace-nowrap no-underline transition-colors duration-[130ms]",
              item.id === tab
                ? "border-[#0066ff] font-semibold text-slate-900"
                : "border-transparent text-slate-500 hover:text-slate-900",
            )}
          >
            {item.label}
          </a>
        ))}
      </nav>

      <div className="mt-5">
        <SettingsToastContext.Provider value={showToast}>
          <UnsavedGuardProvider value={guard.api}>
            <Panel />
          </UnsavedGuardProvider>
        </SettingsToastContext.Provider>
      </div>
      {guard.dialog}
      <SettingsToast toast={toast} onDismiss={dismissToast} />
    </div>
  );
}

