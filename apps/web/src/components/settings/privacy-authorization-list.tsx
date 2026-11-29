"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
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
  profile_report: "个人背景报告",
};

const CATEGORY_LABELS: Record<string, string> = {
  profile_facts: "个人经历与资料",
  job_description: "岗位原文",
  research_questions: "研究问题",
  sealed_source_evidence: "封存来源证据",
};

const PREVIEW_COUNT = 4;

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

export default function PrivacyAuthorizationList() {
  const [items, setItems] = useState<ModelAuthorization[]>([]);
  const [nextOffset, setNextOffset] = useState<number | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<ModelAuthorization | null>(null);
  const [withdrawing, setWithdrawing] = useState(false);
  const [feedback, setFeedback] = useState<{ tone: "success" | "error"; message: string } | null>(null);
  const [expanded, setExpanded] = useState(false);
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

  return <div className="settings-authorization" aria-busy={loading}>
    {error ? <ErrorNotice title="授权记录暂未更新" actions={
      <button type="button" className="btn btn-secondary btn-sm" disabled={loading} onClick={retry}>重新读取</button>
    }>{error}</ErrorNotice> : null}
    {feedback?.tone === "success" ? <p className="settings-clean-result" role="status" aria-live="polite">{feedback.message}</p> : null}
    {feedback?.tone === "error" ? <ErrorNotice title="撤回未完成" actions={
      <button type="button" className="btn btn-secondary btn-sm" disabled={loading} onClick={refreshAfterWithdrawal}>重新读取授权记录</button>
    }>{feedback.message}</ErrorNotice> : null}
    {loading && !items.length ? <LoadingRegion label="正在读取模型授权记录…" /> : null}
    {loaded && !loading && !error && !items.length ? <EmptyState title="暂无可用授权记录">
      每次任务确认的授权范围将在这里显示。
    </EmptyState> : null}
    {items.length ? <ol className="settings-authorization-list" aria-label="模型授权记录">
      {(expanded ? items : items.slice(0, PREVIEW_COUNT)).map((item) => <li className="settings-authorization-item" key={item.run_id}>
        <div className="settings-authorization-head">
          <div>
            <h3>{PROVIDER_LABELS[item.provider] ?? item.provider} · {item.model}</h3>
            <p>{PURPOSE_LABELS[item.purpose] ?? item.purpose}</p>
          </div>
          <div className="row">
            <AuthorizationStatus value={item.status} />
            {item.status === "active" ? <button type="button" className="link-action is-danger"
              onClick={() => { setSelected(item); setFeedback(null); }}>撤回授权</button> : null}
          </div>
        </div>
        <p className="settings-authorization-summary">
          确认于 <time dateTime={item.confirmed_at}>{formatTime(item.confirmed_at)}</time>
          <span aria-hidden="true"> · </span>
          有效期至 <time dateTime={item.expires_at}>{formatTime(item.expires_at)}</time>
          {item.withdrawn_at ? <>
            <span aria-hidden="true"> · </span>
            撤回于 <time dateTime={item.withdrawn_at}>{formatTime(item.withdrawn_at)}</time>
          </> : null}
        </p>
        <details className="settings-authorization-details">
          <summary>查看授权范围</summary>
          <dl className="settings-authorization-facts">
            <div><dt>数据类别</dt><dd>{item.data_categories.length
              ? item.data_categories.map((category) => CATEGORY_LABELS[category] ?? category).join("、")
              : "服务端未提供数据类别"}</dd></div>
            <div><dt>任务编号</dt><dd><code>{item.task_id}</code></dd></div>
            <div><dt>运行编号</dt><dd><code>{item.run_id}</code></dd></div>
          </dl>
          <Link href={`/research/${encodeURIComponent(item.task_id)}`}>查看关联任务</Link>
        </details>
      </li>)}
    </ol> : null}
    {!expanded && items.length > PREVIEW_COUNT ? <button type="button" className="btn btn-ghost btn-sm settings-authorization-show-all"
      aria-expanded={false} onClick={() => setExpanded(true)}>查看全部授权记录（共 {items.length} 条）</button> : null}
    {items.length ? <div className="settings-authorization-pagination">
      <span className="tiny muted">{nextOffset === null ? `已显示全部 ${items.length} 条记录` : `已显示 ${items.length} 条记录`}</span>
      {nextOffset !== null ? <button type="button" className="btn btn-secondary" disabled={loading}
        onClick={() => void load(nextOffset, true)}>{loading ? "正在加载…" : "加载更多"}</button> : null}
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
