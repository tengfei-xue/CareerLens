"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import PageHeader, { Panel } from "../../components/ui/page-header";
import { EmptyState, ErrorNotice, LoadingRegion } from "../../components/ui/states";
import StatusLabel from "../../components/ui/status";
import "./diagnostics.css";
import { fetchDiagnosticSessions, type DiagnosticList } from "../../lib/diagnostic-api";

const labels = {
  draft: { label: "待审阅", tone: "amber" },
  reviewed: { label: "已审阅，待确认", tone: "amber" },
  confirmed: { label: "已确认，待执行", tone: "blue" },
  executed: { label: "诊断完成", tone: "green" },
} as const;
const PAGE_SIZE = 50;
const PREVIEW_ROWS = 6;
const BROWSE_LIMIT = 10000;

export default function DiagnosticsPage() {
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<DiagnosticList | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const [pageNotice, setPageNotice] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    setData(null); setError(false);
    setLoading(true);
    fetchDiagnosticSessions(offset).then(value => { if (active) setData(value); }).catch(() => { if (active) setError(true); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [offset, attempt]);
  useEffect(() => {
    if (data && offset > 0 && data.items.length === 0) {
      setPageNotice(true);
      setOffset(n => Math.max(0, n - PAGE_SIZE));
    }
  }, [data, offset]);
  useEffect(() => { setExpanded(false); }, [offset]);
  const items = data?.items ?? [];
  const visible = expanded ? items : items.slice(0, PREVIEW_ROWS);
  return <div className="diagnostic-page">
    <PageHeader title="岗位匹配诊断" subtitle="审阅岗位要求与个人经历的匹配情况，查看待处理和已完成的诊断。"
      actions={<Link className="btn btn-primary" href="/diagnostics/new">分析一个岗位</Link>} />
    {error ? <ErrorNotice title="无法读取诊断记录" actions={<button className="btn btn-secondary" onClick={() => setAttempt(n => n + 1)}>重试</button>}>请检查诊断服务后重试。</ErrorNotice> :
      loading || !data ? <LoadingRegion label="正在读取诊断记录…" /> :
      items.length === 0 ? <Panel title="诊断记录"><EmptyState title="还没有诊断记录" actions={<Link className="btn btn-primary" href="/diagnostics/new">分析一个岗位</Link>}>添加一个目标岗位即可开始。</EmptyState></Panel> :
      <>
        <Panel title="诊断记录" caption={items.length > PREVIEW_ROWS && !expanded ? `显示最近 ${PREVIEW_ROWS} 条，共 ${items.length} 条。` : `共 ${items.length} 条。`}>
          <ul className="diagnostic-list">{visible.map(item => <li className="diagnostic-item" key={item.session_id}>
            <h2 className="diagnostic-item-title"><Link href={"/diagnostics/" + encodeURIComponent(item.session_id)}>{item.title}</Link></h2>
            <div className="diagnostic-item-meta">
              <StatusLabel label={labels[item.state].label} tone={labels[item.state].tone} />
              <span>更新于 <time dateTime={item.updated_at}>{new Date(item.updated_at).toLocaleString("zh-CN")}</time></span>
            </div>
            <Link className="diagnostic-item-link" href={"/diagnostics/" + encodeURIComponent(item.session_id)}>{item.state === "executed" ? "查看结果" : "继续诊断"}</Link>
          </li>)}</ul>
        </Panel>
        {items.length > PREVIEW_ROWS && <button className="btn btn-quiet btn-sm diagnostic-expand" type="button" aria-expanded={expanded} onClick={() => setExpanded(v => !v)}>{expanded ? "收起" : `查看全部 ${items.length} 条`}</button>}
        {pageNotice && <p className="notice" role="status">记录列表已更新，已返回最近的可用页面。</p>}
        {data && (offset > 0 || data.has_more) && <nav className="row diagnostic-pagination" aria-label="诊断记录分页">
          {offset > 0 && <button className="btn btn-secondary" disabled={loading} onClick={() => setOffset(n => Math.max(0, n - PAGE_SIZE))}>上一页</button>}
          {data.has_more && offset < BROWSE_LIMIT && <button className="btn btn-secondary" disabled={loading} onClick={() => setOffset(n => n + PAGE_SIZE)}>下一页</button>}
          {data.has_more && offset >= BROWSE_LIMIT && <p>已到达记录浏览上限，较早的记录暂不可查看。</p>}
        </nav>}
      </>}
  </div>;
}
