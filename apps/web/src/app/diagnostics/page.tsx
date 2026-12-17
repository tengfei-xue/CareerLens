"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Button } from "../../components/ui/shadcn/button";
import PageHeader, { Surface, SurfaceHead } from "../../components/ui/page-header";
import { ListRow } from "../../components/ui/list-row";
import { ErrorNotice, LoadingRegion } from "../../components/ui/states";
import StatusLabel from "../../components/ui/status";
import { fetchDiagnosticSessions, type DiagnosticList } from "../../lib/diagnostic-api";
import { fetchRoles, type RoleRecord } from "../../lib/roles-api";

/* 列表时间只到分钟：秒在这一页没有任何用途，却让四行时间戳宽度各不相同，
   整列读起来参差不齐。 */
const TIME = new Intl.DateTimeFormat("zh-CN", { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false });

const labels = {
  draft: { label: "待审阅", tone: "amber" },
  reviewed: { label: "已审阅，待确认", tone: "amber" },
  /* 蓝色在本产品里只表示"可以点"。这个状态标签点不动，用灰色。 */
  confirmed: { label: "已确认，待执行", tone: "gray" },
  executed: { label: "分析完成", tone: "green" },
} as const;
const PAGE_SIZE = 50;
const BROWSE_LIMIT = 10000;

/* 按钮名必须说清点进去会发生什么：已确认的记录进去是「继续分析」，
   原来统一写「继续审阅」，用户以为还要再审一遍要求，实际这一步已经做完了。 */
function actionLabel(state: DiagnosticList["items"][number]["state"]): string {
  if (state === "executed") return "查看结果";
  if (state === "confirmed") return "继续分析";
  return "继续审阅";
}

export default function DiagnosticsPage() {
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<DiagnosticList | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const [pageNotice, setPageNotice] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [roles, setRoles] = useState<RoleRecord[]>([]);
  useEffect(() => {
    let active = true;
    setData(null); setError(false);
    setLoading(true);
    fetchDiagnosticSessions(offset).then(value => { if (active) setData(value); }).catch(() => { if (active) setError(true); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [offset, attempt]);
  useEffect(() => {
    let active = true;
    fetchRoles().then(value => { if (active) setRoles(value); }).catch(() => { if (active) setRoles([]); });
    return () => { active = false; };
  }, []);
  useEffect(() => {
    if (data && offset > 0 && data.items.length === 0) {
      setPageNotice(true);
      setOffset(n => Math.max(0, n - PAGE_SIZE));
    }
  }, [data, offset]);
  const items = data?.items ?? [];
  const pending = items.filter(item => item.state !== "executed").length;
  const history = [...items].sort((a, b) => Number(a.state === "executed") - Number(b.state === "executed"));
  return <div className="flex min-w-0 flex-1 flex-col *:min-w-0">
    <PageHeader title="岗位匹配"
      note="逐条审阅一个岗位的要求，确认后再分析它与你的经历差在哪里。"
      stats={data ? [
        { label: "记录", value: items.length, hint: "条" },
        ...(pending ? [{ label: "待处理", value: pending, hint: "条" }] : []),
      ] : undefined}
      className="mb-5"
      actions={items.length || loading || error ? <Button asChild><Link href="/diagnostics/new">分析新岗位</Link></Button> : undefined} />
    <div className="flex min-w-0 flex-col *:min-w-0">
    {error ? <ErrorNotice title="无法读取分析记录" actions={<Button variant="secondary" onClick={() => setAttempt(n => n + 1)}>重试</Button>}>请确认服务可用后重试。</ErrorNotice> :
      loading || !data ? <LoadingRegion label="正在读取分析记录…" /> :
      items.length === 0 ? <div className="grid min-w-0 flex-1 gap-4 lg:grid-cols-[minmax(0,1fr)_300px] lg:items-start">
        <Surface labelledBy="diagnostics-empty-heading" className="flex flex-1 flex-col">
          <SurfaceHead id="diagnostics-empty-heading" title="还没有分析过岗位" />
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2 py-3">
            <Button asChild><Link href="/diagnostics/new">分析新岗位</Link></Button>
          </div>
        </Surface>
        <Surface labelledBy="diagnostics-roles-heading">
          <SurfaceHead id="diagnostics-roles-heading" title="已保存的岗位" />
          {roles.length ? <ul className="m-0 list-none p-0">
            {roles.slice(0, 6).map((role) => <li className="border-b border-line-quiet last:border-b-0" key={role.id}>
              <Link className="block min-w-0 py-2.5 no-underline" href={"/roles/" + encodeURIComponent(role.id)}>
                <span className="block text-13 leading-[1.45] text-ink hover:text-action-hover [overflow-wrap:anywhere]">{role.title}</span>
                <span className="mt-0.5 block text-11 text-ink-muted">{[role.company, role.location].filter(Boolean).join(" · ") || "已保存岗位"}</span>
              </Link>
            </li>)}
          </ul> : <p className="m-0 py-3 text-13 leading-[1.65] text-ink-secondary">还没有保存岗位。先在目标岗位里选一个，再回来分析。</p>}
        </Surface>
      </div> :
      <div className="flex min-w-0 flex-col gap-6">
      <div className="flex min-w-0 flex-col">
      <Surface labelledBy="diagnostics-history-heading" className="flex min-w-0 flex-col">
        <div className="flex flex-wrap items-baseline gap-x-8 gap-y-2 pb-3">
          <h2 className="m-0 text-ink text-20 font-(--weight-section) leading-[1.3] tracking-[-0.015em]" id="diagnostics-history-heading">分析记录</h2>
        </div>
        {/* 行形状与「目标岗位」「我的经历」统一：标题和状态在左、入口靠右成列。
            原来把按钮接在时间后面，时间戳长短不同，按钮就一行一个位置。 */}
        <ul className="m-0 flex list-none flex-col p-0">{history.map(item => <li key={item.session_id}>
          <ListRow
            interactive
            title={<Link className="inline-flex min-h-7 items-center text-ink no-underline hover:text-action-hover" href={"/diagnostics/" + encodeURIComponent(item.session_id)}>{item.title}</Link>}
            metaBelow
            meta={<>
              <StatusLabel label={labels[item.state].label} tone={labels[item.state].tone} />
              <time className="tabular-nums" dateTime={item.updated_at}>{TIME.format(new Date(item.updated_at))}</time>
            </>}
            actions={<Button variant="secondary" size="sm" asChild>
              <Link href={"/diagnostics/" + encodeURIComponent(item.session_id)}>{actionLabel(item.state)}</Link>
            </Button>}
          />
        </li>)}</ul>
        {data && (offset > 0 || data.has_more) ? <div className="flex flex-wrap items-center gap-2 pt-2.5">
          {offset > 0 && <Button variant="quiet" size="sm" disabled={loading} onClick={() => setOffset(n => Math.max(0, n - PAGE_SIZE))}>上一页</Button>}
          {data?.has_more && offset < BROWSE_LIMIT && <Button variant="quiet" size="sm" disabled={loading} onClick={() => setOffset(n => n + PAGE_SIZE)}>下一页</Button>}
          {data?.has_more && offset >= BROWSE_LIMIT && <span className="text-12 text-ink-muted">已到达记录浏览上限，较早的记录暂不可查看。</span>}
        </div> : null}
        {pageNotice && <p className="m-0 py-2.5 text-12 text-ink-muted" role="status">记录列表已更新，已返回最近的可用页面。</p>}
      </Surface>
      </div>
      </div>}
    </div>
  </div>;
}
