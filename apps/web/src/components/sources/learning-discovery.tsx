"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import Markdown, { defaultUrlTransform } from "react-markdown";
import remarkGfm from "remark-gfm";
import rehypeRaw from "rehype-raw";
import rehypeSanitize from "rehype-sanitize";
import { fetchRoles, type RoleRecord } from "../../lib/roles-api";
import {
  discoverLearningResources, fetchAutomaticLearningResources, fetchLearningContext, fetchLearningPreview, learningErrorMessage,
  LearningApiError, learningResultsMatchContext, type AutomaticLearningResponse, type LearningContext, type LearningPreview, type LearningResource,
  type LearningResults, publishLearningResource, setLearningResourceDismissed,
} from "../../lib/learning-resources-api";
import { ResourceApiError, resourceErrorMessage, saveResource } from "../../lib/saved-resources-api";
import SideDrawer from "../ui/overlays";
import { SelectField } from "../ui/form";
import { EmptyState, ErrorNotice, LoadingRegion } from "../ui/states";
import { Button } from "../ui/shadcn";
import { cn } from "../ui/lib/utils";
import ReviewedSnapshot from "./reviewed-snapshot";

type PreviewState = { item: LearningResource } & (
  { status: "loading" } | { status: "ready"; value: LearningPreview } | { status: "error"; message: string }
);

const NOTE = "m-0 text-13 leading-[1.6] text-ink-secondary [overflow-wrap:anywhere]";
const LINK_ACTION = "inline-flex min-h-(--touch-min) items-center";
/* 结果是同一个列表里的行，不是八块各自独立的卡片：行与行之间只靠一条细线
   分隔，整组靠外层白底的色差与灰底画布区分。 */
const RESOURCE_ITEM = "grid grid-cols-[28px_minmax(0,1fr)_auto] items-start gap-x-4 gap-y-2 border-b border-line-quiet py-4 last:border-b-0 max-md:grid-cols-[28px_minmax(0,1fr)]";
const RESOURCE_INDEX = "pt-0.5 text-11 tabular-nums text-ink-muted";
const RESOURCE_BODY = "min-w-0 flex-1";
const RESOURCE_TITLE = "inline-flex min-h-6 items-center text-14 font-(--weight-control) text-ink [overflow-wrap:anywhere] hover:text-action-hover hover:underline";
/* 行内三个动作分成两组：决定这一行去留的「收藏」，和只是查看/排除的两个
   文字动作。三个同色裸文字排在一起时，用户分不出哪个才是这一行的主操作，
   也看不出「忽略」是把这行移走。 */
const RESOURCE_ACTIONS = "flex shrink-0 flex-wrap items-center justify-end gap-x-3 gap-y-2 max-md:justify-start";
/* 行内动作是列表里的次要操作，标题本身已是可点元素。
   用无底色文字动作承载，避免每行两个带底色的按钮把列表撑成按钮墙。 */
const RESOURCE_ROW_ACTION = "inline-flex min-h-8 items-center gap-1 border-0 bg-transparent px-0 text-12 font-(--weight-control) no-underline";
/* 「忽略」会把这一行从列表里移走，是一个有后果的操作：它和「预览」并排时
   不能只是一段灰字。给它和「收藏」一样的按钮外形与点击范围，悬停转成危险色，
   让用户点下去之前就知道这不是查看。 */
const RESOURCE_ROW_DISMISS = "inline-flex h-(--control-h-sm) w-12 shrink-0 items-center justify-center rounded-control border border-line-strong bg-paper px-0 text-12 font-(--weight-control) text-ink-secondary transition-colors hover:border-danger/50 hover:bg-danger-tint hover:text-danger disabled:pointer-events-none disabled:opacity-50";

const EMOJI = /[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}\u{FE0F}\u{200D}]/gu;
function cleanText(value: string): string {
  return value.replace(EMOJI, "").replace(/\s{2,}/g, " ").trim();
}

