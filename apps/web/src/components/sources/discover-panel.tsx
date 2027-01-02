"use client";

import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ExternalLink, RefreshCw, Search } from "lucide-react";
import { fetchRoles, type RoleRecord } from "../../lib/roles-api";
import {
  discoverLearningResources, fetchAutomaticLearningResources, fetchLearningContext, fetchLearningPreview,
  learningErrorMessage, learningResultsMatchContext, latestLearningResults, LearningApiError, refreshLearningResources, setLearningResourceDismissed,
  type AutomaticLearningResponse, type LearningContext, type LearningPagination, type LearningPreview, type LearningResults,
} from "../../lib/learning-resources-api";
import { ResourceApiError, resourceErrorMessage, saveResource, type SavedResource } from "../../lib/saved-resources-api";
import { cn } from "../ui/lib/utils";
import { usePublication } from "./use-publication";
import ReviewedSnapshot from "./reviewed-snapshot";
import SourcesDrawer from "./sources-dialog";
import SourcesMarkdown from "./sources-markdown";
import SourcesPager from "./sources-pager";
import { useSourcesWorkspace } from "./sources-context";
import {
  BTN_PRIMARY_SM, BTN_SAVED, BTN_SECONDARY_SM, BTN_TEXT, EMPTY, ROW, ROW_ACTIONS,
  ROW_DESC, ROW_META, ROW_TITLE, SEARCH_INPUT, SELECT, SELECT_ARROW, TAG_AMBER,
} from "./sources-surface";

type Row = {
  url: string; title: string; description: string; language: string | null; updatedAt: string; saved: boolean;
  bookmark?: Pick<SavedResource, "id" | "url" | "source_version_id">;
  roleId: string; roleLabel: string; topic: string; checkedAt: string;
};
type ResultSet = { role: RoleRecord; result: LearningResults };
type PreviewState = { row: Row; status: "loading" } | { row: Row; status: "ready"; value: LearningPreview } | { row: Row; status: "error"; message: string };

