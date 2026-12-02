"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { fetchOperations, OperationsApiError, operationsErrorMessage, type OperationsSnapshot } from "../../lib/operations-api";
import PageHeader, { Panel } from "../ui/page-header";
import StatusLabel from "../ui/status";
import Icon from "../ui/icon";
import { Button } from "../ui/shadcn/button";

export type OperationsView = "overview" | "services" | "connections" | "exceptions";
const TITLES: Record<OperationsView, string> = { overview: "运行管理", services: "服务与队列", connections: "采集连接", exceptions: "异常记录" };
const DESCRIPTIONS: Record<OperationsView, string> = {
  overview: "服务、任务投递与外部连接的运行情况", services: "查看服务连通性、任务状态与持久化投递记录",
  connections: "查看招聘平台与学习资料检索的接入情况", exceptions: "查看当前运行风险与近 24 小时失败汇总",
};
type Detail = { title: string; body: string };
const RECRUITMENT: Record<OperationsSnapshot["connections"]["recruitment"], { label: string; body: string }> = {
  not_configured: {
    label: "未接入",
    body: "用户可手动添加岗位或导入支持的公开链接。",
  },
  nowcoder_public: {
    label: "牛客公开岗位",
    body: "牛客按求职方向和城市查找公开岗位。最新查找状态可在目标岗位页查看。",
  },
  jobicy_public_engineering: {
    label: "Jobicy 公开技术岗位",
    body: "Jobicy 提供国际远程技术岗位。最新获取状态可在目标岗位页查看。",
  },
  jobicy_and_nowcoder_public: {
    label: "牛客与 Jobicy",
    body: "牛客按求职方向和城市查找公开岗位，Jobicy 提供国际远程技术岗位。最新获取状态可在目标岗位页查看。",
  },
};
const SERVICES = [
  { key: "api", title: "API 服务", body: "当前管理请求已成功返回。此结果仅代表本次请求，不代表所有服务持续可用。" },
  { key: "worker_heartbeat", title: "Agent 任务工作器", body: "检查当前任务消息服务的工作器存活标记。消费任务队列的工作器每 5 秒刷新一次，停止后最多 20 秒过期。检测到表示近期至少有一个工作器响应，不保证每项任务成功；未检测到时请检查工作器是否启动、队列是否正确。检查失败时无法判断在线状态，请检查消息服务后刷新。" },
  { key: "redis", title: "任务消息服务", body: "对已配置 Redis 执行一次 PING，连接与读取各限时 1 秒。不会读取消息内容；连通不等于队列无积压或消费者在线。" },
  { key: "database", title: "数据库连接", body: "本次工作区权限查询和只读运行汇总已成功。汇总查询单条限时 2 秒；不会读取个人背景、任务内容或报告原文。" },
] as const;
function time(value: string | null): string {
  return value ? new Intl.DateTimeFormat("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }).format(new Date(value)) : "—";
}

export default function OperationsWorkspace({ view }: { view: OperationsView }) {
  const [snapshot, setSnapshot] = useState<OperationsSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [detail, setDetail] = useState<Detail | null>(null);
  const active = useRef<AbortController | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const load = useCallback(async () => {
    active.current?.abort();
    const controller = new AbortController(); active.current = controller;
    setLoading(true); setError(null); setSnapshot(null);
    try {
      const data = await fetchOperations(controller.signal);
      if (!controller.signal.aborted) setSnapshot(data);
    } catch (cause) { if (!controller.signal.aborted) setError(cause); }
    finally { if (!controller.signal.aborted) setLoading(false); }
  }, []);
  useEffect(() => { void load(); return () => active.current?.abort(); }, [load, view]);
  const showDetail = (value: Detail) => { setDetail(value); dialog.current?.showModal(); };
  const denied = error instanceof OperationsApiError && error.status === 403;
  const exceptions = snapshot ? [
    { name: "运行租约过期", count: snapshot.runs.expired_leases, note: "当前执行可能已失去工作器，需要检查恢复记录。" },
    { name: "投递占用过期", count: snapshot.outbox.expired_claims, note: "消息投递未在占用期限内完成。" },
    { name: "等待核对的运行", count: snapshot.runs.reconciling, note: "外部操作结果待核对，不应直接重放。" },
    { name: "等待重试的运行", count: snapshot.runs.retry_wait, note: "运行处于服务端安排的重试等待。" },
    { name: "近 24 小时失败运行", count: snapshot.runs.failed_24h, note: "按运行记录统计，包含已结束的失败运行。" },
    { name: "资料解析失败", count: snapshot.ingestion.failed, note: "保存版本中的失败记录，可能包含历史版本。" },
  ].filter((item) => item.count > 0) : [];
  return <>
    <PageHeader title={TITLES[view]} subtitle={DESCRIPTIONS[view]}
      actions={<Button variant="secondary" type="button" disabled={loading} onClick={() => void load()}><Icon name="refresh" size={17} />{loading ? "检查中…" : "刷新状态"}</Button>} />
    {loading ? <div className="flex items-center gap-2 py-6 text-13 text-ink-secondary" role="status"><span className="size-[9px] rounded-pill bg-action" />正在校验权限并读取最新运行状态…</div> : null}
    {error ? <section className="rounded-control border border-line bg-paper px-6 py-12 text-center" role="alert"><Icon name={denied ? "lock" : "warning"} size={28} className="text-ink-muted" /><h2 className="mx-0 mt-4 mb-2 text-20">{denied ? "无法访问管理员控制台" : "运行状态读取失败"}</h2><p className="text-ink-secondary">{operationsErrorMessage(error)}</p><div className="mt-6 flex flex-wrap justify-center gap-3"><Button variant="secondary" onClick={() => void load()} type="button">重新检查</Button><Button asChild><Link href="/">返回个人工作区</Link></Button></div></section> : null}
    {snapshot ? <>
      <div className="mb-4 flex flex-wrap justify-between gap-3 rounded-control bg-surface-emphasis px-4 py-3 text-13 text-ink-secondary"><span className="flex items-center gap-2"><Icon name="lock" size={17} />{snapshot.identity_mode === "oidc" ? "组织账号" : "受控本机管理员"} · 当前工作区汇总</span><span role="status">检查于 {time(snapshot.checked_at)}</span></div>
      {view === "overview" || view === "exceptions" ? <Panel title={view === "overview" ? "需要关注" : "运行异常"} caption={view === "exceptions" ? "仅显示分类与数量，不包含用户任务内容或私人资料" : undefined} bodyFull>
        {exceptions.length ? <div className="grid">{exceptions.map((item) => <div className="flex items-start gap-3 border-t border-line-quiet px-5 py-4 first:border-t-0" key={item.name}><Icon name="warning" size={19} className="mt-1 flex-none text-warning" /><div><h3 className="m-0 text-14">{item.name}<span className="ml-3 text-warning tabular-nums">{item.count}</span></h3><p className="mx-0 mt-1 mb-0 text-13 text-ink-secondary">{item.note}</p></div></div>)}</div>
          : <div className="flex flex-col items-center px-5 pb-8 pt-6 text-center text-ink-secondary"><Icon name="check" size={28} className="mb-3 text-ink-muted" /><strong>当前任务统计范围内暂无异常</strong><p className="mx-0 mt-2 mb-0 max-w-[50ch] text-13">{snapshot.services.worker_heartbeat === "ready" ? "已检测到工作器；任务是否完成请查看任务记录。" : snapshot.services.worker_heartbeat === "offline" ? "尚未检测到任务工作器，请检查工作器是否已启动。" : "工作器状态检查失败，请检查消息服务后刷新。"}</p></div>}
      </Panel> : null}
      {view === "overview" || view === "services" ? <Panel title="服务" bodyFull>
        <div className="overflow-x-auto"><table className="data w-full min-w-0"><thead className="max-md:absolute max-md:size-px max-md:overflow-hidden max-md:[clip-path:inset(50%)]"><tr><th className="w-[32%] bg-surface-row px-5 py-3 text-13 text-ink-secondary" scope="col">服务</th><th className="bg-surface-row px-5 py-3 text-13 text-ink-secondary" scope="col">状态</th><th className="bg-surface-row px-5 py-3 text-13 text-ink-secondary" scope="col">最近检查</th><th className="bg-surface-row px-5 py-3 text-13 text-ink-secondary" scope="col">操作</th></tr></thead><tbody className="max-md:block">
          {SERVICES.map((service) => { const status = snapshot.services[service.key]; return <tr className="max-md:grid max-md:grid-cols-[minmax(0,1fr)_auto] max-md:gap-1 max-md:gap-x-3 max-md:border-t max-md:border-line max-md:px-5 max-md:py-4" key={service.key}>
            <td className="max-md:col-span-2 max-md:h-auto max-md:font-medium max-md:p-0 max-md:border-0">{service.title}</td><td className="max-md:col-start-1 max-md:row-start-2 max-md:h-auto max-md:p-0 max-md:border-0"><StatusLabel label={service.key === "worker_heartbeat" ? (status === "ready" ? "检测到工作器" : status === "offline" ? "未检测到工作器" : "检查失败") : status === "ready" ? "正常" : "连接失败"} tone={status === "ready" ? "green" : status === "offline" ? "amber" : "red"} /></td>
            <td className="max-md:col-start-1 max-md:row-start-3 max-md:h-auto max-md:p-0 max-md:border-0 max-md:text-left max-md:text-12 text-13 tabular-nums text-ink-secondary">{time(snapshot.checked_at)}</td><td className="max-md:col-start-2 max-md:row-start-2 max-md:row-span-2 max-md:h-auto max-md:self-center max-md:p-0 max-md:border-0"><Button variant="link" className="whitespace-nowrap max-md:min-h-(--touch-min)" type="button" aria-label={`查看${service.title}检查项`} onClick={() => showDetail({ title: service.title, body: service.body })}>查看检查项</Button></td>
          </tr>; })}
        </tbody></table></div>
      </Panel> : null}
      {view === "services" ? <>
        <Panel title="任务投递" caption="来自数据库待投递消息，不是 Redis 队列深度">
          <dl className="m-0 grid grid-cols-5 gap-5 max-md:grid-cols-2">{[["待投递总数", snapshot.outbox.pending], ["等待投递", snapshot.outbox.ready], ["正在投递", snapshot.outbox.claimed], ["占用已过期", snapshot.outbox.expired_claims], ["延后重试", snapshot.outbox.retry_wait]].map(([label, value]) => <div key={String(label)}><dt className="text-13 text-ink-secondary">{label}</dt><dd className="mt-1 mb-0 text-26 font-semibold tabular-nums">{value}</dd></div>)}</dl>
          <p className="mt-4 mb-0 text-13 text-ink-secondary">最早待投递记录：{time(snapshot.outbox.oldest_pending_at)}。消息已投递不代表任务已完成。</p>
        </Panel>
        <Panel title="任务状态" caption={`当前工作区共 ${snapshot.tasks.total} 项任务，活跃运行租约 ${snapshot.runs.active_leases} 个`}>
          {snapshot.tasks.total ? <dl className="m-0 flex flex-wrap gap-6">{Object.entries(snapshot.tasks.counts).map(([status, count]) => <div key={status} className="flex items-center gap-3"><dt><StatusLabel value={status} /></dt><dd className="m-0 tabular-nums">{count}</dd></div>)}</dl> : <p className="text-13 text-ink-secondary">当前工作区还没有任务。</p>}
        </Panel>
      </> : null}
      {view === "overview" || view === "connections" ? <Panel title="外部连接" bodyFull>
        <div className="overflow-x-auto"><table className="data w-full min-w-0"><thead className="max-md:absolute max-md:size-px max-md:overflow-hidden max-md:[clip-path:inset(50%)]"><tr><th className="w-[32%] bg-surface-row px-5 py-3 text-13 text-ink-secondary" scope="col">连接名称</th><th className="bg-surface-row px-5 py-3 text-13 text-ink-secondary" scope="col">状态</th><th className="bg-surface-row px-5 py-3 text-13 text-ink-secondary" scope="col">最近检查</th><th className="bg-surface-row px-5 py-3 text-13 text-ink-secondary" scope="col">操作</th></tr></thead><tbody className="max-md:block">
          {[{ title: "招聘平台连接", ...RECRUITMENT[snapshot.connections.recruitment] },
            { title: "学习资料检索连接", label: snapshot.connections.learning_search === "github_public_repositories" ? "GitHub 公开仓库" : "未接入", body: snapshot.connections.learning_search === "github_public_repositories" ? "这里只声明支持按岗位技术方向检索 GitHub 公开仓库，尚未执行来源连通性检查；实际可用性以学习资料页的检索结果为准。可在“设置”中启用“自动检查学习资料”，启用后系统会定期检查 GitHub 公开仓库；该选项默认关闭。暂不覆盖全网资料。" : "当前服务版本未提供公开资料检索能力。已有资料版本和引用仍会保留。" }].map((item) => <tr className="max-md:grid max-md:grid-cols-[minmax(0,1fr)_auto] max-md:gap-1 max-md:gap-x-3 max-md:border-t max-md:border-line max-md:px-5 max-md:py-4" key={item.title}><td className="max-md:col-span-2 max-md:h-auto max-md:font-medium max-md:p-0 max-md:border-0">{item.title}</td><td className="max-md:col-start-1 max-md:row-start-2 max-md:h-auto max-md:p-0 max-md:border-0"><StatusLabel label={item.label} tone="gray" /></td><td className="max-md:col-start-1 max-md:row-start-3 max-md:h-auto max-md:p-0 max-md:border-0 max-md:text-left max-md:text-12 text-13 tabular-nums text-ink-secondary">—</td><td className="max-md:col-start-2 max-md:row-start-2 max-md:row-span-2 max-md:h-auto max-md:self-center max-md:p-0 max-md:border-0"><Button variant="link" className="whitespace-nowrap max-md:min-h-(--touch-min)" type="button" aria-label={`查看${item.title}接入说明`} onClick={() => showDetail(item)}>查看接入说明</Button></td></tr>)}
        </tbody></table></div>
        {view === "connections" ? <div className="border-t border-line px-5 py-4"><h3 className="m-0 text-14">已有资料处理</h3><p className="mx-0 mt-2 mb-0 text-13 text-ink-secondary">已保存 {snapshot.ingestion.sources} 项资料、{snapshot.ingestion.versions} 个版本；正在解析 {snapshot.ingestion.indexing} 个版本。</p></div> : null}
      </Panel> : null}
    </> : null}
    <dialog ref={dialog} className="w-[min(520px,calc(100%-32px))] rounded-card border border-line bg-paper p-6 text-ink shadow-(--shadow-float) [&::backdrop]:bg-black/35" aria-labelledby="admin-inspection-title" onClose={() => setDetail(null)}>
      <div className="flex items-center justify-between gap-3"><h2 className="m-0 text-20" id="admin-inspection-title">{detail?.title}</h2><Button variant="icon" size="icon" type="button" aria-label="关闭检查说明" onClick={() => dialog.current?.close()}><Icon name="close" /></Button></div>
      <p className="mt-5 mb-6 leading-[1.8]">{detail?.body}</p><Button variant="secondary" type="button" onClick={() => dialog.current?.close()}>知道了</Button>
    </dialog>
  </>;
}