function readmeUrl(value: string, field: string, sourceUrl: string): string | undefined {
  if (!defaultUrlTransform(value)) return undefined;
  const source = new URL(sourceUrl);
  if (field === "src") {
    source.hostname = "raw.githubusercontent.com";
    source.pathname = source.pathname.replace(/^(\/[^/]+\/[^/]+)\/blob\//, "$1/");
  }
  if (value.startsWith("/") && !value.startsWith("//")) {
    const project = source.pathname.split("/").slice(0, field === "src" ? 4 : 5).join("/");
    value = project + value;
  }
  const resolved = URL.parse(value, source);
  return resolved?.protocol === "https:" && !resolved.username && !resolved.password
    ? resolved.href : undefined;
}

export default function LearningDiscovery({ requestedRole, requestedGap = "", onRoleChange }: {
  requestedRole: string; requestedGap?: string; onRoleChange: (roleId: string) => void;
}) {
  const [roles, setRoles] = useState<RoleRecord[] | null>(null);
  const [roleId, setRoleId] = useState("");
  const [context, setContext] = useState<LearningContext | null>(null);
  const [topic, setTopic] = useState("");
  const [results, setResults] = useState<LearningResults | null>(null);
  const [automatic, setAutomatic] = useState<AutomaticLearningResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [automaticLoading, setAutomaticLoading] = useState(true);
  const [error, setError] = useState("");
  const [automaticError, setAutomaticError] = useState("");
  const [notice, setNotice] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [automaticRefresh, setAutomaticRefresh] = useState(0);
  const [saving, setSaving] = useState<string | null>(null);
  const [dismissing, setDismissing] = useState<string | null>(null);
  const [hiddenUrls, setHiddenUrls] = useState<ReadonlySet<string>>(() => new Set());
  const [lastDismissed, setLastDismissed] = useState<{ url: string; title: string } | null>(null);
  const [preview, setPreview] = useState<PreviewState | null>(null);
  const controller = useRef<AbortController | null>(null);
  const automaticController = useRef<AbortController | null>(null);
  const dismissalController = useRef<AbortController | null>(null);
  const previewController = useRef<AbortController | null>(null);
  const busy = useRef(false);
  const autoDiscoveryStarted = useRef(false);
  const saveIds = useRef(new Map<string, string>());
  useEffect(() => () => {
    controller.current?.abort();
    automaticController.current?.abort();
    dismissalController.current?.abort();
    previewController.current?.abort();
  }, []);

  useEffect(() => {
    let active = true;
    setError("");
    void fetchRoles().then((items) => {
      if (!active) return;
      setRoles(items);
      const available = items.some((row) => row.id === requestedRole);
      setRoleId((current) => items.some((row) => row.id === current) ? current : available ? requestedRole : items[0]?.id ?? "");
      if (requestedRole && !available) onRoleChange("");
    }).catch(() => { if (active) setError("暂时无法读取目标岗位，请重试。"); });
    return () => { active = false; };
  }, [onRoleChange, refresh, requestedRole]);

  useEffect(() => {
    const request = new AbortController();
    controller.current = request;
    closePreview();
    setLastDismissed(null);
    setContext(null); setResults(null); setTopic(""); setError(""); setNotice("");
    setLoading(Boolean(roleId));
    if (roleId) void fetchLearningContext(roleId, request.signal).then((value) => {
      if (!request.signal.aborted) { setContext(value); setTopic(value.topics[0] ?? ""); }
    }).catch((cause) => { if (!request.signal.aborted) setError(learningErrorMessage(cause)); })
      .finally(() => { if (!request.signal.aborted) setLoading(false); });
    return () => { request.abort(); controller.current?.abort(); busy.current = false; };
  }, [roleId, refresh]);

  useEffect(() => {
    if (!requestedGap || !context?.topics.length) return;
    const hit = context.topics.find((value) => requestedGap.toLowerCase().includes(value.toLowerCase()));
    if (hit) setTopic(hit);
  }, [context, requestedGap]);

  useEffect(() => {
    const request = new AbortController();
    automaticController.current = request;
    setLastDismissed(null);
    setAutomaticLoading(true); setAutomaticError("");
    void fetchAutomaticLearningResources(request.signal).then((value) => {
      if (!request.signal.aborted) setAutomatic(value);
    }).catch(() => {
      if (!request.signal.aborted) setAutomaticError("自动检查结果暂时无法读取；手动查找仍可使用。");
    }).finally(() => {
      if (!request.signal.aborted) setAutomaticLoading(false);
    });
    return () => { request.abort(); automaticController.current?.abort(); };
  }, [automaticRefresh]);

  const currentContext = context?.role_id === roleId ? context : null;
  const automaticResult = automatic && learningResultsMatchContext(automatic.result, currentContext, topic)
    ? automatic.result
    : null;
  const matchingResults = learningResultsMatchContext(results, currentContext, topic) ? results : null;
  const recentResult = currentContext?.recent_results.find((result) =>
    learningResultsMatchContext(result, currentContext, topic)) ?? null;
  const searchedResult = matchingResults ?? recentResult;
  const shownAutomatically = Boolean(!matchingResults && automaticResult &&
    (!searchedResult || Date.parse(automaticResult.checked_at) > Date.parse(searchedResult.checked_at)));
  const displayedResults = shownAutomatically ? automaticResult : searchedResult;
  const visibleItems = displayedResults?.items.filter((item) => !hiddenUrls.has(item.url.toLowerCase())) ?? [];
  const displayedTopicReason = displayedResults && learningResultsMatchContext(displayedResults, currentContext, topic)
    ? context?.topic_reasons?.[displayedResults.topic]
    : undefined;

  useEffect(() => {
    if (autoDiscoveryStarted.current || roles === null || loading || automaticLoading || !currentContext || !topic ||
        !currentContext.topics.includes(topic)) return;
    autoDiscoveryStarted.current = true;
    if (matchingResults || recentResult ||
        learningResultsMatchContext(automatic?.result ?? null, currentContext, topic)) return;
    void search();
  }, [automatic, automaticLoading, currentContext, loading, matchingResults, recentResult, roles, topic]);

  async function search() {
    if (!currentContext || !topic || !currentContext.topics.includes(topic) || busy.current) return;
    busy.current = true; controller.current?.abort();
    setLastDismissed(null);
    const request = new AbortController(); controller.current = request;
    setLoading(true); setError(""); setNotice("");
    try {
      const value = await discoverLearningResources(currentContext.role_id, topic, request.signal);
      if (!request.signal.aborted && learningResultsMatchContext(value, currentContext, topic)) setResults(value);
    }
    catch (cause) { if (!request.signal.aborted) setError(learningErrorMessage(cause)); }
    finally { if (!request.signal.aborted) { busy.current = false; setLoading(false); } }
  }

  function closePreview() {
    previewController.current?.abort();
    previewController.current = null;
    setPreview(null);
  }

  async function showPreview(item: LearningResource) {
    if (!currentContext || !topic) return;
    previewController.current?.abort();
    const request = new AbortController();
    previewController.current = request;
    setPreview({ item, status: "loading" });
    try {
      const value = await fetchLearningPreview(currentContext.role_id, topic, item.title, request.signal);
      if (!request.signal.aborted) setPreview({ item, status: "ready", value });
    } catch (cause) {
      if (request.signal.aborted) return;
      const status = cause instanceof LearningApiError ? cause.status : 0;
      const code = cause instanceof LearningApiError ? cause.code : null;
      const message = status === 404 ? "这条资料暂时没有可用的预览，可打开原仓库查看。"
        : status === 429 ? "预览请求过于频繁，请稍后重试。"
        : code === "LEARNING_README_TOO_LARGE" ? "这份 README 超出预览大小上限，请打开原仓库查看全文。"
        : "暂时无法读取 README，请重试或打开原仓库。";
      setPreview({ item, status: "error", message });
    }
  }

  async function save(item: LearningResource) {
    if (saving || item.saved) return;
    setSaving(item.url); setNotice("");
    const id = saveIds.current.get(item.url) ?? crypto.randomUUID(); saveIds.current.set(item.url, id);
    function markSaved(message: string) {
      saveIds.current.delete(item.url);
      /* 预览抽屉里也能收藏：保存后抽屉里的那条不能还显示「收藏」。 */
      setPreview((current) => current && current.item.url === item.url
        ? { ...current, item: { ...current.item, saved: true } }
        : current);
      const saveIn = (result: LearningResults): LearningResults => ({ ...result, items: result.items.map((candidate) =>
        candidate.url === item.url ? { ...candidate, saved: true } : candidate) });
      setResults((current) => current && saveIn(current));
      setContext((current) => current && { ...current, recent_results: current.recent_results.map(saveIn) });
      setAutomatic((current) => {
        if (!current?.result) return current;
        return { ...current, result: saveIn(current.result) };
      });
      setNotice(message);
    }
    try {
      await saveResource(id, { expected_revision: 0, title: item.title.slice(0,160), url: item.url, category: "开源资料",
        note: item.description, tags: displayedResults ? [displayedResults.topic] : [], source_id: null, source_version_id: null });
      markSaved("已收藏，正在保存可用于报告引用的资料…");
      if (currentContext && topic) {
        await publishLearningResource(currentContext.role_id, topic, item.title);
        setNotice("已收藏，报告现在可以引用这份资料。");
      } else {
        setNotice("已加入我的收藏。");
      }
    } catch (cause) {
      if (cause instanceof ResourceApiError && cause.code === "SAVED_RESOURCE_DUPLICATE_URL") markSaved("已在我的收藏中。");
      else if (cause instanceof ResourceApiError) setNotice(resourceErrorMessage(cause));
      else setNotice("已收藏，但资料的固定版本暂时没有保存成功。可到“我的收藏”里对这条资料点“存为可引用资料”重试。");
    }
    finally { setSaving(null); }
  }
  async function setDismissed(url: string, title: string, dismissed: boolean) {
    if (dismissing || saving) return;
    const request = new AbortController();
    dismissalController.current = request;
    setDismissing(url); setNotice("");
    try {
      await setLearningResourceDismissed(url, dismissed, request.signal);
      if (request.signal.aborted) return;
      const key = url.toLowerCase();
      setHiddenUrls((current) => {
        const next = new Set(current);
        if (dismissed) next.add(key); else next.delete(key);
        return next;
      });
      setLastDismissed(dismissed ? { url, title } : null);
      setNotice(dismissed ? `已隐藏“${title}”。` : "已撤销隐藏，资料已回到原位置。");
    } catch {
      if (!request.signal.aborted) setNotice(dismissed ? "暂时无法标记为不感兴趣，资料仍保留在列表中。" : "暂时无法撤销隐藏，请重试。");
    } finally {
      if (dismissalController.current === request) {
        dismissalController.current = null;
        if (!request.signal.aborted) setDismissing(null);
      }
    }
  }

  return <section className="grid min-w-0 gap-4" aria-label="为目标岗位查找资料">
    <div className="grid min-w-0 content-start gap-3">
    {roles === null && !error ? <LoadingRegion label="正在读取目标岗位…" rows={2} /> : null}
    {roles?.length === 0 ? <div className="grid min-w-0 gap-3 py-1">
      <p className="m-0 max-w-[62ch] text-13 leading-[1.65] text-ink-secondary">
        按岗位要求找资料需要先有一个目标岗位：系统从岗位要求里提取准备方向，再按方向检索公开仓库。
      </p>
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
        <Button asChild><Link href="/roles">添加目标岗位</Link></Button>
        <Button variant="secondary" asChild><Link href="/sources/saved?add=1">先保存自己的资料</Link></Button>
      </div>
    </div> : null}
    {roles && roles.length > 0 ? <div className="grid items-end gap-3 [grid-template-columns:minmax(0,1.4fr)_minmax(0,1fr)_auto]">
      <SelectField label="目标岗位" value={roleId} onChange={(event) => { closePreview(); setRoleId(event.target.value); onRoleChange(event.target.value); }}>
        {roles.map((role) => <option key={role.id} value={role.id}>{role.title}{role.company ? ` · ${role.company}` : ""}</option>)}
      </SelectField>
      <SelectField label="准备方向" value={topic} disabled={!context?.topics.length || loading} onChange={(event) => {
        closePreview();
        controller.current?.abort(); busy.current = false;
        setLastDismissed(null);
        setLoading(false);
        setTopic(event.target.value); setResults(null); setError(""); setNotice("");
      }}>
        {!context?.topics.length ? <option value="">{loading ? "正在提取准备方向…" : "暂无可检索的技术方向"}</option> : context.topics.map((value) => <option key={value}>{value}</option>)}
      </SelectField>
      <Button type="button" onClick={() => void search()} disabled={!topic || loading || !context?.topics.length}>
        {loading && context ? "正在查找…" : "查找资料"}</Button>
    </div> : null}
    {error ? <ErrorNotice title="资料暂不可读" actions={<>
      <Button variant="secondary" type="button" className={LINK_ACTION}
        onClick={() => currentContext && topic ? void search() : setRefresh((value) => value + 1)}>
        {currentContext && topic ? "重新查找" : "重新读取"}
      </Button>
      {/* 读取失败不该把人困在这一页：自己保存的资料不依赖岗位，照常可用。 */}
      <Button variant="link" type="button" className={LINK_ACTION} asChild><Link href="/sources/saved?add=1">先保存自己的资料</Link></Button>
    </>}>{error}</ErrorNotice> : null}
    {(() => {
      const notes: string[] = [];
      if (automaticError) notes.push(`${automaticError}可点击「重试自动检查」。`);
      if (automaticLoading && context?.topics.length && !displayedResults) notes.push("正在读取最近的自动检查结果…");
      if (automatic?.status === "waiting" && !displayedResults) notes.push("自动检查尚未生成完整结果；你可以立即手动查找。");
      if (automatic?.status === "unavailable" && !automaticResult) notes.push("自动检查暂时不可用；本次旧结果已停用，仍可手动查找。");
      if (context && !context.topics.length && !loading) notes.push("当前岗位尚未识别到支持的技术方向。你仍可在我的收藏中保存链接和笔记。");
      if (context?.topics.length && !displayedResults && !loading && !automaticLoading && !error) notes.push("已按岗位要求生成准备方向，点击「查找资料」获取当前公开结果。");
      return notes.length ? <p className={NOTE} role="status">{notes.join(" ")}
        {automaticError ? <Button variant="link" type="button" className={LINK_ACTION} onClick={() => setAutomaticRefresh((value) => value + 1)}>重试自动检查</Button> : null}</p> : null;
    })()}
    {loading && context ? <LoadingRegion label="正在查找公开资料…" /> : null}
    {notice || lastDismissed ? <div className="m-0 flex flex-wrap items-center gap-2 text-13 text-ink-secondary [overflow-wrap:anywhere]">
      <span role="status" aria-live="polite">{notice}</span>
      {notice.includes("收藏") ? <Link className="text-13 font-(--weight-control) text-action-text no-underline hover:underline" href="/sources/saved">查看我的收藏</Link> : null}
      {lastDismissed ? <Button variant="link" type="button" className={LINK_ACTION} disabled={dismissing !== null || saving !== null}
        aria-label={`撤销隐藏 ${lastDismissed.title}`} aria-busy={dismissing === lastDismissed.url}
        onClick={() => void setDismissed(lastDismissed.url, lastDismissed.title, false)}>
        {dismissing === lastDismissed.url ? "正在撤销…" : "撤销"}
      </Button> : null}
    </div> : null}
    </div>
    {displayedResults ? <div className="min-w-0">
      <div className="flex items-baseline justify-between gap-4 pb-2.5 max-md:flex-col max-md:items-start max-md:gap-1"><h3 className="m-0 [overflow-wrap:anywhere] text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em]">{displayedResults.topic} 资料</h3><span className="text-12 tabular-nums text-ink-muted [overflow-wrap:anywhere]">{visibleItems.length} 项 · 更新于 {new Date(displayedResults.checked_at).toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false })}</span></div>
      {context?.role_id === roleId && topic ? <ReviewedSnapshot key={`${context.role_id}:${topic}`} roleId={context.role_id} topic={topic} /> : null}
      {displayedTopicReason?.background_status === "not_mentioned" || displayedResults.incomplete ? <p className={NOTE}>
        {displayedTopicReason?.background_status === "not_mentioned"
          ? `“${displayedResults.topic}”出现在目标岗位要求里，个人背景中还没有写到。`
          : ""}
        {displayedResults.incomplete ? " 来源仅返回了部分匹配结果，你可以稍后重新查找。" : ""}
      </p> : null}
      {shownAutomatically && automatic?.status === "unavailable" ? <p className={NOTE}>自动检查暂时不可用，以下保留上次完整结果。</p> : null}
      {!visibleItems.length ? <EmptyState title={displayedResults.items.length ? "候选资料已全部隐藏" : "暂无匹配资料"}>
        {displayedResults.items.length
          ? lastDismissed ? "你可以撤销最近一次隐藏，或重新查找其他资料。" : "可以更换准备方向或重新查找资料。"
          : "试试其他准备方向，或在我的收藏中添加你找到的链接。"}
      </EmptyState> : <ul className="m-0 grid list-none grid-cols-1 p-0">
        {visibleItems.map((item, index) => <li key={item.url} className={RESOURCE_ITEM}>
          <span className={RESOURCE_INDEX} aria-hidden="true">{String(index + 1).padStart(2, "0")}</span>
          <div className={RESOURCE_BODY}>
          <button type="button" className={RESOURCE_TITLE + " cursor-pointer border-0 bg-transparent p-0 text-left"} onClick={() => void showPreview(item)}>{cleanText(item.title)}</button>
          <p className="m-0 mt-1 line-clamp-2 max-w-[68ch] text-13 leading-[1.55] text-ink-secondary [overflow-wrap:anywhere]">{cleanText(item.description) || "该仓库暂无简介，可打开原站了解内容。"}</p>
          <span className="mt-1 block text-11 tabular-nums text-ink-muted [overflow-wrap:anywhere]">{item.language ?? "未标注语言"} · 更新 {item.updated_at.slice(0,10)}</span>
        </div><div className={RESOURCE_ACTIONS + " max-md:col-start-2"}>
          <Button variant="link" type="button" className={cn(RESOURCE_ROW_ACTION, "text-action-text hover:text-action-hover hover:underline")}
            onClick={() => void showPreview(item)}>预览</Button>
          {/* 这一行唯一的决定是「收藏」，给它一个带边框的次级按钮；
              已收藏后退化为灰字，行内不再有可点的按钮。
              两种状态占同一宽度：否则「已收藏」比「收藏」短 12px，
              整组靠右对齐会让左边的「预览」随每一行的收藏状态左右跳动。 */}
          {item.saved
            ? <span className={cn(RESOURCE_ROW_ACTION, "w-12 justify-center text-ink-muted")} aria-label="已收藏">已收藏</span>
            : <Button variant="secondary" size="sm" type="button" className="w-12 px-0 text-12"
                disabled={saving !== null || dismissing !== null} onClick={() => void save(item)}>
                {saving === item.url ? "正在收藏…" : "收藏"}
              </Button>}
          <button type="button" className={RESOURCE_ROW_DISMISS}
            aria-label={`将 ${item.title} 标记为不感兴趣`} aria-busy={dismissing === item.url}
            disabled={saving !== null || dismissing !== null}
            onClick={() => void setDismissed(item.url, item.title, true)}>
            {dismissing === item.url ? "隐藏中…" : "忽略"}</button>
        </div></li>)}
      </ul>}
    </div> : null}
    <SideDrawer open={preview !== null} title="README 预览" caption={preview?.item.title}
      labelledBy="learning-preview-title" onClose={closePreview} wide
      /* 读完 README 正是决定要不要收藏的时刻：原来必须关掉抽屉、回到那一行再点「收藏」。
         出口放在读完之后，用户的下一步就在手边。 */
      footer={preview ? <div className="flex w-full flex-wrap items-center justify-between gap-3">
        <Button variant="secondary" asChild><a href={preview.item.url} target="_blank" rel="noopener noreferrer">打开原仓库</a></Button>
        {preview.item.saved
          ? <span className="text-13 text-ink-muted">已收藏</span>
          : <Button type="button" disabled={saving !== null} onClick={() => void save(preview.item)}>
              {saving === preview.item.url ? "正在收藏…" : "收藏这份资料"}
            </Button>}
      </div> : null}>
      {/* 在抽屉里收藏时，页面上的保存提示被遮罩挡着，用户点了之后看不到结果。 */}
      {notice ? <p className="m-0 mb-4 text-13 text-ink-secondary [overflow-wrap:anywhere]" role="status">{notice}</p> : null}
      {preview?.status === "loading" ? <LoadingRegion label="正在读取 README…" /> : null}
      {preview?.status === "error" ? <ErrorNotice actions={<Button variant="secondary" type="button" onClick={() => void showPreview(preview.item)}>重试预览</Button>}>{preview.message}</ErrorNotice> : null}
      {preview?.status === "ready" ? <article className="text-14 leading-[1.65] text-ink [overflow-wrap:anywhere] [&_h1]:mt-[1.4em] [&_h1]:mb-[.6em] [&_h1]:text-20 [&_h2]:mt-[1.4em] [&_h2]:mb-[.6em] [&_h2]:text-18 [&_h3]:mt-[1.4em] [&_h3]:mb-[.6em] [&_h3]:text-16 [&_h4]:mt-[1.4em] [&_h4]:mb-[.6em] [&_h4]:text-15 [&_h5]:mt-[1.4em] [&_h5]:mb-[.6em] [&_h5]:text-14 [&_h6]:mt-[1.4em] [&_h6]:mb-[.6em] [&_h6]:text-13 [&_:is(h1,h2,h3,h4,h5,h6)]:leading-[1.25] [&>:first-child]:mt-0 [&_:is(p,ul,ol,blockquote,pre,table)]:my-0 [&_:is(p,ul,ol,blockquote,pre,table)]:mb-[1em] [&_:is(ul,ol)]:ps-[1.6em] [&_img]:max-w-full [&_img]:h-auto [&_pre]:bg-surface-row [&_pre]:overflow-x-auto [&_pre]:p-3 [&_code]:text-12 [&_blockquote]:border-l-3 [&_blockquote]:border-line [&_blockquote]:ps-[1em] [&_table]:border-collapse [&_:is(th,td)]:border [&_:is(th,td)]:border-line [&_:is(th,td)]:px-3 [&_:is(th,td)]:py-1" aria-label="README 正文">
        <Markdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeRaw, rehypeSanitize]}
          urlTransform={(value, field) => readmeUrl(value, field, preview.value.sourceUrl)}
          components={{
            a: ({ href, children }) => href ? <a href={href} target="_blank" rel="noopener noreferrer">{children}</a> : <span>{children}</span>,
            img: ({ src, alt }) => src ? <img src={src} alt={alt ?? ""} loading="lazy" referrerPolicy="no-referrer" /> : null,
          }}>
          {preview.value.markdown}
        </Markdown>
      </article> : null}
    </SideDrawer>
  </section>;
}
