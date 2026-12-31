"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { fetchOperations, OperationsApiError, operationsErrorMessage, type OperationsSnapshot } from "../../lib/operations-api";
import PageHeader, { Panel } from "../ui/page-header";
import StatusLabel from "../ui/status";
import Icon from "../ui/icon";
import { Button } from "../ui/shadcn/button";
import { ErrorNotice, LoadingRegion } from "../ui/states";

export type OperationsView = "overview" | "services" | "connections" | "exceptions";
const TITLES: Record<OperationsView, string> = { overview: "运行管理", services: "服务与队列", connections: "采集连接", exceptions: "异常记录" };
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
  { key: "database", title: "数据库连接", body: "本次工作区权限查询和只读运行汇总已成功。汇总查询单条限时 2 秒；不会读取简历与经历、任务内容或报告原文。" },
] as const;
const DATA_TABLE = "w-full border-collapse text-left text-12 [&_td]:h-(--touch-min) [&_td]:py-2 [&_td]:px-3 [&_td]:border-b [&_td]:border-line-quiet [&_td]:text-ink-secondary [&_td]:align-middle [&_tbody_tr:last-child_td]:border-b-0 [&_tbody_tr:hover_td]:bg-surface-row [&_td_strong]:text-ink [&_td_strong]:font-semibold";
function time(value: string | null): string {
  return value ? new Intl.DateTimeFormat("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }).format(new Date(value)) : "—";
}
function duration(value: number): string {
  if (value < 60) return `${Math.round(value)} 秒`;
  if (value < 3600) return `${Math.round(value / 60)} 分钟`;
  return `${(value / 3600).toFixed(1)} 小时`;
}
function percentage(value: number | null): string {
  return value === null ? "—" : `${Math.round(value * 1000) / 10}%`;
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
  const exceptionsFill = view === "exceptions";
  const connectionsFill = view === "connections";
  const exceptions = snapshot ? [
    { name: "运行租约过期", count: snapshot.runs.expired_leases, note: "当前执行可能已失去工作器，需要检查恢复记录。" },
    { name: "投递占用过期", count: snapshot.outbox.expired_claims, note: "消息投递未在占用期限内完成。" },
    { name: "等待核对的运行", count: snapshot.runs.reconciling, note: "外部操作结果待核对，不应直接重放。" },
    { name: "等待重试的运行", count: snapshot.runs.retry_wait, note: "运行处于服务端安排的重试等待。" },
    { name: "近 24 小时失败运行", count: snapshot.runs.failed_24h, note: "按运行记录统计，包含已结束的失败运行。" },
    { name: "资料解析失败", count: snapshot.ingestion.failed, note: "保存版本中的失败记录，可能包含历史版本。" },
  ].filter((item) => item.count > 0) : [];
  return (
    <div className="flex w-full min-w-0 flex-1 flex-col gap-5 *:min-w-0">
      <PageHeader title={TITLES[view]}
        actions={<Button type="button" disabled={loading} onClick={() => void load()}><Icon name="refresh" size={17} />{loading ? "检查中…" : "刷新状态"}</Button>} />
      {loading ? <LoadingRegion label="正在校验权限并读取最新运行状态" detail="检查完成后显示服务、任务投递与外部连接的最新状态。" /> : null}
      {error ? <ErrorNotice title={denied ? "无法访问管理员控制台" : "运行状态读取失败"} actions={
        <>
          <Button variant="secondary" type="button" onClick={() => void load()}>重新检查</Button>
          <Button asChild><Link href="/">返回个人工作区</Link></Button>
        </>
      }>{operationsErrorMessage(error)}</ErrorNotice> : null}
      {snapshot ? <>
        <div className="flex w-full min-w-0 flex-col gap-5 *:min-w-0">
        {/* 蓝色底在本产品里表示「可以点」。这条只是说明身份与检查时间，点不动，
            用中性灰底，免得被当成一条要处理的提示。 */}
        <div className="flex flex-wrap justify-between gap-3 rounded-control bg-surface-muted px-4 py-3 text-13 text-ink-secondary"><span className="flex items-center gap-2"><Icon name="lock" size={17} />{snapshot.identity_mode === "local" ? "本机账号" : "受控本机管理员"} · 当前工作区汇总</span><span role="status">检查于 {time(snapshot.checked_at)}</span></div>
      {view === "overview" || view === "exceptions" ? (
        <Panel title={view === "overview" ? "需要关注" : "运行异常"} caption={view === "exceptions" ? "仅显示分类与数量，不包含用户任务内容或私人资料" : undefined} bodyFull
          className={exceptionsFill ? "flex flex-col" : undefined}
          bodyClassName={exceptionsFill ? "flex w-full min-w-0 flex-col" : undefined}>
          {exceptions.length ? (
            <>
              <div className={"flex w-full min-w-0" + (exceptionsFill ? " flex-col" : " grid")}>
                {exceptions.map((item) => (
                  <div key={item.name} className="flex w-full items-start gap-3 border-t border-line-quiet px-5 py-4 first:border-t-0">
                    <Icon name="warning" size={19} className="mt-1 flex-none text-warning" />
                    <div>
                      <h3 className="m-0 text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em]">{item.name}<span className="ml-3 text-warning tabular-nums">{item.count}</span></h3>
                      <p className="mx-0 mt-1 mb-0 text-13 text-ink-secondary">{item.note}</p>
                    </div>
                  </div>
                ))}
              </div>
              {exceptionsFill ? (
                <p className="m-0 shrink-0 border-t border-line-quiet pt-4 text-13 leading-(--line-prose) text-ink-muted">统计窗口 24 小时。同一运行可能同时计入“等待核对”“等待重试”与“失败运行”，各分类之间不互斥。</p>
              ) : null}
            </>
          ) : (
            <div className={"flex w-full min-w-0 flex-col items-center justify-center px-5 py-8 text-center text-ink-secondary" + (exceptionsFill ? " flex-1" : "")}>
              <Icon name="check" size={28} className="mb-3 text-ink-muted" />
              <strong>当前任务统计范围内暂无异常</strong>
              <p className="mx-0 mt-2 mb-0 max-w-[50ch] text-13">{snapshot.services.worker_heartbeat === "ready" ? "已检测到工作器；任务是否完成请查看任务记录。" : snapshot.services.worker_heartbeat === "offline" ? "尚未检测到任务工作器，请检查工作器是否已启动。" : "工作器状态检查失败，请检查消息服务后刷新。"}</p>
            </div>
          )}
        </Panel>
      ) : null}
      {view === "exceptions" ? (
        <Panel title="统计口径" caption="异常分类按以下运行规模统计，数字来自当前工作区汇总" bodyFull>
          <dl className="m-0 grid w-full grid-cols-4 gap-5 max-md:grid-cols-2">
            {[["活跃租约", snapshot.runs.active_leases], ["待投递消息", snapshot.outbox.pending], ["正在解析版本", snapshot.ingestion.indexing], ["资料版本", snapshot.ingestion.versions]].map(([label, value]) => (
              <div key={label} className="min-w-0">
                <dt className="text-13 text-ink-secondary">{label}</dt>
                <dd className="mt-1 mb-0 text-26 font-semibold tabular-nums">{value}</dd>
              </div>
            ))}
          </dl>
          <p className="m-0 mt-5 max-w-[62ch] text-13 leading-(--line-prose) text-ink-secondary">这些数字是异常分类的分母：租约与投递按当前运行汇总，资料按已保存版本统计，不含用户任务内容或私人资料。</p>
        </Panel>
      ) : null}
      {view === "overview" || view === "services" ? <Panel title="服务" bodyFull>
        <div className="overflow-x-auto"><table className={DATA_TABLE + " w-full min-w-0"}><thead className="max-md:absolute max-md:size-px max-md:overflow-hidden max-md:[clip-path:inset(50%)]"><tr><th className="w-[32%] bg-surface-row px-5 py-3 text-13 text-ink-secondary" scope="col">服务</th><th className="bg-surface-row px-5 py-3 text-13 text-ink-secondary" scope="col">状态</th><th className="bg-surface-row px-5 py-3 text-13 text-ink-secondary" scope="col">最近检查</th><th className="bg-surface-row px-5 py-3 text-13 text-ink-secondary" scope="col">操作</th></tr></thead><tbody className="max-md:block">
          {SERVICES.map((service) => { const status = snapshot.services[service.key]; return <tr className="max-md:grid max-md:grid-cols-[minmax(0,1fr)_auto] max-md:gap-1 max-md:gap-x-3 max-md:border-t max-md:border-line max-md:px-5 max-md:py-4" key={service.key}>
            <td className="max-md:col-span-2 max-md:h-auto max-md:font-medium max-md:p-0 max-md:border-0">{service.title}</td><td className="max-md:col-start-1 max-md:row-start-2 max-md:h-auto max-md:p-0 max-md:border-0"><StatusLabel label={service.key === "worker_heartbeat" ? (status === "ready" ? "检测到工作器" : status === "offline" ? "未检测到工作器" : "检查失败") : status === "ready" ? "正常" : "连接失败"} tone={status === "ready" ? "green" : status === "offline" ? "amber" : "red"} /></td>
            <td className="max-md:col-start-1 max-md:row-start-3 max-md:h-auto max-md:p-0 max-md:border-0 max-md:text-left max-md:text-12 text-13 tabular-nums text-ink-secondary">{time(snapshot.checked_at)}</td><td className="max-md:col-start-2 max-md:row-start-2 max-md:row-span-2 max-md:h-auto max-md:self-center max-md:p-0 max-md:border-0"><Button variant="link" className="whitespace-nowrap max-md:min-h-(--touch-min)" type="button" aria-label={`查看${service.title}检查项`} onClick={() => showDetail({ title: service.title, body: service.body })}>查看检查项</Button></td>
          </tr>; })}
        </tbody></table></div>
      </Panel> : null}
      {view === "services" ? (
        <Panel title="任务与投递" caption="来自数据库待投递消息，不是 Redis 队列深度" bodyFull bodyClassName="flex w-full min-w-0 flex-1 flex-col" className="flex flex-1 flex-col">
          <dl className="m-0 grid w-full grid-cols-5 gap-5 max-md:grid-cols-2">{[["待投递总数", snapshot.outbox.pending], ["等待投递", snapshot.outbox.ready], ["正在投递", snapshot.outbox.claimed], ["占用已过期", snapshot.outbox.expired_claims], ["延后重试", snapshot.outbox.retry_wait]].map(([label, value]) => <div key={String(label)}><dt className="text-13 text-ink-secondary">{label}</dt><dd className="mt-1 mb-0 text-26 font-semibold tabular-nums">{value}</dd></div>)}</dl>
          <dl className="m-0 mt-5 flex w-full min-w-0 flex-1 flex-wrap items-center gap-x-8 gap-y-3 border-t border-line-quiet pt-4">
            <div className="flex flex-none items-center gap-2"><dt className="text-13 text-ink-secondary">任务状态</dt><dd className="m-0 tabular-nums">活跃租约 {snapshot.runs.active_leases} 个</dd></div>
            {snapshot.tasks.total ? Object.entries(snapshot.tasks.counts).map(([status, count]) => <div key={status} className="flex items-center gap-3"><dt><StatusLabel value={status} /></dt><dd className="m-0 tabular-nums">{count}</dd></div>) : <div className="flex items-center gap-2"><dt className="text-13 text-ink-secondary">当前工作区</dt><dd className="m-0">还没有任务</dd></div>}
          </dl>
          <p className="m-0 mt-4 max-w-[62ch] text-13 text-ink-secondary">最早待投递记录：{time(snapshot.outbox.oldest_pending_at)}。消息已投递不代表任务已完成。</p>
        </Panel>
      ) : null}
      {view === "services" ? (
        <Panel title="恢复与模型调用" bodyFull>
          <dl className="m-0 grid w-full grid-cols-3 gap-5 max-md:grid-cols-2">
            {[
              ["最老待投递等待", duration(snapshot.outbox.oldest_pending_wait_seconds)],
              ["研究投递队列", `${(snapshot.queues["research:research.run"]?.pending ?? 0) + (snapshot.queues["research:research.run.delivery"]?.pending ?? 0)} 个 · ${duration(Math.max(snapshot.queues["research:research.run"]?.oldest_wait_seconds ?? 0, snapshot.queues["research:research.run.delivery"]?.oldest_wait_seconds ?? 0))}`],
              ["岗位发现队列", `${snapshot.queues.job_discovery.pending} 个 · ${duration(snapshot.queues.job_discovery.oldest_wait_seconds)}`],
              ["资料刷新队列", `${snapshot.queues.learning_refresh.pending} 个 · ${duration(snapshot.queues.learning_refresh.oldest_wait_seconds)}`],
              ["取消请求", `${snapshot.controls.cancel_pending} 个 · ${duration(snapshot.controls.cancel_oldest_wait_seconds)}`],
              ["暂停请求", `${snapshot.controls.pause_pending} 个 · ${duration(snapshot.controls.pause_oldest_wait_seconds)}`],
              ["结果核对", `${snapshot.reconciling.count} 个 · ${duration(snapshot.reconciling.oldest_age_seconds)}`],
              ["模型调用成功率", percentage(snapshot.model_calls.success_rate)],
              ["模型平均耗时", duration(snapshot.model_calls.average_seconds)],
              ["研报生成率", percentage(snapshot.reports.generation_rate)],
              ["最近 24 小时研报", `${snapshot.reports.generated}/${snapshot.reports.eligible}`],
              ["数据库迁移", snapshot.migration.consistent ? "一致" : "不一致"],
            ].map(([label, value]) => (
              <div key={label} className="min-w-0">
                <dt className="text-13 text-ink-secondary">{label}</dt>
                <dd className="mt-1 mb-0 text-18 font-semibold tabular-nums">{value}</dd>
              </div>
            ))}
          </dl>
        </Panel>
      ) : null}
      {view === "overview" || view === "connections" ? <Panel title="外部连接" bodyFull
        className={connectionsFill ? "flex flex-col" : undefined}
        bodyClassName={connectionsFill ? "flex w-full min-w-0 flex-col" : undefined}>
        <div className="overflow-x-auto"><table className={DATA_TABLE + " w-full min-w-0"}><thead className="max-md:absolute max-md:size-px max-md:overflow-hidden max-md:[clip-path:inset(50%)]"><tr><th className="w-[32%] bg-surface-row px-5 py-3 text-13 text-ink-secondary" scope="col">连接名称</th><th className="bg-surface-row px-5 py-3 text-13 text-ink-secondary" scope="col">状态</th><th className="bg-surface-row px-5 py-3 text-13 text-ink-secondary" scope="col">最近检查</th><th className="bg-surface-row px-5 py-3 text-13 text-ink-secondary" scope="col">操作</th></tr></thead><tbody className="max-md:block">
          {[{ title: "招聘平台连接", ...RECRUITMENT[snapshot.connections.recruitment] },
            { title: "资料检索连接", label: snapshot.connections.learning_search === "github_public_repositories" ? "GitHub 公开仓库" : "未接入", body: snapshot.connections.learning_search === "github_public_repositories" ? "这里只声明支持按岗位技术方向检索 GitHub 公开仓库，尚未执行来源连通性检查；实际可用性以资料库页的检索结果为准。可在“设置”中启用“自动检查资料”，启用后系统会定期检查 GitHub 公开仓库；该选项默认关闭。暂不覆盖全网资料。" : "当前服务版本未提供公开资料检索能力。已有资料版本和引用仍会保留。" }].map((item) => <tr className="max-md:grid max-md:grid-cols-[minmax(0,1fr)_auto] max-md:gap-1 max-md:gap-x-3 max-md:border-t max-md:border-line max-md:px-5 max-md:py-4" key={item.title}><td className="max-md:col-span-2 max-md:h-auto max-md:font-medium max-md:p-0 max-md:border-0">{item.title}</td><td className="max-md:col-start-1 max-md:row-start-2 max-md:h-auto max-md:p-0 max-md:border-0"><StatusLabel label={item.label} tone="gray" /></td><td className="max-md:col-start-1 max-md:row-start-3 max-md:h-auto max-md:p-0 max-md:border-0 max-md:text-left max-md:text-12 text-13 tabular-nums text-ink-secondary">—</td><td className="max-md:col-start-2 max-md:row-start-2 max-md:row-span-2 max-md:h-auto max-md:self-center max-md:p-0 max-md:border-0"><Button variant="link" className="whitespace-nowrap max-md:min-h-(--touch-min)" type="button" aria-label={`查看${item.title}接入说明`} onClick={() => showDetail(item)}>查看接入说明</Button></td></tr>)}
        </tbody></table></div>
        {connectionsFill ? (
          <p className="m-0 shrink-0 border-t border-line-quiet pt-4 text-13 leading-(--line-prose) text-ink-muted">连接状态是本次只读检查的结果，不执行实际采集；服务端上报检查时间后，“最近检查”列会显示对应时间。</p>
        ) : null}
      </Panel> : null}
      {view === "connections" ? (
        <Panel title="已有资料处理" caption="已保存资料与版本按当前工作区统计" bodyFull>
          <dl className="m-0 grid w-full grid-cols-4 gap-5 max-md:grid-cols-2">
            {[["资料来源", snapshot.ingestion.sources], ["已保存版本", snapshot.ingestion.versions], ["正在解析", snapshot.ingestion.indexing], ["解析失败", snapshot.ingestion.failed]].map(([label, value]) => (
              <div key={label} className="min-w-0">
                <dt className="text-13 text-ink-secondary">{label}</dt>
                <dd className="mt-1 mb-0 text-26 font-semibold tabular-nums">{value}</dd>
              </div>
            ))}
          </dl>
          <p className="m-0 mt-5 max-w-[62ch] text-13 leading-(--line-prose) text-ink-secondary">资料按版本保存与解析。解析失败计入“运行异常”中的资料解析失败分类，不重放已保存的原始版本。</p>
        </Panel>
      ) : null}
      </div>
    </> : null}
    <dialog ref={dialog} className="w-[min(520px,calc(100%-32px))] max-h-[calc(100dvh-32px)] m-auto overflow-y-auto rounded-card border border-line bg-paper p-6 text-ink shadow-(--shadow-float) [&::backdrop]:bg-black/35" aria-labelledby="admin-inspection-title" onClose={() => setDetail(null)}>
      <div className="flex items-center justify-between gap-3"><h2 className="m-0 text-20 font-(--weight-section) leading-[1.3] tracking-[-0.015em]" id="admin-inspection-title">{detail?.title}</h2><Button variant="icon" size="icon" type="button" aria-label="关闭检查说明" onClick={() => dialog.current?.close()}><Icon name="close" /></Button></div>
      <p className="mt-5 mb-6 leading-[1.8]">{detail?.body}</p><Button variant="secondary" type="button" onClick={() => dialog.current?.close()}>知道了</Button>
    </dialog>
    </div>
  );
}
