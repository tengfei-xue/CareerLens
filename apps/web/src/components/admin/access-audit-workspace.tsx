"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { fetchAccessAudit, OperationsApiError, operationsErrorMessage, type AccessAudit, type AuditAction, type AuditDecision } from "../../lib/operations-api";
import PageHeader, { Panel } from "../ui/page-header";
import StatusLabel from "../ui/status";
import Icon from "../ui/icon";

const ACTIONS = { operations_view: "查看运行状态", audit_view: "查看访问审计" };
const ROLES = { owner: "工作区所有者", admin: "工作区管理员", member: "工作区成员" };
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
  return <>
    <PageHeader title="访问审计" subtitle="查看当前工作区管理访问的授权记录" actions={<button type="button" className="btn btn-secondary" disabled={loading} onClick={refresh}><Icon name="refresh" size={17} />{loading ? "读取中…" : "刷新记录"}</button>} />
    <p className="admin-audit-note">允许访问表示当时通过权限校验，不代表后续读取成功。记录不包含个人资料；其他访问者仅显示当时角色。</p>
    <form className="admin-audit-filters" onSubmit={(event) => event.preventDefault()}>
      <label>访问结果<select value={decision} onChange={(event) => setDecision(event.target.value as AuditDecision | "")}><option value="">全部结果</option><option value="allowed">允许访问</option><option value="denied">拒绝访问</option></select></label>
      <label>访问操作<select value={action} onChange={(event) => setAction(event.target.value as AuditAction | "")}><option value="">全部操作</option><option value="operations_view">查看运行状态</option><option value="audit_view">查看访问审计</option></select></label>
    </form>
    {loading ? <div className="admin-loading" role="status"><span className="admin-loading-marker" />正在校验权限并读取访问记录…</div> : null}
    {error ? <section className="admin-access-error" role="alert"><Icon name={denied ? "lock" : "warning"} size={28} /><h2>{denied ? "无法访问管理员控制台" : "访问记录读取失败"}</h2><p>{operationsErrorMessage(error, "audit")}</p><div><button className="btn btn-secondary" type="button" onClick={refresh}>重新检查</button><Link className="btn btn-primary" href="/">返回个人工作区</Link></div></section> : null}
    {data ? <>
      <div className="admin-context"><span><Icon name="lock" size={17} />当前工作区 · 仅管理访问</span><span role="status">更新于 {time(data.checked_at)}</span></div>
      <Panel title="访问记录" caption="按访问时间从新到旧排列" bodyFull>
        {data.items.length ? <div className="admin-table-wrap"><table className="data admin-audit-table"><thead><tr><th scope="col">访问时间</th><th scope="col">操作</th><th scope="col">访问者</th><th scope="col">结果</th></tr></thead><tbody>{data.items.map((item) => <tr key={item.id}>
          <td><time dateTime={item.created_at}>{time(item.created_at)}</time></td><td>{ACTIONS[item.action]}</td><td>{item.is_self ? "你" : "其他访问者"}<small>{ROLES[item.role_at_access]}</small></td><td><StatusLabel label={item.decision === "allowed" ? "允许访问" : "拒绝访问"} tone={item.decision === "allowed" ? "green" : "red"} /></td>
        </tr>)}</tbody></table></div> : <div className="admin-empty"><Icon name="lock" size={28} /><strong>没有符合筛选条件的访问记录</strong><p>可以切换访问结果或操作，查看其他记录。</p></div>}
        <div className="admin-audit-pagination"><span>第 {page + 1} 页 · 本页 {data.items.length} 条</span><div><button type="button" className="btn btn-secondary" disabled={!page || loading} onClick={() => void load(page - 1, cursors.current[page - 1])}>上一页</button><button type="button" className="btn btn-secondary" disabled={!data.next_cursor || loading} onClick={() => { if (data.next_cursor) { cursors.current[page + 1] = data.next_cursor; void load(page + 1, data.next_cursor); } }}>下一页</button></div></div>
      </Panel>
      <p className="admin-footnote">仅记录功能启用后的访问，不补造历史。已失效身份、跨站请求与数据库不可用时的请求不在此列表中。</p>
    </> : null}
  </>;
}
