"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import PageHeader, { Panel } from "../../../components/ui/page-header";
import StatusLabel, { CapabilityGap } from "../../../components/ui/status";
import { ErrorNotice } from "../../../components/ui/states";
import { fetchResearchStatus, type ResearchStatus } from "../../../lib/research-api";
import { readLedger } from "../../../lib/task-ledger";

type Health = { status: "ready" | "unavailable"; code?: string; service?: string; api?: string };

// The endpoints this frontend actually calls. Nothing here is a guess about the backend.
const ENDPOINTS: Array<{ method: string; path: string; use: string }> = [
  { method: "GET", path: "/health/ready", use: "服务就绪检查（经 /api/health 代理）" },
  { method: "POST", path: "/v1/research-plans", use: "创建研究计划（需人工确认后才执行）" },
  { method: "GET", path: "/v1/research-tasks/{id}", use: "读取任务状态" },
  { method: "GET", path: "/v1/research-tasks/{id}/plan", use: "读取计划快照与版本" },
  { method: "POST", path: "/v1/research-tasks/{id}/plan/revisions", use: "提交计划修订" },
  { method: "POST", path: "/v1/research-tasks/{id}/plan/decisions", use: "确认或拒绝计划" },
  { method: "GET", path: "/v1/research-tasks/{id}/report", use: "读取报告与引用" },
  { method: "GET", path: "/v1/research-tasks/{id}/model-plan", use: "读取 v2 模型处理计划" },
  { method: "POST", path: "/v1/research-tasks", use: "直接排队创建任务（高级路径）" },
];

export default function OperationsPage() {
  const [health, setHealth] = useState<Health | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [rows, setRows] = useState<Array<{ entry: ReturnType<typeof readLedger>[number]; status: ResearchStatus | null }> | null>(null);

  const load = useCallback(async () => {
    setHealth(null);
    setError(null);
    try {
      const response = await fetch("/api/health", { cache: "no-store", signal: AbortSignal.timeout(6000) });
      setHealth(await response.json() as Health);
    } catch {
      setError("健康检查请求失败：研究服务可能未启动。");
    }
    const entries = readLedger().slice(0, 12);
    const results = await Promise.allSettled(entries.map((entry) => fetchResearchStatus(entry.taskId)));
    setRows(entries.map((entry, index) => {
      const result = results[index]!;
      return { entry, status: result.status === "fulfilled" ? result.value : null };
    }));
  }, []);

  useEffect(() => { void load(); }, [load]);

  const distribution = new Map<string, number>();
  for (const row of rows ?? []) {
    const key = row.status?.status ?? "unreadable";
    distribution.set(key, (distribution.get(key) ?? 0) + 1);
  }

  return (
    <>
      <PageHeader
        eyebrow="运维诊断"
        title="只读运维视图"
        subtitle="这里显示本机工作区实际能观察到的内容：服务就绪状态、前端会调用的端点、本浏览器记录里任务的状态分布。页面不提供队列管理、重放或权限操作。"
        actions={<button className="btn btn-secondary" type="button" onClick={() => void load()}>重新检查</button>}
      />

      {error ? <ErrorNotice title="健康检查失败">{error}</ErrorNotice> : null}

      <div className="two-col">
        <div>
          <Panel title="服务状态" caption="来自 /api/health 代理">
            <dl className="meta-grid">
              <div><dt>状态</dt><dd>{health ? (health.status === "ready" ? "就绪" : "不可用") : "检查中"}</dd></div>
              <div><dt>前端服务</dt><dd>{health?.service ?? "未返回"}</dd></div>
              <div><dt>研究服务</dt><dd>{health?.api ?? "未返回"}</dd></div>
              <div><dt>错误码</dt><dd>{health?.code ?? "无"}</dd></div>
              <div><dt>上游地址</dt><dd className="mono">http://127.0.0.1:8000</dd></div>
            </dl>
          </Panel>

          <Panel title="本浏览器任务状态分布" caption={`读取了 ${rows?.length ?? 0} 条本机记录`}>
            {rows && !rows.length ? <p className="panel-empty">本浏览器还没有记录任何任务。</p> : null}
            {rows && rows.length ? (
              <div className="table-wrap">
                <table className="data">
                  <thead><tr><th scope="col">状态</th><th scope="col">任务数</th></tr></thead>
                  <tbody>
                    {[...distribution.entries()].map(([value, count]) => (
                      <tr key={value}>
                        <td>
                          {value === "unreadable"
                            ? <StatusLabel label="读取失败" tone="red" />
                            : <StatusLabel value={value} />}
                        </td>
                        <td className="tiny muted nowrap">{count}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null}
            <CapabilityGap>
              后端没有任务列表、队列或 worker 指标接口（GET /v1/research-tasks 返回 405）。因此这里只能对已知任务逐个读取状态，不能给出全局队列视图。
            </CapabilityGap>
          </Panel>

          <Panel title="前端会调用的端点" caption="来自前端代码，不是后端自省">
            <div className="table-wrap">
              <table className="data">
                <thead><tr><th scope="col">方法</th><th scope="col">路径</th><th scope="col">用途</th></tr></thead>
                <tbody>
                  {ENDPOINTS.map((endpoint) => (
                    <tr key={`${endpoint.method}-${endpoint.path}`}>
                      <td className="tiny muted nowrap">{endpoint.method}</td>
                      <td className="mono endpoint-path">{endpoint.path}</td>
                      <td className="tiny muted">{endpoint.use}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>
        </div>

        <aside className="reader-rail">
          <Panel title="本页不做的事" caption="明确边界">
            <ul className="rule-list">
              <li><span className="tag tag-strong">不重放</span>页面上没有重新投递或强制重试的入口。</li>
              <li><span className="tag tag-strong">不修改</span>所有请求都是只读 GET，不会写入服务端。</li>
              <li><span className="tag tag-strong">不推断</span>没有数据时显示“未返回”，不做估测。</li>
            </ul>
          </Panel>
          <Panel title="已知未接入" caption="需要后端契约">
            <ul className="rule-list">
              <li>任务事件流与运行日志</li>
              <li>暂停、取消与人工接管</li>
              <li>成本与配额台账</li>
              <li>账号、角色和审计日志</li>
            </ul>
            <Link className="link-action" href="/settings">回到设置与隐私</Link>
          </Panel>
        </aside>
      </div>
    </>
  );
}