const EMOJI = /[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}\u{FE0F}\u{200D}]/gu;
function cleanText(value: string): string {
  return value.replace(EMOJI, "").replace(/\s{2,}/g, " ").trim();
}
function roleLabelOf(role: RoleRecord): string {
  return role.company ? `${role.title} · ${role.company}` : role.title;
}
/* 同一行里重复的标签只保留第一次：准备方向与仓库语言常常是同一个词（两次 Java）。 */
function metaSegments(row: Row): string[] {
  const parts = [
    "GitHub",
    row.topic,
    row.roleLabel,
    row.language ?? "未标注语言",
    `更新 ${row.updatedAt.slice(0, 10)}`,
  ];
  const seen = new Set<string>();
  return parts.filter((part) => {
    const key = part.trim().toLowerCase();
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}
function RowMeta({ row }: { row: Row }) {
  const segments = metaSegments(row);
  return (
    <div className={ROW_META}>
      {segments.map((segment, index) => (
        <Fragment key={segment}>
          {index > 0 ? <span aria-hidden="true">·</span> : null}
          <span className={cn(index === segments.length - 1 && "tabular-nums")}>{segment}</span>
        </Fragment>
      ))}
    </div>
  );
}

export default function DiscoverPanel({ requestedGap = "" }: { requestedGap?: string }) {
  const { roleId, setRoleId, setDiscoverCount, refreshSaved, showToast } = useSourcesWorkspace();
  const [roles, setRoles] = useState<RoleRecord[] | null>(null);
  const [rolesError, setRolesError] = useState("");
  const [contexts, setContexts] = useState<Record<string, LearningContext>>({});
  const [automatic, setAutomatic] = useState<AutomaticLearningResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [contextNote, setContextNote] = useState("");
  const [topic, setTopic] = useState("");
  const [query, setQuery] = useState("");
  const [searching, setSearching] = useState(false);
  const [saving, setSaving] = useState<string | null>(null);
  const [dismissing, setDismissing] = useState<string | null>(null);
  const [hidden, setHidden] = useState<ReadonlySet<string>>(() => new Set());
  const [bookmarks, setBookmarks] = useState<ReadonlyMap<string, SavedResource | null>>(() => new Map());
  const { publicationAction } = usePublication((saved) => {
    if (saved.url) markSaved(saved.url, saved);
  });
  const [unreadable, setUnreadable] = useState<ReadonlySet<string>>(() => new Set());
  const [preview, setPreview] = useState<PreviewState | null>(null);
  const [reload, setReload] = useState(0);
  const searchController = useRef<AbortController | null>(null);
  const appliedGap = useRef("");
  const previewController = useRef<AbortController | null>(null);

  useEffect(() => () => {
    searchController.current?.abort();
    previewController.current?.abort();
  }, []);

  useEffect(() => {
    let active = true;
    setRolesError("");
    void fetchRoles().then((items) => {
      if (!active) return;
      setRoles(items);
      if (roleId && !items.some((item) => item.id === roleId)) setRoleId("");
    }).catch(() => { if (active) { setRoles(null); setLoading(false); setRolesError("暂时无法读取目标岗位，请重试。"); } });
    return () => { active = false; };
    // 岗位列表只在重新读取时刷新；roleId 只用于校验，不作为依赖避免循环。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reload]);

  const scopedRoles = useMemo(
    () => (roles ?? []).filter((role) => !roleId || role.id === roleId),
    [roles, roleId],
  );

  useEffect(() => {
    if (roles === null) return;
    if (!scopedRoles.length) { setContexts({}); setContextNote(""); setLoading(false); return; }
    const controller = new AbortController();
    setLoading(true); setContextNote("");
    async function loadContexts() {
      const next: Record<string, LearningContext> = {};
      let failed = 0;
      // Limit parallel requests when a workspace has many active roles.
      for (let start = 0; start < scopedRoles.length; start += 4) {
        const batch = scopedRoles.slice(start, start + 4);
        const results = await Promise.allSettled(batch.map((role) => fetchLearningContext(role.id, controller.signal)));
        if (controller.signal.aborted) return;
        for (const entry of results) {
          if (entry.status === "fulfilled") next[entry.value.role_id] = entry.value;
          else if (entry.reason instanceof LearningApiError && entry.reason.code === "PROFILE_NOT_FOUND") {
            setContexts({});
            setContextNote(learningErrorMessage(entry.reason));
            return;
          } else failed += 1;
        }
      }
      setContexts(next);
      if (failed === scopedRoles.length) setContextNote("暂时无法读取这些岗位的准备方向，请重试。");
      else if (failed > 0) setContextNote(`有 ${failed} 个岗位的准备方向暂时无法读取，已显示其余岗位的资料。`);
    }
    void loadContexts().finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [roles, scopedRoles, reload]);

  useEffect(() => {
    const controller = new AbortController();
    void fetchAutomaticLearningResources(controller.signal)
      .then((value) => { if (!controller.signal.aborted) setAutomatic(value); })
      .catch(() => { if (!controller.signal.aborted) setAutomatic(null); });
    return () => controller.abort();
  }, [reload]);

  const topics = useMemo(() => {
    const seen = new Set<string>();
    for (const role of scopedRoles) for (const value of contexts[role.id]?.topics ?? []) seen.add(value);
    return [...seen];
  }, [scopedRoles, contexts]);

  useEffect(() => {
    if (topic && !topics.includes(topic)) setTopic("");
  }, [topics, topic]);

  /* 从报告页带过来的 gap：命中某个准备方向时预选它，命中不了就保持「全部方向」。 */
  useEffect(() => {
    if (!requestedGap || !topics.length || appliedGap.current === requestedGap) return;
    appliedGap.current = requestedGap;
    const hit = topics.find((value) => requestedGap.toLowerCase().includes(value.toLowerCase()));
    if (hit) setTopic(hit);
  }, [topics, requestedGap]);

  const scopedSets = useMemo<ResultSet[]>(() => scopedRoles.flatMap((role) => {
    const context = contexts[role.id];
    if (!context) return [];
    return latestLearningResults(context, automatic?.result)
      .filter((result) => !topic || result.topic === topic)
      .map((result) => ({ role, result }));
  }), [scopedRoles, contexts, automatic, topic]);

  const rows = useMemo(() => {
    const seen = new Set<string>();
    const list: Row[] = [];
    const keyword = query.trim().toLowerCase();
    for (const { role, result } of scopedSets) {
      for (const item of result.items) {
        const key = item.url.toLowerCase();
        if (hidden.has(key) || seen.has(key)) continue;
        if (keyword && !`${item.title} ${item.description}`.toLowerCase().includes(keyword)) continue;
        seen.add(key);
        const bookmark = bookmarks.get(item.url) ?? (item.saved_resource_id ? {
          id: item.saved_resource_id, url: item.url, source_version_id: item.source_version_id ?? null,
        } : undefined);
        list.push({
          bookmark, url: item.url, title: item.title, description: item.description, language: item.language,
          updatedAt: item.updated_at, saved: item.saved || bookmarks.has(item.url), roleId: role.id, roleLabel: roleLabelOf(role),
          topic: result.topic, checkedAt: result.checked_at,
        });
      }
    }
    return list;
  }, [scopedSets, hidden, query, bookmarks]);

  useEffect(() => { setDiscoverCount(rows.length); }, [rows.length, setDiscoverCount]);

  const pagination: LearningPagination | undefined = scopedSets.length === 1 ? scopedSets[0]!.result.pagination : undefined;
  const singleSelection = Boolean(roleId && topic && contexts[roleId]);

  async function refresh(page?: number) {
    if (searchController.current) return;
    const controller = new AbortController();
    searchController.current = controller;
    setSearching(true);
    try {
      let result: LearningResults;
      if (page !== undefined) {
        const current = scopedSets[0];
        if (!current || scopedSets.length !== 1) return;
        result = await discoverLearningResources(current.role.id, current.result.topic, controller.signal, page);
      } else {
        const response = await refreshLearningResources(controller.signal, 1, roleId || undefined, topic || undefined);
        if (controller.signal.aborted) return;
        if (!response.result) {
          showToast(response.status === "waiting" ? "岗位或背景已更新，请重新读取。" : "暂时没有查找到新资料，请稍后重试。");
          if (response.status === "waiting") setReload((value) => value + 1);
          return;
        }
        result = response.result;
      }
      if (controller.signal.aborted) return;
      let context = contexts[result.role_id];
      if (!learningResultsMatchContext(result, context ?? null, result.topic)) {
        context = await fetchLearningContext(result.role_id, controller.signal);
        if (controller.signal.aborted) return;
      }
      if (!context || !learningResultsMatchContext(result, context, result.topic)) {
        setReload((value) => value + 1);
        showToast("岗位或背景已更新，请重新查找。");
        return;
      }
      const otherTopics = context.recent_results.filter((item) => item.topic !== result.topic);
      const updated = { ...context, recent_results: [result, ...otherTopics] };
      setContexts((current) => ({ ...current, [result.role_id]: updated }));
      if (page === undefined) showToast(`已更新 ${result.topic} 资料，共 ${result.items.length} 条`);
    } catch (cause) {
      if (!controller.signal.aborted) showToast(learningErrorMessage(cause));
    } finally {
      searchController.current = null;
      if (!controller.signal.aborted) setSearching(false);
    }
  }

  function markSaved(url: string, bookmark: SavedResource | null) {
    setBookmarks((current) => new Map(current).set(url, bookmark));
  }

  function bookmarkAction(row: Row) {
    const bookmark = bookmarks.get(row.url) ?? row.bookmark;
    const disabled = saving !== null || dismissing !== null;
    if (bookmark) return publicationAction(bookmark, disabled) ?? <span className={BTN_SAVED}>已收藏</span>;
    if (row.saved || bookmarks.has(row.url)) return <span className={BTN_SAVED}>已收藏</span>;
    return <button type="button" className={BTN_SECONDARY_SM} disabled={disabled} onClick={() => void save(row)}>
      {saving === row.url ? "正在收藏…" : "收藏"}
    </button>;
  }

  async function save(row: Row) {
    if (saving || row.saved) return;
    setSaving(row.url);
    const id = crypto.randomUUID();
    try {
      const saved = await saveResource(id, {
        expected_revision: 0, title: row.title.slice(0, 160), url: row.url, category: "开源资料",
        note: row.description, tags: [row.topic], source_id: null, source_version_id: null,
        origin: "discover",
      });
      markSaved(row.url, saved);
      refreshSaved();
      showToast("已加入我的收藏");
    } catch (cause) {
      if (cause instanceof ResourceApiError && cause.code === "SAVED_RESOURCE_DUPLICATE_URL") {
        markSaved(row.url, null);
        setReload((value) => value + 1);
        showToast("已在我的收藏中");
      } else {
        showToast(resourceErrorMessage(cause));
      }
    } finally { setSaving(null); }
  }

  async function dismiss(row: Row) {
    if (dismissing || saving) return;
    const key = row.url.toLowerCase();
    setDismissing(row.url);
    setHidden((current) => new Set(current).add(key));
    try {
      await setLearningResourceDismissed(row.url, true);
      showToast("已标记不感兴趣，不再推荐", () => {
        void (async () => {
          try {
            await setLearningResourceDismissed(row.url, false);
            setHidden((current) => { const next = new Set(current); next.delete(key); return next; });
          } catch { showToast("撤销没有成功，请稍后重试。"); }
        })();
      });
    } catch {
      setHidden((current) => { const next = new Set(current); next.delete(key); return next; });
      showToast("暂时无法标记为不感兴趣，资料仍保留在列表中。");
    } finally { setDismissing(null); }
  }

  const closePreview = useCallback(() => {
    previewController.current?.abort();
    previewController.current = null;
    setPreview(null);
  }, []);

  async function openPreview(row: Row) {
    previewController.current?.abort();
    const controller = new AbortController();
    previewController.current = controller;
    setPreview({ row, status: "loading" });
    try {
      const value = await fetchLearningPreview(row.roleId, row.topic, row.title, controller.signal);
      if (controller.signal.aborted) return;
      setUnreadable((current) => { const next = new Set(current); next.delete(row.url); return next; });
      setPreview({ row, status: "ready", value });
    } catch (cause) {
      if (controller.signal.aborted) return;
      const status = cause instanceof LearningApiError ? cause.status : 0;
      const code = cause instanceof LearningApiError ? cause.code : null;
      const message = status === 404 ? "这条资料暂时没有可用的正文预览。"
        : status === 429 ? "预览请求过于频繁，请稍后重试。"
        : code === "LEARNING_README_TOO_LARGE" ? "这份 README 超出预览大小上限。"
        : "暂时无法读取这份资料的正文。";
      setUnreadable((current) => new Set(current).add(row.url));
      setPreview({ row, status: "error", message });
    }
  }

  return (
    <section aria-label="发现资料">
      <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-slate-900/[0.08] py-3.5">
        <div className="flex flex-wrap items-center gap-2.5">
          <span className="relative inline-flex items-center">
            <select
              className={SELECT}
              value={roleId}
              disabled={searching}
              aria-label="目标岗位"
              onChange={(event) => { setRoleId(event.target.value); setTopic(""); closePreview(); }}
            >
              <option value="">全部岗位</option>
              {(roles ?? []).map((role) => <option key={role.id} value={role.id}>{roleLabelOf(role)}</option>)}
            </select>
            <Chevron />
          </span>
          <span className="relative inline-flex items-center">
            <select
              className={SELECT}
              value={topic}
              disabled={searching}
              aria-label="准备方向"
              onChange={(event) => { setTopic(event.target.value); closePreview(); }}
            >
              <option value="">全部方向</option>
              {topics.map((value) => <option key={value} value={value}>{value}</option>)}
            </select>
            <Chevron />
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-[#64748b]" aria-hidden="true" />
            <input
              type="search"
              className={cn(SEARCH_INPUT, "w-[220px]")}
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="搜索资料名称"
              aria-label="搜索资料名称"
            />
          </div>
          <button
            type="button"
            className={cn(BTN_SECONDARY_SM, "h-8")}
            disabled={searching || loading || !roles || topics.length === 0}
            onClick={() => void refresh()}
            title={roles !== null && topics.length === 0
              ? roles.length === 0
                ? "先添加目标岗位，再查找资料"
                : "当前岗位要求里还没有识别到可检索的技术方向"
              : "按当前目标岗位重新查找最新公开资料"}
          >
            <RefreshCw className={cn("size-3.5", searching && "animate-spin")} aria-hidden="true" />
            {searching ? "正在查找…" : "刷新"}
          </button>
        </div>
      </div>

      {rolesError ? (
        <p className="m-0 py-6 text-[13px] text-[#dc2626]" role="alert">
          {rolesError}
          <button type="button" className={cn(BTN_TEXT, "ml-2 text-[#0066ff]")} onClick={() => setReload((value) => value + 1)}>重新读取</button>
        </p>
      ) : null}
      {contextNote ? (
        <p className="m-0 py-3 text-[12.5px] text-[#64748b]" role="status">
          {contextNote}
          <button type="button" className={cn(BTN_TEXT, "ml-2 text-[#0066ff]")} onClick={() => setReload((value) => value + 1)}>重新读取</button>
        </p>
      ) : null}
      {loading ? <LoadingRows /> : null}

      {!loading && roles?.length === 0 ? (
        <div className={EMPTY}>
          <p className="m-0">还没有目标岗位，先添加一个岗位后才能按要求查找公开资料。</p>
        </div>
      ) : null}

      {!loading && roles?.length && (!contextNote || topics.length > 0) ? (
        rows.length ? (
          <ul className="m-0 list-none p-0">
            {rows.map((row) => (
              <li key={row.url} className={ROW}>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className={ROW_TITLE}>{cleanText(row.title)}</span>
                    {unreadable.has(row.url) ? <span className={TAG_AMBER}>暂不可读</span> : null}
                  </div>
                  <p className={cn(ROW_DESC, "line-clamp-2")}>{cleanText(row.description) || "该仓库暂无简介，可打开原网页了解内容。"}</p>
                  <RowMeta row={row} />
                </div>
                <div className={ROW_ACTIONS}>
                  <button type="button" className={BTN_TEXT} onClick={() => void openPreview(row)}>预览</button>
                  {bookmarkAction(row)}
                  <button
                    type="button"
                    className={BTN_TEXT}
                    disabled={saving !== null || dismissing !== null}
                    onClick={() => void dismiss(row)}
                    aria-label={`将 ${row.title} 标记为不感兴趣`}
                  >
                    {dismissing === row.url ? "正在处理…" : "不感兴趣"}
                  </button>
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <div className={EMPTY}>
            <p className="m-0">
              {query.trim() || roleId || topic
                ? "没有匹配的资料"
                : !loading && roles !== null && topics.length === 0
                  ? roles.length === 0
                    ? "还没有目标岗位，先在「目标岗位」添加一个岗位，再回来查找资料。"
                    : "当前目标岗位的要求里还没有识别到可检索的技术方向，请补充 JD 里的技术栈后再回来查找。"
                  : "还没有查找过公开资料。点「刷新」按你的目标岗位与准备方向开始查找。"}
            </p>
          </div>
        )
      ) : null}

      {singleSelection ? <ReviewedSnapshot key={`${roleId}:${topic}`} roleId={roleId} topic={topic} /> : null}

      <SourcesPager
        pagination={pagination && pagination.total_pages > 1 ? pagination : undefined}
        busy={searching}
        onPage={(page) => void refresh(page)}
      />

      <SourcesDrawer
        open={preview !== null}
        title={preview ? cleanText(preview.row.title) : ""}
        sub={preview ? `${preview.row.roleLabel} · ${preview.row.topic}` : undefined}
        onClose={closePreview}
        footer={preview ? (
          <>
            <a
              className={cn(BTN_SECONDARY_SM, "no-underline")}
              href={preview.row.url}
              target="_blank"
              rel="noopener noreferrer"
            >
              打开原网页
              <ExternalLink className="size-3" aria-hidden="true" />
            </a>
            {bookmarkAction(preview.row)}
          </>
        ) : null}
      >
        {preview?.status === "loading" ? <LoadingRows label="正在读取正文…" /> : null}
        {preview?.status === "error" ? (
          <div className="grid gap-2">
            <p className="m-0 text-[13.5px] leading-[1.6] text-[#475569]">该资料暂时无法加载正文，请点击左下角打开原网页。</p>
            <p className="m-0 text-[12.5px] text-[#64748b]">{preview.message}</p>
          </div>
        ) : null}
        {preview?.status === "ready" ? <SourcesMarkdown markdown={preview.value.markdown} sourceUrl={preview.value.sourceUrl} /> : null}
      </SourcesDrawer>
    </section>
  );
}

function Chevron() {
  return (
    <svg className={SELECT_ARROW} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="m6 9 6 6 6-6" />
    </svg>
  );
}

function LoadingRows({ label = "正在读取资料…" }: { label?: string }) {
  return (
    <div role="status" aria-live="polite" aria-label={label}>
      <p className="m-0 flex items-center gap-2 py-3 text-[12px] text-[#64748b]">
        <span className="size-1.5 animate-pulse rounded-full bg-[#0066ff]" aria-hidden="true" />
        {label}
      </p>
      {[0, 1, 2].map((index) => (
        <div key={index} className="flex items-center gap-4 border-b border-slate-900/[0.08] py-4">
          <div className="grid min-w-0 flex-1 gap-2">
            <span className="h-3.5 w-[46%] animate-pulse rounded-[3px] bg-[#f1f5f9]" />
            <span className="h-2.5 w-[72%] animate-pulse rounded-[3px] bg-[#f1f5f9]" />
          </div>
          <span className="h-5 w-16 flex-none animate-pulse rounded-[3px] bg-[#f1f5f9]" />
        </div>
      ))}
    </div>
  );
}
