"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { fetchAccessAudit, OperationsApiError, operationsErrorMessage, type AccessAudit, type AuditAction, type AuditDecision } from "../../lib/operations-api";
import PageHeader, { Panel } from "../ui/page-header";
import StatusLabel from "../ui/status";
import Icon from "../ui/icon";
import { Button } from "../ui/shadcn/button";
import { ErrorNotice, LoadingRegion } from "../ui/states";

const ACTIONS = { operations_view: "查看运行状态", audit_view: "查看访问审计" };
const ROLES = { owner: "工作区所有者", admin: "工作区管理员", member: "工作区成员" };
const DATA_TABLE = "w-full border-collapse text-left text-12 [&_td]:h-(--touch-min) [&_td]:py-2 [&_td]:px-3 [&_td]:border-b [&_td]:border-line-quiet [&_td]:text-ink-secondary [&_td]:align-middle [&_tbody_tr:last-child_td]:border-b-0 [&_tbody_tr:hover_td]:bg-surface-row [&_td_strong]:text-ink [&_td_strong]:font-semibold";
function time(value: string) {
  return new Intl.DateTimeFormat("zh-CN", { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }).format(new Date(value));
}
export default function AccessAuditWorkspace() {
  const [data, setData] = useState<AccessAudit | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [decision, setDecision] = useState<AuditDecision | "">("");
  const [action, setAction] = useState<AuditAction | "">("");
  const active = useRef<AbortController | null>(null);
  const cursors = useRef<(string | undefined)[]>([undefined]);
  const [page, setPage] = useState(0);
  const load = useCallback(async (position: number, cursor?: string) => {
    active.current?.abort();
    const controller = new AbortController(); active.current = controller;
    setData(null); setError(null); setLoading(true);
    try {
      const result = await fetchAccessAudit({ cursor, decision: decision || undefined, action: action || undefined }, controller.signal);
      if (!controller.signal.aborted) { setData(result); setPage(position); }
    } catch (cause) { if (!controller.signal.aborted) setError(cause); }
    finally { if (!controller.signal.aborted) setLoading(false); }
  }, [decision, action]);
  useEffect(() => { cursors.current = [undefined]; setPage(0); void load(0); return () => active.current?.abort(); }, [load]);
  const refresh = () => { cursors.current = [undefined]; void load(0); };
  const denied = error instanceof OperationsApiError && error.status === 403;
  return (
    <div className="flex w-full min-w-0 flex-1 flex-col gap-5 *:min-w-0">
      <PageHeader title="访问审计" actions={<Button type="button" disabled={loading} onClick={refresh}><Icon name="refresh" size={17} />{loading ? "读取中…" : "刷新记录"}</Button>} />
      <p className="m-0 max-w-[78ch] text-14 leading-[1.7] text-ink-secondary">允许访问表示当时通过权限校验，不代表后续读取成功。记录不包含个人资料；其他访问者仅显示当时角色。</p>
      <form className="flex flex-wrap gap-4 max-md:gap-3" onSubmit={(event) => event.preventDefault()} aria-label="筛选访问记录">
      <label className="grid min-w-45 content-start gap-2 text-13 text-ink-secondary max-md:min-w-35 max-md:flex-1">访问结果<select className="h-(--control-h) rounded-control border border-line-strong bg-paper px-3 font-(inherit) text-ink outline-none focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/25" value={decision} onChange={(event) => setDecision(event.target.value as AuditDecision | "")}><option value="">全部结果</option><option value="allowed">允许访问</option><option value="denied">拒绝访问</option></select></label>
      <label className="grid min-w-45 content-start gap-2 text-13 text-ink-secondary max-md:min-w-35 max-md:flex-1">访问操作<select className="h-(--control-h) rounded-control border border-line-strong bg-paper px-3 font-(inherit) text-ink outline-none focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/25" value={action} onChange={(event) => setAction(event.target.value as AuditAction | "")}><option value="">全部操作</option><option value="operations_view">查看运行状态</option><option value="audit_view">查看访问审计</option></select></label>
    </form>
      {loading ? <LoadingRegion label="正在校验权限并读取访问记录" detail="读取完成后按访问时间从新到旧排列。" /> : null}
      {error ? <ErrorNotice title={denied ? "无法访问管理员控制台" : "访问记录读取失败"} actions={
        <>
          <Button variant="secondary" type="button" onClick={refresh}>重新检查</Button>
          <Button asChild><Link href="/">返回个人工作区</Link></Button>
        </>
      }>{operationsErrorMessage(error, "audit")}</ErrorNotice> : null}
      {data ? <>
        <div className="flex flex-wrap justify-between gap-3 rounded-control bg-surface-emphasis px-4 py-3 text-13 text-ink-secondary"><span className="flex items-center gap-2"><Icon name="lock" size={17} />当前工作区 · 仅管理访问</span><span role="status">更新于 {time(data.checked_at)}</span></div>
      <Panel title="访问记录" caption="按访问时间从新到旧排列" bodyFull>
        {data.items.length ? <div className="overflow-x-auto"><table className={DATA_TABLE + " w-full min-w-0"}><thead className="max-md:absolute max-md:size-px max-md:overflow-hidden max-md:[clip-path:inset(50%)]"><tr><th className="bg-surface-row px-5 py-3 text-14 text-ink-secondary" scope="col">访问时间</th><th className="bg-surface-row px-5 py-3 text-14 text-ink-secondary" scope="col">操作</th><th className="bg-surface-row px-5 py-3 text-14 text-ink-secondary" scope="col">访问者</th><th className="bg-surface-row px-5 py-3 text-14 text-ink-secondary" scope="col">结果</th></tr></thead><tbody className="max-md:block">{data.items.map((item) => <tr className="max-md:grid max-md:grid-cols-[minmax(0,1fr)_auto] max-md:gap-1 max-md:gap-x-3 max-md:border-t max-md:border-line max-md:px-5 max-md:py-4" key={item.id}>
          <td className="max-md:col-span-2 max-md:h-auto max-md:p-0 max-md:border-0 max-md:text-ink-secondary"><time className="text-13 tabular-nums" dateTime={item.created_at}>{time(item.created_at)}</time></td><td className="max-md:col-start-1 max-md:row-start-2 max-md:h-auto max-md:font-medium max-md:p-0 max-md:border-0 px-5 py-3 text-14">{ACTIONS[item.action]}</td><td className="max-md:col-start-1 max-md:row-start-3 max-md:h-auto max-md:p-0 max-md:border-0 px-5 py-3 text-14">{item.is_self ? "你" : "其他访问者"}<small className="mt-1 block text-12 text-ink-muted">{ROLES[item.role_at_access]}</small></td><td className="max-md:col-start-2 max-md:row-start-2 max-md:row-span-2 max-md:h-auto max-md:self-center max-md:p-0 max-md:border-0 px-5 py-3 text-14"><StatusLabel label={item.decision === "allowed" ? "允许访问" : "拒绝访问"} tone={item.decision === "allowed" ? "green" : "red"} /></td>
        </tr>)}</tbody></table></div> : <div className="flex flex-col items-center px-5 pb-8 pt-6 text-center text-ink-secondary"><Icon name="lock" size={28} className="mb-3 text-ink-muted" /><strong>没有符合筛选条件的访问记录</strong><p className="mx-0 mt-2 mb-0 max-w-[50ch] text-13">可以切换访问结果或操作，查看其他记录。</p></div>}
        <div className="flex items-center justify-between gap-3 border-t border-line-quiet px-5 py-4 text-13 text-ink-secondary max-md:flex-wrap"><span>第 {page + 1} 页 · 本页 {data.items.length} 条</span><div className="flex gap-2"><Button type="button" variant="secondary" disabled={!page || loading} onClick={() => void load(page - 1, cursors.current[page - 1])}>上一页</Button><Button type="button" variant="secondary" disabled={!data.next_cursor || loading} onClick={() => { if (data.next_cursor) { cursors.current[page + 1] = data.next_cursor; void load(page + 1, data.next_cursor); } }}>下一页</Button></div></div>
      </Panel>
        <div className="flex min-w-0 flex-wrap items-start justify-between gap-x-6 gap-y-2 pt-4">
          <h3 className="m-0 text-ink text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em]">记录范围</h3>
          <p className="m-0 max-w-[62ch] text-13 leading-(--line-prose) text-ink-secondary">仅记录功能启用后的访问，不补造历史。已失效身份、跨站请求与数据库不可用时的请求不在此列表中。</p>
        </div>
      </> : null}
    </div>
  );
}
