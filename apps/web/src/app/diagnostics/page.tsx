"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Button } from "../../components/ui/shadcn/button";
import PageHeader, { Surface, SurfaceHead } from "../../components/ui/page-header";
import { ErrorNotice, LoadingRegion } from "../../components/ui/states";
import StatusLabel from "../../components/ui/status";
import { fetchDiagnosticSessions, type DiagnosticList } from "../../lib/diagnostic-api";
import { fetchRoles, type RoleRecord } from "../../lib/roles-api";

const ITEM = "grid grid-cols-[minmax(0,1fr)_110px_150px_72px] items-center gap-x-6 gap-y-2 border-b border-line-quiet py-3.5 last:border-b-0 hover:bg-surface-row max-md:grid-cols-[minmax(0,1fr)] ";
const ITEM_LINK = "inline-flex items-center min-h-(--control-h) text-13 font-(--weight-control) text-action hover:text-action-hover max-md:min-h-(--touch-min)";
const HEAD = "grid grid-cols-[minmax(0,1fr)_110px_150px_72px] items-center gap-x-6 border-b border-line py-2 text-11 font-(--weight-control) text-ink-muted max-md:hidden";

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
  useEffect(() => { setExpanded(false); }, [offset]);
  const items = data?.items ?? [];
  const pending = items.filter(item => item.state !== "executed").length;
  const finished = items.length - pending;
  const resume = items.find(item => item.state !== "executed") ?? null;
  const history = resume ? items.filter(item => item.session_id !== resume.session_id) : items;
  const historyVisible = expanded ? history : history.slice(0, PREVIEW_ROWS);
  return <div className="flex min-w-0 flex-1 flex-col *:min-w-0">
    <PageHeader title="岗位匹配诊断" subtitle="岗位要求与你的经历逐条对照，未完成的诊断会保留进度。"
      stats={data ? [
        { label: "诊断记录", value: items.length, hint: "条" },
        { label: "进行中", value: pending, hint: "条" },
        { label: "已完成", value: finished, hint: "条" },
        { label: "已保存岗位", value: roles.length, hint: "个" },
      ] : undefined}
      className="mb-5"
      actions={items.length || loading || error ? <Button asChild><Link href="/diagnostics/new">分析一个岗位</Link></Button> : undefined} />
    <div className="flex min-w-0 flex-col *:min-w-0">
    {error ? <ErrorNotice title="无法读取诊断记录" actions={<Button variant="secondary" onClick={() => setAttempt(n => n + 1)}>重试</Button>}>请检查诊断服务后重试。</ErrorNotice> :
      loading || !data ? <LoadingRegion label="正在读取诊断记录…" /> :
      items.length === 0 ? <div className="grid min-w-0 flex-1 gap-4 xl:grid-cols-[minmax(0,1fr)_300px] xl:items-stretch">
        <Surface labelledBy="diagnostics-empty-heading" className="flex flex-1 flex-col">
          <SurfaceHead id="diagnostics-empty-heading" title="开始第一次诊断" note="选一个目标岗位，系统把岗位要求拆成一条条，与你已保存的经历逐条对照。" />
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2 py-4">
            <Button asChild><Link href="/diagnostics/new">分析一个岗位</Link></Button>
            <Button variant="secondary" asChild><Link href="/roles">先看目标岗位</Link></Button>
            <span className="text-12 text-ink-muted">一份诊断通常需要几分钟，中途离开会保留进度。</span>
          </div>
          <ol className="m-0 flex flex-1 list-none flex-col border-t border-line-quiet p-0">
            {[
              ["选岗位", "从已保存的岗位里选，或按方向查找牛客公开岗位。"],
              ["对照经历", "每条要求标明你的经历中是否有可用依据。"],
              ["带走缺口", "列出仍需补齐的能力和可以准备的方向。"],
              ["转为准备", "确认后的缺口可直接生成面试准备方案。"],
            ].map(([title, detail], index) => (
              <li key={title} className="grid flex-1 grid-cols-[22px_minmax(0,1fr)] gap-x-3 border-b border-line-quiet py-3">
                <span className="pt-px text-11 tabular-nums text-ink-muted">{String(index + 1).padStart(2, "0")}</span>
                <div className="min-w-0">
                  <p className="m-0 text-13 font-(--weight-section) text-ink">{title}</p>
                  <p className="m-0 mt-0.5 text-12 leading-[1.6] text-ink-secondary">{detail}</p>
                </div>
              </li>
            ))}
          </ol>
        </Surface>
        <Surface labelledBy="diagnostics-roles-heading">
          <SurfaceHead id="diagnostics-roles-heading" title="从已保存的岗位开始" note="选一个岗位直接进入对照"
            action={<Link className="text-12 text-ink-secondary no-underline hover:text-action" href="/roles?view=saved">管理</Link>} />
          {roles.length ? <ul className="m-0 list-none p-0">
            {roles.slice(0, 6).map((role) => <li className="border-b border-line-quiet last:border-b-0" key={role.id}>
              <Link className="block min-w-0 py-2.5 no-underline" href={"/roles/" + encodeURIComponent(role.id)}>
                <span className="block text-13 leading-[1.45] text-ink hover:text-action [overflow-wrap:anywhere]">{role.title}</span>
                <span className="mt-0.5 block text-11 text-ink-muted">{[role.company, role.location].filter(Boolean).join(" · ") || "已保存岗位"}</span>
              </Link>
            </li>)}
          </ul> : <p className="m-0 py-3 text-12 leading-[1.7] text-ink-muted">还没有保存的岗位。先到目标岗位页添加一个，之后就能在这里直接对照。</p>}
          <div className="mt-2 border-t border-line-quiet pt-3">
            <Button variant="secondary" size="sm" asChild><Link href="/roles">去找岗位</Link></Button>
          </div>
        </Surface>
      </div> :
      <div className="flex min-w-0 flex-col gap-8">
      {resume ? <Surface labelledBy="diagnostics-resume-heading" className="flex min-w-0 flex-col">
        <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-8 gap-y-3">
          <div className="min-w-0 flex-1">
            <p className="m-0 text-11 font-(--weight-control) tracking-[0.06em] text-ink-muted">继续上次诊断</p>
            <h2 className="m-0 mt-1.5 min-w-0 text-18 leading-[1.4] font-(--weight-section) tracking-[-0.015em] text-ink [overflow-wrap:anywhere]" id="diagnostics-resume-heading">
              <Link className="text-ink no-underline hover:text-action" href={"/diagnostics/" + encodeURIComponent(resume.session_id)}>{resume.title}</Link>
            </h2>
            <p className="m-0 mt-1.5 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-12 text-ink-muted">
              <StatusLabel label={labels[resume.state].label} tone={labels[resume.state].tone} />
              <time className="tabular-nums" dateTime={resume.updated_at}>{new Date(resume.updated_at).toLocaleString("zh-CN")}</time>
              <span>审阅确认后才会生成结果</span>
            </p>
          </div>
          <Button variant="secondary" asChild className="flex-none"><Link href={"/diagnostics/" + encodeURIComponent(resume.session_id)}>继续审阅</Link></Button>
        </div>
      </Surface> : <Surface labelledBy="diagnostics-table-heading" className="flex min-w-0 flex-col">
        <h2 className="m-0 text-18 font-(--weight-section) leading-[1.3] tracking-[-0.016em] text-ink" id="diagnostics-table-heading">全部诊断</h2>
        <p className="m-0 mt-1.5 text-13 leading-[1.6] text-ink-secondary">已完成的诊断可以随时回看，结果里的每一条要求都带岗位原文出处。</p>
      </Surface>}
      <div className="grid min-w-0 items-start gap-8 lg:grid-cols-[minmax(0,1fr)_300px]">
      <div className="flex min-w-0 flex-col gap-8">
      {resume ? <Surface labelledBy="diagnostics-history-heading" className="flex min-w-0 flex-col">
        <div className="flex flex-wrap items-center gap-x-8 gap-y-2 pb-3">
          <h2 className="m-0 text-18 leading-[1.3] font-(--weight-section) tracking-[-0.016em] text-ink" id="diagnostics-history-heading">历史诊断</h2>
          <span className="ml-auto text-12 text-ink-muted">{history.length > PREVIEW_ROWS && !expanded ? `显示最近 ${PREVIEW_ROWS} 条` : `共 ${history.length} 条`}</span>
        </div>
        <div className={HEAD} aria-hidden="true"><span>岗位</span><span>状态</span><span>更新时间</span><span>操作</span></div>
        <ul className="m-0 flex list-none flex-col p-0">{historyVisible.map(item => <li className={ITEM} key={item.session_id}>
          <h2 className="m-0 min-w-0 text-14 font-(--weight-control) leading-[1.45] [overflow-wrap:anywhere] max-md:col-span-full"><Link className="text-ink no-underline hover:text-action" href={"/diagnostics/" + encodeURIComponent(item.session_id)}>{item.title}</Link></h2>
          <span className="max-md:col-span-full"><StatusLabel label={labels[item.state].label} tone={labels[item.state].tone} /></span>
          <time className="text-12 tabular-nums text-ink-muted max-md:col-span-full" dateTime={item.updated_at}>{new Date(item.updated_at).toLocaleString("zh-CN")}</time>
          <Link className={ITEM_LINK + " justify-start max-md:col-span-full"} href={"/diagnostics/" + encodeURIComponent(item.session_id)}>{item.state === "executed" ? "查看结果" : "继续"}</Link>
        </li>)}</ul>
        {history.length > PREVIEW_ROWS || (data && (offset > 0 || data.has_more)) ? <div className="flex flex-wrap items-center gap-2 border-t border-line-quiet py-2.5">
          {history.length > PREVIEW_ROWS ? <Button variant="quiet" size="sm" type="button" aria-expanded={expanded} onClick={() => setExpanded(v => !v)}>{expanded ? "收起" : `查看全部 ${history.length} 条`}</Button> : null}
          {offset > 0 && <Button variant="quiet" size="sm" disabled={loading} onClick={() => setOffset(n => Math.max(0, n - PAGE_SIZE))}>上一页</Button>}
          {data?.has_more && offset < BROWSE_LIMIT && <Button variant="quiet" size="sm" disabled={loading} onClick={() => setOffset(n => n + PAGE_SIZE)}>下一页</Button>}
          {data?.has_more && offset >= BROWSE_LIMIT && <span className="text-12 text-ink-muted">已到达记录浏览上限，较早的记录暂不可查看。</span>}
        </div> : null}
        {pageNotice && <p className="m-0 border-t border-line-quiet py-2.5 text-12 text-ink-muted" role="status">记录列表已更新，已返回最近的可用页面。</p>}
      </Surface> : null}
      <Surface labelledBy="diagnostics-next-heading" className="min-w-0">
        <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 border-b border-line pb-3">
          <h2 className="m-0 text-18 leading-[1.3] font-(--weight-section) tracking-[-0.016em] text-ink" id="diagnostics-next-heading">诊断之后</h2>
          <span className="text-12 text-ink-muted">每条结论都能回到岗位原文</span>
        </div>
        <ol className="m-0 grid list-none grid-cols-1 gap-x-10 p-0 md:grid-cols-3">
          {[
            ["带走缺口", "待确认的要求会集中列出，补充经历后可以重新诊断。"],
            ["转成准备", "确认后的差距直接生成面试准备方案，不需要重新录入岗位。"],
            ["对照资料", "每个缺口都关联学习资料与引用出处，方便核对原文。"],
          ].map(([title, detail], index) => (
            <li key={title} className="border-b border-line-quiet py-4 last:border-b-0 md:border-b-0 md:border-r md:border-line-quiet md:pr-6 md:last:border-r-0">
              <p className="m-0 text-11 tabular-nums text-ink-muted">{String(index + 1).padStart(2, "0")}</p>
              <h3 className="m-0 mt-1.5 text-14 font-(--weight-section) text-ink">{title}</h3>
              <p className="m-0 mt-1 text-12 leading-[1.65] text-ink-secondary">{detail}</p>
            </li>
          ))}
        </ol>
      </Surface>
      </div>
      <Surface labelledBy="diagnostics-roles-heading" className="min-w-0">
        <SurfaceHead id="diagnostics-roles-heading" title="从已保存的岗位开始" note="选一个岗位直接进入对照"
          action={<Link className="text-12 text-ink-secondary no-underline hover:text-action" href="/roles?view=saved">管理</Link>} />
        {roles.length ? <ul className="m-0 list-none p-0">
          {roles.slice(0, 8).map((role) => <li className="border-b border-line-quiet last:border-b-0" key={role.id}>
            <Link className="block min-w-0 py-2.5 no-underline" href={"/roles/" + encodeURIComponent(role.id)}>
              <span className="block text-13 leading-[1.45] text-ink hover:text-action [overflow-wrap:anywhere]">{role.title}</span>
              <span className="mt-0.5 block text-11 text-ink-muted">{[role.company, role.location].filter(Boolean).join(" · ") || "已保存岗位"}</span>
            </Link>
          </li>)}
        </ul> : <p className="m-0 py-3 text-12 leading-[1.7] text-ink-muted">还没有保存的岗位。先到目标岗位页添加一个，之后就能在这里直接对照。</p>}
        <div className="mt-2 border-t border-line-quiet pt-3">
          <Button variant="secondary" size="sm" asChild><Link href="/roles">去找岗位</Link></Button>
        </div>
      </Surface>
      </div>
      </div>}
    </div>
  </div>;
}
