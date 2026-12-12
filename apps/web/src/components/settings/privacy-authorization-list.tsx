"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "../ui/shadcn/button";
import {
  fetchModelAuthorizations,
  findModelAuthorization,
  modelAuthorizationWithdrawalErrorMessage,
  modelAuthorizationsErrorMessage,
  withdrawModelAuthorization,
  type ModelAuthorization,
  type ModelAuthorizationStatus,
} from "../../lib/model-authorizations-api";
import { ConfirmDialog } from "../ui/overlays";
import { EmptyState, ErrorNotice, LoadingRegion } from "../ui/states";
import StatusLabel, { type StatusTone } from "../ui/status";

const STATUS_VIEW: Record<ModelAuthorizationStatus, { label: string; tone: StatusTone; note: string }> = {
  active: { label: "有效", tone: "green", note: "服务端记录显示授权仍在有效期内。" },
  expired: { label: "已过期", tone: "gray", note: "授权已超过有效期。" },
  closed: { label: "已关闭", tone: "gray", note: "服务端已关闭这项授权记录。" },
  processed: { label: "已处理", tone: "blue", note: "服务端记录显示相关模型处理已完成。" },
  possibly_sent: { label: "可能已发送", tone: "amber", note: "请求可能已发送，服务端结果尚未确认。" },
  withdrawn: { label: "已撤回", tone: "gray", note: "授权已撤回，尚未开始的待处理模型请求已停止。" },
};

const PROVIDER_LABELS: Record<string, string> = {
  deepseek: "DeepSeek",
  siliconflow: "硅基流动",
};

const PURPOSE_LABELS: Record<string, string> = {
  bounded_job_report: "求职准备分析",
  interview_preparation: "面试准备",
  profile_report: "简历分析报告",
};

const CATEGORY_LABELS: Record<string, string> = {
  profile_facts: "个人经历与资料",
  job_description: "岗位原文",
  research_questions: "研究问题",
  sealed_source_evidence: "封存来源证据",
};

const CLEAN_RESULT = "text-13 leading-(--line-prose) text-success [overflow-wrap:anywhere] [&_strong]:mb-1 [&_strong]:block [&_strong]:font-(--weight-section) [&_code]:text-12 [&_code]:[overflow-wrap:anywhere] [&_p]:mt-1 [&_p:first-child]:mt-0";
const FACTS = "m-3 mx-0 grid gap-3 [&>div]:grid [&>div]:grid-cols-[minmax(0,220px)_minmax(0,1fr)] [&>div]:gap-x-4 [&>div]:gap-y-2 max-[720px]:[&_>div]:grid-cols-[minmax(0,1fr)] max-[720px]:[&_>div]:gap-y-1 [&_dt]:text-12 [&_dt]:font-(--weight-control) [&_dt]:text-ink-secondary [&_dd]:m-0 [&_dd]:min-w-0 [&_dd]:text-13 [&_dd]:leading-(--line-prose) [&_dd]:text-ink-secondary [&_dd]:[overflow-wrap:anywhere] [&_code]:text-12 [&_code]:[overflow-wrap:anywhere]";
const DETAILS = "mt-3 [&>summary]:flex [&>summary]:min-h-(--control-h-sm) [&>summary]:w-fit [&>summary]:cursor-pointer [&>summary]:items-center [&>summary]:text-13 [&>summary]:font-(--weight-control) [&>summary]:text-action [&>a]:inline-block [&>a]:text-13 max-[720px]:[&>summary]:min-h-(--touch-min) max-[720px]:[&>a]:min-h-(--touch-min)";

function mergeItems(previous: ModelAuthorization[], incoming: ModelAuthorization[]) {
  const items = new Map(previous.map((item) => [item.run_id, item]));
  for (const item of incoming) items.set(item.run_id, item);
  return [...items.values()];
}

function formatTime(value: string) {
  return new Date(value).toLocaleString("zh-CN", { hour12: false });
}

function AuthorizationStatus({ value }: { value: ModelAuthorizationStatus }) {
  const view = STATUS_VIEW[value];
  return <span title={view.note}><StatusLabel label={view.label} tone={view.tone} /></span>;
}

type AuthorizationGroup = {
  key: string;
  provider: string;
  model: string;
  purpose: string;
  records: ModelAuthorization[];
  activeCount: number;
  latest: ModelAuthorization;
};

// 同一次准备会反复确认同一模型与用途，逐条平铺会把记录读成重复数据。
function groupAuthorizations(items: ModelAuthorization[]): AuthorizationGroup[] {
  const groups = new Map<string, AuthorizationGroup>();
  for (const item of items) {
    const key = `${item.provider}|${item.model}|${item.purpose}`;
    const group = groups.get(key);
    if (group) {
      group.records.push(item);
      if (item.status === "active") group.activeCount += 1;
      if (Date.parse(item.confirmed_at) > Date.parse(group.latest.confirmed_at)) group.latest = item;
      continue;
    }
    groups.set(key, {
      key,
      provider: item.provider,
      model: item.model,
      purpose: item.purpose,
      records: [item],
      activeCount: item.status === "active" ? 1 : 0,
      latest: item,
    });
  }
  return [...groups.values()]
    .map((group) => ({
      ...group,
      records: [...group.records].sort((a, b) => Date.parse(b.confirmed_at) - Date.parse(a.confirmed_at)),
    }))
    .sort((a, b) => Date.parse(b.latest.confirmed_at) - Date.parse(a.latest.confirmed_at));
}

