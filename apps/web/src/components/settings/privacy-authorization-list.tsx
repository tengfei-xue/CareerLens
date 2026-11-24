"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  fetchModelAuthorizations,
  modelAuthorizationsErrorMessage,
  type ModelAuthorization,
  type ModelAuthorizationStatus,
} from "../../lib/model-authorizations-api";
import { EmptyState, ErrorNotice, LoadingRegion } from "../ui/states";
import StatusLabel, { type StatusTone } from "../ui/status";

const STATUS_VIEW: Record<ModelAuthorizationStatus, { label: string; tone: StatusTone; note: string }> = {
  active: { label: "有效", tone: "green", note: "服务端记录显示授权仍在有效期内。" },
  expired: { label: "已过期", tone: "gray", note: "授权已超过有效期。" },
  closed: { label: "已关闭", tone: "gray", note: "服务端已关闭这项授权记录。" },
  processed: { label: "已处理", tone: "blue", note: "服务端记录显示相关模型处理已完成。" },
  possibly_sent: { label: "可能已发送", tone: "amber", note: "请求可能已发送，服务端结果尚未确认。" },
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
  const requestRef = useRef<AbortController | null>(null);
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
    };
  }, [load]);

  function retry() {
    const append = items.length > 0 && nextOffset !== null;
    void load(append ? nextOffset : 0, append);
  }

  return <div className="settings-authorization" aria-busy={loading}>
    {error ? <ErrorNotice title="授权记录暂未更新" actions={
      <button type="button" className="btn btn-secondary btn-sm" disabled={loading} onClick={retry}>重新读取</button>
    }>{error}</ErrorNotice> : null}
    {loading && !items.length ? <LoadingRegion label="正在读取模型授权记录…" /> : null}
    {loaded && !loading && !error && !items.length ? <EmptyState title="暂无可用授权记录">
      每次任务确认的授权范围将在这里显示。
    </EmptyState> : null}
    {items.length ? <ol className="settings-authorization-list" aria-label="模型授权记录">
      {items.map((item) => <li className="settings-authorization-item" key={item.run_id}>
        <div className="settings-authorization-head">
          <div>
            <h3>{PROVIDER_LABELS[item.provider] ?? item.provider} · {item.model}</h3>
            <p>{PURPOSE_LABELS[item.purpose] ?? item.purpose}</p>
          </div>
          <AuthorizationStatus value={item.status} />
        </div>
        <p className="settings-authorization-summary">
          确认于 <time dateTime={item.confirmed_at}>{formatTime(item.confirmed_at)}</time>
          <span aria-hidden="true"> · </span>
          有效期至 <time dateTime={item.expires_at}>{formatTime(item.expires_at)}</time>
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
    {items.length ? <div className="settings-authorization-pagination">
      <span className="tiny muted">{nextOffset === null ? `已显示全部 ${items.length} 条记录` : `已显示 ${items.length} 条记录`}</span>
      {nextOffset !== null ? <button type="button" className="btn btn-secondary" disabled={loading}
        onClick={() => void load(nextOffset, true)}>{loading ? "正在加载…" : "加载更多"}</button> : null}
    </div> : null}
  </div>;
}
