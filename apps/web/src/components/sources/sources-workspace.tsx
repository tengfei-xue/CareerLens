"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { Plus } from "lucide-react";
import { fetchSavedResources } from "../../lib/saved-resources-api";
import { learningResourcesHref } from "../../lib/learning-resources-path";
import AddResourceDrawer from "./add-resource-drawer";
import SourcesTabs from "./sources-tabs";
import SourcesToast, { type SourcesToastState } from "./sources-toast";
import { BTN_PRIMARY_SM, BTN_SECONDARY_SM } from "./sources-surface";
import { SourcesWorkspaceContext, type SourcesWorkspaceValue } from "./sources-context";

export default function SourcesWorkspace({ active, roleId: initialRoleId, draftId, addRequested = false, children }: {
  active: "discover" | "saved";
  roleId: string;
  draftId: string;
  addRequested?: boolean;
  children: ReactNode;
}) {
  const router = useRouter();
  const [roleId, setRoleId] = useState(initialRoleId);
  const [addOpen, setAddOpen] = useState(false);
  const [savedRefresh, setSavedRefresh] = useState(0);
  const [discoverCount, setDiscoverCount] = useState<number | null>(null);
  const [savedCount, setSavedCount] = useState<number | null>(null);
  const [toast, setToast] = useState<SourcesToastState | null>(null);
  const savedHref = learningResourcesHref("/sources/saved", roleId, draftId);
  const refreshSaved = useCallback(() => setSavedRefresh((value) => value + 1), []);
  const dismissToast = useCallback(() => setToast(null), []);
  const showToast = useCallback((message: string, undo: (() => void) | null = null) => {
    setToast({ key: Date.now(), message, undo });
  }, []);

  /* 「我的收藏」页签上的数字来自后端返回的 total；读不到就不显示数字，不写死。 */
  useEffect(() => {
    let active = true;
    void fetchSavedResources().then((page) => { if (active) setSavedCount(page.total); })
      .catch(() => { if (active) setSavedCount(null); });
    return () => { active = false; };
  }, [savedRefresh]);

  const value = useMemo<SourcesWorkspaceValue>(
    () => ({ roleId, setRoleId, savedRefresh, refreshSaved, setDiscoverCount, setSavedCount, showToast }),
    [roleId, savedRefresh, refreshSaved, showToast],
  );

  /* 旧的「?add=1」入口仍然有效：打开统一添加抽屉后把参数从地址栏去掉。 */
  useEffect(() => {
    if (!addRequested) return;
    setAddOpen(true);
    const url = new URL(window.location.href);
    url.searchParams.delete("add");
    window.history.replaceState(null, "", url.pathname + url.search);
  }, [addRequested]);

  return (
    <SourcesWorkspaceContext.Provider value={value}>
      <div className="flex w-full min-w-0 flex-1 flex-col">
        <header className="mb-[18px] flex flex-wrap items-start justify-between gap-5">
          <div className="min-w-0">
            <h1 className="m-0 text-[22px] leading-[1.3] font-semibold tracking-[-0.02em] text-[#0f172a]">我的资料</h1>
            <p className="m-0 mt-1 text-[13.5px] leading-[1.55] text-[#64748b]">
              寻找适合目标岗位的公开学习资料，或管理自己保存的链接、笔记与文件。
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {draftId ? <Link href={`/research/new?draftId=${encodeURIComponent(draftId)}`} className={BTN_SECONDARY_SM}>返回准备草案</Link> : null}
            <button type="button" className={BTN_PRIMARY_SM} onClick={() => setAddOpen(true)}>
              <Plus className="size-3.5" aria-hidden="true" />
              添加资料
            </button>
          </div>
        </header>
        <SourcesTabs
          active={active}
          draftId={draftId}
          discoverCount={discoverCount}
          savedCount={savedCount}
        />
        {children}
        <AddResourceDrawer
          open={addOpen}
          onClose={() => setAddOpen(false)}
          onAdded={(message) => {
            setAddOpen(false);
            showToast(message);
            if (active === "discover") router.push(savedHref);
            else refreshSaved();
          }}
        />
        <SourcesToast toast={toast} onDismiss={dismissToast} />
      </div>
    </SourcesWorkspaceContext.Provider>
  );
}
