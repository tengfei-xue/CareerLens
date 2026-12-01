"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Button } from "../../components/ui/shadcn/button";
import PageHeader, { Panel } from "../../components/ui/page-header";
import { EmptyState, ErrorNotice, LoadingRegion } from "../../components/ui/states";
import StatusLabel from "../../components/ui/status";
import { fetchDiagnosticSessions, type DiagnosticList } from "../../lib/diagnostic-api";

const ITEM = "grid grid-cols-[minmax(0,1fr)_auto] grid-areas-[title_title/meta_link] gap-x-4 gap-y-2 items-center py-4 border-b border-line max-md:grid-cols-[minmax(0,1fr)] max-md:grid-areas-[title/meta/link]";
const ITEM_LINK = "inline-flex items-center min-h-(--control-h) text-13 font-(--weight-control) text-action hover:text-action-hover max-md:min-h-(--touch-min)";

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
  return <div className="min-w-0 *:min-w-0">
    <PageHeader title="岗位匹配诊断" subtitle="审阅岗位要求与个人经历的匹配情况，查看待处理和已完成的诊断。"
      actions={<Button asChild><Link href="/diagnostics/new">分析一个岗位</Link></Button>} />
    {error ? <ErrorNotice title="无法读取诊断记录" actions={<Button variant="secondary" onClick={() => setAttempt(n => n + 1)}>重试</Button>}>请检查诊断服务后重试。</ErrorNotice> :
      loading || !data ? <LoadingRegion label="正在读取诊断记录…" /> :
      items.length === 0 ? <Panel title="诊断记录"><EmptyState title="还没有诊断记录" actions={<Button asChild><Link href="/diagnostics/new">分析一个岗位</Link></Button>}>添加一个目标岗位即可开始。</EmptyState></Panel> :
      <>
        <Panel title="诊断记录" caption={items.length > PREVIEW_ROWS && !expanded ? `显示最近 ${PREVIEW_ROWS} 条，共 ${items.length} 条。` : `共 ${items.length} 条。`}>
          <ul className="m-0 list-none p-0">{visible.map(item => <li className={ITEM} key={item.session_id}>
            <h2 className="m-0 text-15 font-(--weight-section) leading-(--line-heading) [overflow-wrap:anywhere] [grid-area:title]"><Link href={"/diagnostics/" + encodeURIComponent(item.session_id)}>{item.title}</Link></h2>
            <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2 text-12 text-ink-muted [grid-area:meta]">
              <StatusLabel label={labels[item.state].label} tone={labels[item.state].tone} />
              <span>更新于 <time dateTime={item.updated_at}>{new Date(item.updated_at).toLocaleString("zh-CN")}</time></span>
            </div>
            <Link className={ITEM_LINK + " [grid-area:link]"} href={"/diagnostics/" + encodeURIComponent(item.session_id)}>{item.state === "executed" ? "查看结果" : "继续诊断"}</Link>
          </li>)}</ul>
        </Panel>
        {items.length > PREVIEW_ROWS && <Button variant="quiet" size="sm" className="mt-3 justify-self-start" type="button" aria-expanded={expanded} onClick={() => setExpanded(v => !v)}>{expanded ? "收起" : `查看全部 ${items.length} 条`}</Button>}
        {pageNotice && <p className="notice" role="status">记录列表已更新，已返回最近的可用页面。</p>}
        {data && (offset > 0 || data.has_more) && <nav className="row flex-wrap gap-2" aria-label="诊断记录分页">
          {offset > 0 && <Button variant="secondary" disabled={loading} onClick={() => setOffset(n => Math.max(0, n - PAGE_SIZE))}>上一页</Button>}
          {data.has_more && offset < BROWSE_LIMIT && <Button variant="secondary" disabled={loading} onClick={() => setOffset(n => n + PAGE_SIZE)}>下一页</Button>}
          {data.has_more && offset >= BROWSE_LIMIT && <p className="m-0 text-13 text-ink-muted">已到达记录浏览上限，较早的记录暂不可查看。</p>}
        </nav>}
      </>}
  </div>;
}
