"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import PageHeader, { Panel } from "../../components/ui/page-header";
import { CapabilityGap } from "../../components/ui/status";
import StatusLabel from "../../components/ui/status";
import { ConfirmDialog } from "../../components/ui/overlays";
import { clearProfileDrafts, readProfileDrafts } from "../../lib/profile-draft";
import { clearPreparation, readPreparation } from "../../lib/preparation";
import { clearRoles, readRoles } from "../../lib/roles";
import { clearLedger, readLedger } from "../../lib/task-ledger";
import { clearSessionProfilePlanId, clearSessionTaskId } from "../../lib/task-session";
import { fetchMemory } from "../../lib/memory-api";

type Counts = { tasks: number; facts: number; roles: number; preparation: number };
type Health = "unknown" | "ready" | "down";
type Memory = "unknown" | "ready" | "disabled";

export default function SettingsPage() {
  const [counts, setCounts] = useState<Counts | null>(null);
  const [health, setHealth] = useState<Health>("unknown");
  const [memory, setMemory] = useState<Memory>("unknown");
  const [notice, setNotice] = useState<string | null>(null);
  const [confirmClear, setConfirmClear] = useState(false);

  const recount = useCallback(() => {
    setCounts({
      tasks: readLedger().length,
      facts: readProfileDrafts().length,
      roles: readRoles().length,
      preparation: readPreparation().length,
    });
  }, []);

  useEffect(() => {
    recount();
    void (async () => {
      try {
        const response = await fetch("/api/health", { cache: "no-store", signal: AbortSignal.timeout(6000) });
        setHealth(response.ok ? "ready" : "down");
      } catch {
        setHealth("down");
      }
    })();
    void (async () => {
      try {
        await fetchMemory(0);
        setMemory("ready");
      } catch {
        setMemory("disabled");
      }
    })();
  }, [recount]);

  function clearOne(kind: keyof Counts) {
    if (kind === "tasks") {
      clearLedger();
      clearSessionTaskId();
      clearSessionProfilePlanId();
    } else if (kind === "facts") clearProfileDrafts();
    else if (kind === "roles") clearRoles();
    else clearPreparation();
    recount();
    setNotice("已清除本浏览器对应的数据。服务端已有的研究不受影响。");
  }

  function clearAll() {
    clearLedger();
    clearProfileDrafts();
    clearRoles();
    clearPreparation();
    clearSessionTaskId();
    clearSessionProfilePlanId();
    recount();
    setConfirmClear(false);
    setNotice("已清除全部本浏览器数据。服务端已有的研究、计划和报告仍然保留。");
  }

  return (
    <>
      <PageHeader
        eyebrow="设置与隐私"
        title="工作区设置"
        subtitle="这一页只管理本浏览器的数据与服务状态。账号、订阅与通知在本版本不存在，因此这里没有相应的开关。"
      />

      {notice ? <p className="notice" role="status">{notice}</p> : null}

      <div className="two-col">
        <div>
          <Panel title="本浏览器数据" caption="只存在本机，可随时清除">
            {counts ? (
              <div className="table-wrap">
                <table className="data">
                  <thead>
                    <tr><th scope="col">数据</th><th scope="col">条数</th><th scope="col">用途</th><th scope="col" className="cell-actions">操作</th></tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td><span className="row-title">任务记录</span><span className="row-sub">任务 ID 与最近打开时间</span></td>
                      <td className="tiny muted nowrap">{counts.tasks}</td>
                      <td className="tiny muted">用于总览与研究历史的列表</td>
                      <td className="cell-actions"><button className="link-action is-danger" type="button" onClick={() => clearOne("tasks")}>清除</button></td>
                    </tr>
                    <tr>
                      <td><span className="row-title">背景草稿</span><span className="row-sub">你自己写的背景事实</span></td>
                      <td className="tiny muted nowrap">{counts.facts}</td>
                      <td className="tiny muted">带入新建研究</td>
                      <td className="cell-actions"><button className="link-action is-danger" type="button" onClick={() => clearOne("facts")}>清除</button></td>
                    </tr>
                    <tr>
                      <td><span className="row-title">岗位原文</span><span className="row-sub">保存的岗位描述</span></td>
                      <td className="tiny muted nowrap">{counts.roles}</td>
                      <td className="tiny muted">复用与比较</td>
                      <td className="cell-actions"><button className="link-action is-danger" type="button" onClick={() => clearOne("roles")}>清除</button></td>
                    </tr>
                    <tr>
                      <td><span className="row-title">准备清单</span><span className="row-sub">自己写的下一步动作</span></td>
                      <td className="tiny muted nowrap">{counts.preparation}</td>
                      <td className="tiny muted">准备页展示</td>
                      <td className="cell-actions"><button className="link-action is-danger" type="button" onClick={() => clearOne("preparation")}>清除</button></td>
                    </tr>
                  </tbody>
                </table>
              </div>
            ) : null}
            <div className="row submit-bar-inline">
              <button className="btn btn-danger" type="button" onClick={() => setConfirmClear(true)}>清除全部本浏览器数据</button>
            </div>
          </Panel>

          <Panel title="身份与访问" caption="当前版本没有账号系统">
            <dl className="meta-grid">
              <div><dt>身份</dt><dd>本机用户（单一身份，无登录）</dd></div>
              <div><dt>研究服务</dt><dd className="mono">http://127.0.0.1:8000</dd></div>
              <div><dt>写入保护</dt><dd>服务端要求同源来源头；跨站写入会被拒绝</dd></div>
              <div><dt>多账号</dt><dd>未接入</dd></div>
            </dl>
            <CapabilityGap>
              没有登录、角色或权限接口。任何人都不能通过前端获得额外权限，也没有审计日志页面。
            </CapabilityGap>
          </Panel>

          <Panel title="能力状态" caption="按当前运行时探测">
            <div className="table-wrap">
              <table className="data">
                <thead>
                  <tr><th scope="col">能力</th><th scope="col">状态</th><th scope="col">说明</th></tr>
                </thead>
                <tbody>
                  <tr>
                    <td><span className="row-title">研究服务</span></td>
                    <td><StatusLabel label={health === "ready" ? "可用" : health === "down" ? "不可用" : "检查中"} tone={health === "ready" ? "green" : health === "down" ? "red" : "gray"} /></td>
                    <td className="tiny muted">本页加载时探测 /api/health</td>
                  </tr>
                  <tr>
                    <td><span className="row-title">长期记忆</span></td>
                    <td><StatusLabel label={memory === "ready" ? "可用" : memory === "disabled" ? "未接入" : "检查中"} tone={memory === "ready" ? "green" : memory === "disabled" ? "gray" : "gray"} /></td>
                    <td className="tiny muted">本运行时未启用记忆接口，记忆页会如实显示</td>
                  </tr>
                  <tr>
                    <td><span className="row-title">暂停 / 取消任务</span></td>
                    <td><StatusLabel label="未接入" tone="gray" /></td>
                    <td className="tiny muted">服务端没有对应写接口</td>
                  </tr>
                  <tr>
                    <td><span className="row-title">费用估算</span></td>
                    <td><StatusLabel label="未接入" tone="gray" /></td>
                    <td className="tiny muted">计划与进展页显示“未接入估算”</td>
                  </tr>
                  <tr>
                    <td><span className="row-title">PDF 导出</span></td>
                    <td><StatusLabel label="未接入" tone="gray" /></td>
                    <td className="tiny muted">报告可导出 Markdown 或浏览器打印</td>
                  </tr>
                  <tr>
                    <td><span className="row-title">通知与提醒</span></td>
                    <td><StatusLabel label="未接入" tone="gray" /></td>
                    <td className="tiny muted">没有邮件、日历或推送接口</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </Panel>
        </div>

        <aside className="reader-rail">
          <Panel title="隐私边界" caption="当前实现">
            <ul className="rule-list">
              <li><span className="tag tag-strong">本机</span>本页列出的四类数据只写入浏览器本地存储。</li>
              <li><span className="tag tag-strong">提交</span>只有你在新建研究里提交的内容才会发送到研究服务。</li>
              <li><span className="tag tag-strong">清除</span>清除本机数据不会删除服务端已有的任务与报告。</li>
            </ul>
          </Panel>
          <Panel title="相关页面" caption="只读诊断">
            <ul className="quick-list">
              <li><Link href="/admin/operations"><strong>运维诊断</strong><span>服务状态、端点与任务分布。</span></Link></li>
              <li><Link href="/profile"><strong>个人背景</strong><span>管理本机背景事实。</span></Link></li>
              <li><Link href="/preparation"><strong>准备工作</strong><span>下一步与准备清单。</span></Link></li>
            </ul>
          </Panel>
        </aside>
      </div>

      <ConfirmDialog
        open={confirmClear}
        title="清除全部本浏览器数据？"
        confirmLabel="清除全部"
        danger
        onClose={() => setConfirmClear(false)}
        onConfirm={clearAll}
      >
        <p>将删除任务记录、背景草稿、岗位原文与准备清单。服务端已有的研究、计划和报告不会被删除，但本浏览器将不再记录它们的入口。</p>
      </ConfirmDialog>
    </>
  );
}
