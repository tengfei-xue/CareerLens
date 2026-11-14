"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import PageHeader, { Panel } from "../../../components/ui/page-header";
import Icon from "../../../components/ui/icon";
import StatusLabel, { CapabilityGap } from "../../../components/ui/status";
import { EmptyState } from "../../../components/ui/states";
import { FilterSelect, SearchInput, Toolbar, ToolbarSpacer } from "../../../components/ui/toolbar";
import { rowGoal, rowLink, rowStatusValue, useTrackedTasks, type TrackedRow } from "../../../components/research/use-tracked-tasks";
import RecoveryForm from "../../recovery-form";
import { forgetTask, type LedgerEntry } from "../../../lib/task-ledger";

const STATUS_FILTERS = [
  { value: "all", label: "全部状态" },
  { value: "active", label: "进行中" },
  { value: "waiting", label: "等待你处理" },
  { value: "report", label: "有报告" },
  { value: "closed", label: "失败或已结束" },
];

function bucket(value: string | null): string {
  if (!value) return "closed";
  if (["queued", "running", "retry_wait"].includes(value)) return "active";
  if (value === "waiting_user" || value === "pending_confirmation") return "waiting";
  if (value === "succeeded" || value === "partial") return "report";
  return "closed";
}

function rowActions(row: TrackedRow) {
  const value = rowStatusValue(row);
  return (
    <>
      <Link className="link-action" href={rowLink(row)}>{value === "succeeded" || value === "partial" ? "报告" : "打开"}</Link>
      <Link className="link-action" href={`/research/${row.entry.taskId}/recovery`}>恢复</Link>
      <button
        className="link-action is-danger"
        type="button"
        onClick={() => forgetTask(row.entry.taskId)}
        aria-label={`从本机记录中移除 ${rowGoal(row)}`}
      >
        移除
      </button>
    </>
  );
}

export default function HistoryPage() {
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("all");
  const { rows, loading, reload } = useTrackedTasks(40);

  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return rows.filter((row) => {
      if (needle && !(`${rowGoal(row)} ${row.entry.taskId}`.toLowerCase().includes(needle))) return false;
      if (status === "all") return true;
      return bucket(rowStatusValue(row)) === status;
    });
  }, [query, rows, status]);

  return (
    <>
      <PageHeader
        eyebrow="研究历史"
        title="本浏览器记录的研究"
        subtitle="服务端目前没有任务列表接口。下表只包含这个浏览器打开过或创建过的任务，状态每次都向服务端重新读取，不是完整的持久历史。"
        actions={<Link className="btn btn-primary" href="/research/new"><Icon name="plus" size={14} />新建研究</Link>}
      />

      <Toolbar>
        <SearchInput value={query} onChange={setQuery} placeholder="搜索研究目标或任务 ID" label="搜索研究历史" />
        <FilterSelect label="按状态筛选" value={status} onChange={setStatus} options={STATUS_FILTERS} />
        <ToolbarSpacer />
        <span className="tiny muted">{loading ? "正在向服务端读取状态…" : `${visible.length} / ${rows.length} 条本机记录`}</span>
        <button className="btn btn-secondary btn-sm" type="button" onClick={() => void reload()}>
          <Icon name="refresh" size={14} />刷新状态
        </button>
      </Toolbar>

      <Panel>
        {!rows.length && !loading ? (
          <EmptyState title="还没有本机记录">
            新建或打开一项研究后，它会自动出现在这里。也可以直接用任务 ID 打开。
          </EmptyState>
        ) : null}
        {rows.length && !visible.length ? (
          <p className="panel-empty">没有符合当前筛选的记录。清空搜索或切换状态后再看。</p>
        ) : null}
        {visible.length ? (
          <div className="table-wrap">
            <table className="data">
              <thead>
                <tr>
                  <th scope="col">研究目标</th>
                  <th scope="col">服务端状态</th>
                  <th scope="col">类型</th>
                  <th scope="col">最近打开</th>
                  <th scope="col" className="cell-actions">操作</th>
                </tr>
              </thead>
              <tbody>
                {visible.map((row) => {
                  const value = rowStatusValue(row);
                  return (
                    <tr key={row.entry.taskId}>
                      <td>
                        <span className="row-title">{rowGoal(row)}</span>
                        <span className="row-sub mono">{row.entry.taskId}</span>
                      </td>
                      <td>
                        {value ? <StatusLabel value={value} /> : <span className="tiny muted">{row.message ?? "读取中"}</span>}
                      </td>
                      <td><span className="tag">{row.entry.kind === "plan" ? "计划" : "任务"}</span></td>
                      <td className="tiny muted nowrap">{new Date(row.entry.lastOpenedAt).toLocaleString("zh-CN")}</td>
                      <td className="cell-actions">{rowActions(row)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : null}
      </Panel>

      <CapabilityGap>
        完整持久历史、分页、按日期/岗位筛选、不可变运行版本列表都需要后端列表接口。当前页面不会用示例数据填充缺失的历史。
      </CapabilityGap>

      <Panel title="按任务 ID 打开" caption="只读取任务，不会创建或改写任何内容">
        <RecoveryForm />
      </Panel>
    </>
  );
}