export default function PrivacyAuthorizationList() {
  const [items, setItems] = useState<ModelAuthorization[]>([]);
  const [nextOffset, setNextOffset] = useState<number | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<ModelAuthorization | null>(null);
  const [withdrawing, setWithdrawing] = useState(false);
  const [feedback, setFeedback] = useState<{ tone: "success" | "error"; message: string } | null>(null);
  const requestRef = useRef<AbortController | null>(null);
  const withdrawalRef = useRef<AbortController | null>(null);
  const generationRef = useRef(0);

  const load = useCallback(async (offset: number, append: boolean) => {
    requestRef.current?.abort();
    const controller = new AbortController();
    const generation = ++generationRef.current;
    requestRef.current = controller;
    setLoading(true);
    setError(null);
    try {
      const page = await fetchModelAuthorizations({ offset, signal: controller.signal });
      if (generation !== generationRef.current || controller.signal.aborted) return;
      setItems((previous) => append ? mergeItems(previous, page.items) : page.items);
      setNextOffset(page.next_offset);
      setLoaded(true);
    } catch (cause) {
      if (generation === generationRef.current && !controller.signal.aborted) {
        setError(modelAuthorizationsErrorMessage(cause));
      }
    } finally {
      if (generation === generationRef.current) {
        setLoading(false);
        requestRef.current = null;
      }
    }
  }, []);

  useEffect(() => {
    void load(0, false);
    return () => {
      generationRef.current++;
      requestRef.current?.abort();
      withdrawalRef.current?.abort();
    };
  }, [load]);

  function retry() {
    const append = items.length > 0 && nextOffset !== null;
    void load(append ? nextOffset : 0, append);
  }

  function markWithdrawn(runId: string, withdrawnAt: string) {
    setItems((previous) => previous.map((item) => item.run_id === runId
      ? { ...item, status: "withdrawn", withdrawn_at: withdrawnAt }
      : item));
    setFeedback({
      tone: "success",
      message: "授权已撤回，待处理的模型请求已停止。这不表示模型提供商已删除已发送的数据或既有结果。",
    });
  }

  async function withdraw() {
    if (!selected || selected.status !== "active" || withdrawalRef.current) return;
    const target = selected;
    const controller = new AbortController();
    withdrawalRef.current = controller;
    setWithdrawing(true);
    setFeedback(null);
    try {
      const result = await withdrawModelAuthorization(target.run_id, controller.signal);
      if (controller.signal.aborted) return;
      markWithdrawn(result.run_id, result.withdrawn_at);
      setSelected(null);
    } catch (cause) {
      if (controller.signal.aborted) return;
      try {
        const latest = await findModelAuthorization(target.run_id, controller.signal);
        if (controller.signal.aborted) return;
        setSelected(null);
        if (latest?.status === "withdrawn" && latest.withdrawn_at) {
          setItems((previous) => previous.map((item) => item.run_id === latest.run_id ? latest : item));
          markWithdrawn(latest.run_id, latest.withdrawn_at);
        } else if (latest?.status === "active") {
          setItems((previous) => previous.map((item) => item.run_id === latest.run_id ? latest : item));
          setFeedback({
            tone: "error",
            message: "服务端仍显示这项授权有效，本次撤回尚未确认。请重新读取授权记录后再试。",
          });
        } else if (latest) {
          setItems((previous) => previous.map((item) => item.run_id === latest.run_id ? latest : item));
          setFeedback({
            tone: "error",
            message: `授权状态已变为“${STATUS_VIEW[latest.status].label}”，当前不能再撤回。`,
          });
        } else {
          setFeedback({
            tone: "error",
            message: "服务端没有找到这项授权，撤回未完成。请重新读取授权记录核对当前状态。",
          });
        }
      } catch {
        if (controller.signal.aborted) return;
        setSelected(null);
        setFeedback({
          tone: "error",
          message: `撤回结果无法确认。${modelAuthorizationWithdrawalErrorMessage(cause)} 请重新读取授权记录。`,
        });
      }
    } finally {
      if (!controller.signal.aborted) setWithdrawing(false);
      if (withdrawalRef.current === controller) withdrawalRef.current = null;
    }
  }

  function refreshAfterWithdrawal() {
    setFeedback(null);
    void load(0, false);
  }

  const groups = groupAuthorizations(items);
  return <div className="mt-4" aria-busy={loading}>
    {error ? <ErrorNotice title="授权记录暂未更新" actions={
      <Button variant="secondary" size="sm" disabled={loading} onClick={retry}>重新读取</Button>
    }>{error}</ErrorNotice> : null}
    {feedback?.tone === "success" ? <p className={CLEAN_RESULT} role="status" aria-live="polite">{feedback.message}</p> : null}
    {feedback?.tone === "error" ? <ErrorNotice title="撤回未完成" actions={
      <Button variant="secondary" size="sm" disabled={loading} onClick={refreshAfterWithdrawal}>重新读取授权记录</Button>
    }>{feedback.message}</ErrorNotice> : null}
    {loading && !items.length ? <LoadingRegion label="正在读取模型授权记录…" /> : null}
    {loaded && !loading && !error && !items.length ? <EmptyState title="暂无可用授权记录">
      每次任务确认的授权范围将在这里显示。
    </EmptyState> : null}
    {groups.length ? <ol className="m-0 list-none p-0" aria-label="模型授权记录">
      {groups.map((group) => <li className="border-t border-line-quiet py-5 first:border-t-0 first:pt-1" key={group.key}>
        <div className="flex items-start justify-between gap-4 max-[720px]:flex-col max-[720px]:items-stretch">
          <div className="min-w-0">
            <h3 className="m-0 [overflow-wrap:anywhere] text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em]">{PROVIDER_LABELS[group.provider] ?? group.provider} · {group.model}</h3>
            <p className="mt-1 mb-0 text-13 leading-(--line-prose) text-ink-secondary">{PURPOSE_LABELS[group.purpose] ?? group.purpose}</p>
          </div>
          <div className="flex flex-none items-center gap-3">
            <span className="text-12 tabular-nums text-ink-muted">共 {group.records.length} 次</span>
            {group.activeCount ? <StatusLabel label={`${group.activeCount} 项有效`} tone="green" /> : <AuthorizationStatus value={group.latest.status} />}
          </div>
        </div>
        <p className="m-0 mt-2 text-12 leading-(--line-prose) text-ink-secondary">
          最近确认于 <time dateTime={group.latest.confirmed_at}>{formatTime(group.latest.confirmed_at)}</time>
        </p>
        <details className={DETAILS}>
          <summary>查看 {group.records.length} 次记录与授权范围</summary>
          <ul className="m-0 mt-2 list-none p-0">
            {group.records.map((item) => <li className="border-t border-line-quiet py-3 first:border-t-0" key={item.run_id}>
              <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
                <p className="m-0 flex flex-wrap items-center gap-x-2 text-12 leading-(--line-prose) text-ink-secondary">
                  <AuthorizationStatus value={item.status} />
                  <span>确认于 <time dateTime={item.confirmed_at}>{formatTime(item.confirmed_at)}</time></span>
                  <span aria-hidden="true"> · </span>
                  <span>有效期至 <time dateTime={item.expires_at}>{formatTime(item.expires_at)}</time></span>
                  {item.withdrawn_at ? <>
                    <span aria-hidden="true"> · </span>
                    <span>撤回于 <time dateTime={item.withdrawn_at}>{formatTime(item.withdrawn_at)}</time></span>
                  </> : null}
                </p>
                {item.status === "active" ? <button type="button" className="border-0 bg-none px-0 py-1 min-h-0 text-danger text-12 font-semibold cursor-pointer hover:text-danger hover:underline hover:underline-offset-3 max-md:min-h-(--touch-min) max-md:inline-flex max-md:items-center"
                  onClick={() => { setSelected(item); setFeedback(null); }}>撤回授权</button> : null}
              </div>
              <dl className={FACTS}>
                <div><dt>数据类别</dt><dd>{item.data_categories.length
                  ? item.data_categories.map((category) => CATEGORY_LABELS[category] ?? category).join("、")
                  : "服务端未提供数据类别"}</dd></div>
                <div><dt>任务编号</dt><dd><Link href={`/research/${encodeURIComponent(item.task_id)}`}><code>{item.task_id}</code></Link></dd></div>
                <div><dt>执行编号</dt><dd><code>{item.run_id}</code></dd></div>
              </dl>
            </li>)}
          </ul>
        </details>
      </li>)}
    </ol> : null}
    {items.length && nextOffset !== null ? <div className="flex items-center justify-between gap-4 border-t border-line-quiet pt-4 max-[720px]:flex-col max-[720px]:items-stretch">
      <span className="text-12 text-ink-muted">已显示 {items.length} 条，还有更早的记录</span>
      {nextOffset !== null ? <Button variant="secondary" disabled={loading}
        onClick={() => void load(nextOffset, true)}>{loading ? "正在加载…" : "加载更多"}</Button> : null}
    </div> : null}
    <ConfirmDialog open={selected !== null} title="撤回这次模型授权？" confirmLabel="撤回授权" danger
      busy={withdrawing || Boolean(selected && selected.status !== "active")}
      confirmDisabled={!selected || selected.status !== "active"} onClose={() => { if (!withdrawing) setSelected(null); }}
      onConfirm={() => void withdraw()}>
      <p>撤回后，待处理的模型请求会停止；只有尚未使用的授权可以撤回。</p>
      <p>此操作不会删除已经发送给模型提供商的数据、已生成结果或既有记录，也不表示提供商已擦除相关数据。</p>
    </ConfirmDialog>
  </div>;
}
