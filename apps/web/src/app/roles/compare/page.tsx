"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import PageHeader, { Panel } from "../../../components/ui/page-header";
import { CapabilityGap } from "../../../components/ui/status";
import { EmptyState } from "../../../components/ui/states";
import { readRoles, roleLines, type RoleSnapshot } from "../../../lib/roles";

const MAX_COMPARE = 3;

export default function RolesComparePage() {
  const [roles, setRoles] = useState<RoleSnapshot[] | null>(null);
  const [selected, setSelected] = useState<string[]>([]);

  useEffect(() => {
    const saved = readRoles();
    setRoles(saved);
    setSelected(saved.slice(0, 2).map((role) => role.id));
  }, []);

  function toggle(id: string) {
    setSelected((current) => current.includes(id)
      ? current.filter((item) => item !== id)
      : current.length >= MAX_COMPARE ? current : [...current, id]);
  }

  const chosen = (roles ?? []).filter((role) => selected.includes(role.id));
  // 逐行对比只做原文行的完全一致匹配，不做语义抽取。
  const rows = Array.from(new Set(chosen.flatMap(roleLines))).slice(0, 12);

  return (
    <>
      <PageHeader
        eyebrow="目标岗位"
        title="并排比较岗位原文"
        subtitle="这里比较的是你保存下来的原文事实：名称、公司、规模与正文。原文对比不等于能力分析，能力差距需要发起一次研究。"
        actions={<Link className="btn btn-secondary" href="/roles">返回岗位列表</Link>}
      />

      {roles && !roles.length ? (
        <EmptyState title="还没有可比较的岗位">
          先保存两个岗位原文，再回来并排比较。
        </EmptyState>
      ) : null}

      {roles && roles.length ? (
        <Panel title="选择要比较的岗位" caption={`最多 ${MAX_COMPARE} 个，已选 ${chosen.length} 个`}>
          <ul className="pick-list">
            {roles.map((role) => (
              <li key={role.id}>
                <label className="checkbox-row">
                  <input
                    type="checkbox"
                    checked={selected.includes(role.id)}
                    disabled={!selected.includes(role.id) && selected.length >= MAX_COMPARE}
                    onChange={() => toggle(role.id)}
                  />
                  <span>
                    <strong>{role.title}</strong>
                    <span className="tiny muted">{role.company ?? "未填写公司"} · {role.text.length} 字</span>
                  </span>
                </label>
              </li>
            ))}
          </ul>
        </Panel>
      ) : null}

      {chosen.length ? (
        <div className="table-wrap panel">
          <table className="data matrix-table">
            <thead>
              <tr>
                <th scope="col">维度</th>
                {chosen.map((role) => (
                  <th scope="col" key={role.id}>
                    <span className="matrix-title">{role.title}</span>
                    <span className="tag">{role.company ?? "未填写公司"}</span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              <tr>
                <th scope="row">原文规模</th>
                {chosen.map((role) => <td key={role.id} className="tiny muted">{role.text.length} 字 · {role.text.split("\n").length} 行</td>)}
              </tr>
              <tr>
                <th scope="row">保存时间</th>
                {chosen.map((role) => <td key={role.id} className="tiny muted">{new Date(role.updatedAt).toLocaleString("zh-CN")}</td>)}
              </tr>
              {rows.map((line, index) => (
                <tr key={line}>
                  <th scope="row" className="matrix-label">第 {index + 1} 行</th>
                  {chosen.map((role) => {
                    const hit = roleLines(role).includes(line);
                    return (
                      <td key={role.id} className={hit ? "matrix-hit" : "matrix-miss"}>
                        {hit ? line : "未提及"}
                      </td>
                    );
                  })}
                </tr>
              ))}
              <tr>
                <th scope="row">下一步</th>
                {chosen.map((role) => (
                  <td key={role.id}><Link className="link-action" href="/research/new">针对这个岗位新建研究</Link></td>
                ))}
              </tr>
            </tbody>
          </table>
        </div>
      ) : null}

      {chosen.length >= 2 ? (
        <div className="two-col">
          {chosen.map((role) => (
            <Panel key={role.id} title={role.title} caption={role.company ?? "未填写公司"}>
              <p className="compare-body">{role.text}</p>
            </Panel>
          ))}
        </div>
      ) : null}

      <CapabilityGap>
        表格按原文行逐行做完全一致匹配，不做抽取或语义判断；能力结论需由研究执行产生并附引用。
      </CapabilityGap>
    </>
  );
}
