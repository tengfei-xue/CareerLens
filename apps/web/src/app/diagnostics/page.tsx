"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Button } from "../../components/ui/shadcn/button";
import PageHeader, { Surface, SurfaceHead } from "../../components/ui/page-header";
import { ErrorNotice, LoadingRegion } from "../../components/ui/states";
import StatusLabel from "../../components/ui/status";
import { fetchDiagnosticSessions, type DiagnosticList } from "../../lib/diagnostic-api";

const ITEM = "grid grid-cols-[minmax(0,1fr)_120px_170px_76px] items-center gap-x-6 gap-y-2 border-b border-line-quiet px-5 py-3.5 last:border-b-0 hover:bg-surface-row max-md:grid-cols-[minmax(0,1fr)] max-md:px-4";
const ITEM_LINK = "inline-flex items-center min-h-(--control-h) text-13 font-(--weight-control) text-action hover:text-action-hover max-md:min-h-(--touch-min)";
const HEAD = "grid grid-cols-[minmax(0,1fr)_120px_170px_76px] items-center gap-x-6 border-b border-line bg-surface-soft px-5 py-2 text-11 font-(--weight-control) text-ink-muted max-md:hidden";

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
  const pending = items.filter(item => item.state !== "executed").length;
  const finished = items.length - pending;
  return <div className="min-w-0 *:min-w-0">
    <PageHeader title="岗位匹配诊断" subtitle="岗位要求与你的经历逐条对照，未完成的诊断会保留进度。"
      actions={items.length || loading || error ? <Button asChild><Link href="/diagnostics/new">分析一个岗位</Link></Button> : undefined} />
    {error ? <ErrorNotice title="无法读取诊断记录" actions={<Button variant="secondary" onClick={() => setAttempt(n => n + 1)}>重试</Button>}>请检查诊断服务后重试。</ErrorNotice> :
      loading || !data ? <LoadingRegion label="正在读取诊断记录…" /> :
      items.length === 0 ? <div className="min-w-0 border-t border-line pt-8">
        <div className="flex min-w-0 flex-wrap items-end justify-between gap-x-10 gap-y-4">
          <div className="min-w-0 max-w-[62ch]">
            <h2 className="m-0 text-20 leading-[1.35] font-(--weight-title) text-ink">还没有诊断记录</h2>
            <p className="m-0 mt-2.5 text-13 leading-[1.7] text-ink-secondary">
              选一个目标岗位，系统会把它拆成一条条要求，与你已保存的经历逐条对照，指出有依据的部分和仍需补齐的部分。
            </p>
          </div>
          <div className="flex flex-none flex-wrap items-center gap-x-5 gap-y-2">
            <Button asChild><Link href="/diagnostics/new">分析一个岗位</Link></Button>
            <Button variant="link" asChild><Link href="/roles">先看目标岗位</Link></Button>
          </div>
        </div>
        <ol className="m-0 mt-8 grid list-none gap-0 p-0 lg:grid-cols-3">
          {[
            ["01", "挑一个目标岗位", "从已保存的岗位里选，或按方向查找一个牛客公开岗位。"],
            ["02", "逐条对照经历", "每条要求旁边标明你的经历中是否有可用依据。"],
            ["03", "带走缺口清单", "列出仍需补齐的能力，并给出可以准备的方向。"],
          ].map(([step, title, detail]) => (
            <li key={step} className="min-w-0 border-t border-line px-0 py-4 lg:px-5 lg:first:pl-0 lg:last:pr-0">
              <div className="flex items-baseline gap-3">
                <span className="text-11 tabular-nums text-ink-muted">{step}</span>
                <p className="m-0 text-13 font-(--weight-control) text-ink">{title}</p>
              </div>
              <p className="m-0 mt-1.5 text-12 leading-[1.65] text-ink-secondary">{detail}</p>
            </li>
          ))}
        </ol>
      </div> :
      <Surface labelledBy="diagnostics-table-heading">
        <div className="flex flex-wrap items-center gap-x-8 gap-y-2 px-5 py-3 max-md:px-4">
          <span className="text-13 font-(--weight-section)" id="diagnostics-table-heading">全部诊断</span>
          <span className="text-12 text-ink-muted"><b className="font-(--weight-section) tabular-nums text-ink">{items.length}</b> 条 · 进行中 <b className="font-(--weight-section) tabular-nums text-ink">{pending}</b> · 已完成 <b className="font-(--weight-section) tabular-nums text-ink">{finished}</b></span>
          <span className="ml-auto text-12 text-ink-muted">{items.length > PREVIEW_ROWS && !expanded ? `显示最近 ${PREVIEW_ROWS} 条` : `共 ${items.length} 条`}</span>
        </div>
        <div className={HEAD} aria-hidden="true"><span>岗位</span><span>状态</span><span>更新时间</span><span>操作</span></div>
        <ul className="m-0 list-none p-0">{visible.map(item => <li className={ITEM} key={item.session_id}>
          <h2 className="m-0 min-w-0 text-14 font-(--weight-control) leading-[1.45] [overflow-wrap:anywhere] max-md:col-span-full"><Link className="text-ink no-underline hover:text-action" href={"/diagnostics/" + encodeURIComponent(item.session_id)}>{item.title}</Link></h2>
          <span className="max-md:col-span-full"><StatusLabel label={labels[item.state].label} tone={labels[item.state].tone} /></span>
          <time className="text-12 tabular-nums text-ink-muted max-md:col-span-full" dateTime={item.updated_at}>{new Date(item.updated_at).toLocaleString("zh-CN")}</time>
          <Link className={ITEM_LINK + " justify-start max-md:col-span-full"} href={"/diagnostics/" + encodeURIComponent(item.session_id)}>{item.state === "executed" ? "查看结果" : "继续"}</Link>
        </li>)}</ul>
        {items.length > PREVIEW_ROWS || (data && (offset > 0 || data.has_more)) ? <div className="flex flex-wrap items-center gap-2 border-t border-line-quiet px-5 py-2.5 max-md:px-4">
          {items.length > PREVIEW_ROWS ? <Button variant="quiet" size="sm" type="button" aria-expanded={expanded} onClick={() => setExpanded(v => !v)}>{expanded ? "收起" : `查看全部 ${items.length} 条`}</Button> : null}
          {offset > 0 && <Button variant="quiet" size="sm" disabled={loading} onClick={() => setOffset(n => Math.max(0, n - PAGE_SIZE))}>上一页</Button>}
          {data?.has_more && offset < BROWSE_LIMIT && <Button variant="quiet" size="sm" disabled={loading} onClick={() => setOffset(n => n + PAGE_SIZE)}>下一页</Button>}
          {data?.has_more && offset >= BROWSE_LIMIT && <span className="text-12 text-ink-muted">已到达记录浏览上限，较早的记录暂不可查看。</span>}
        </div> : null}
        {pageNotice && <p className="m-0 border-t border-line-quiet px-5 py-2.5 text-12 text-ink-muted max-md:px-4" role="status">记录列表已更新，已返回最近的可用页面。</p>}
      </Surface>}
  </div>;
}
