"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import PageHeader, { Panel } from "../../components/ui/page-header";
import Icon from "../../components/ui/icon";
import { CapabilityGap } from "../../components/ui/status";
import SideDrawer, { ConfirmDialog } from "../../components/ui/overlays";
import { TextAreaField, TextField } from "../../components/ui/form";
import { EmptyState } from "../../components/ui/states";
import { deleteRole, readRoles, saveRole, stageRoleForResearch, type RoleSnapshot } from "../../lib/roles";

type Draft = { id: string | null; title: string; company: string; text: string };

const EMPTY: Draft = { id: null, title: "", company: "", text: "" };

export default function RolesPage() {
  const router = useRouter();
  const [roles, setRoles] = useState<RoleSnapshot[] | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<RoleSnapshot | null>(null);

  useEffect(() => { setRoles(readRoles()); }, []);

  function save() {
    if (!draft) return;
    if (!draft.title.trim() || !draft.text.trim()) {
      setError("岗位名称和岗位原文都需要填写。");
      return;
    }
    setRoles(saveRole({
      id: draft.id ?? undefined,
      title: draft.title,
      company: draft.company || null,
      text: draft.text,
    }));
    setDraft(null);
    setError(null);
  }

  return (
    <>
      <PageHeader
        eyebrow="目标岗位"
        title="本机保存的岗位原文"
        subtitle="把一个岗位的完整描述保存下来，下次就能直接带进新建研究。岗位原文只留在本浏览器，除非你在研究里主动提交。"
        actions={
          <>
            <Link className="btn btn-secondary" href="/roles/compare">比较岗位</Link>
            <button className="btn btn-primary" type="button" onClick={() => { setDraft({ ...EMPTY }); setError(null); }}>
              <Icon name="plus" size={14} />保存一个岗位
            </button>
          </>
        }
      />

      {roles && !roles.length ? (
        <EmptyState title="还没有保存的岗位">
          粘贴一份岗位描述，保存后会出现在这里。研究一次只能针对一个岗位，比较页可以并排看原文。
        </EmptyState>
      ) : null}

      {roles && roles.length ? (
        <div className="table-wrap panel">
          <table className="data">
            <thead>
              <tr><th scope="col">岗位</th><th scope="col">原文规模</th><th scope="col">保存时间</th><th scope="col" className="cell-actions">操作</th></tr>
            </thead>
            <tbody>
              {roles.map((role) => (
                <tr key={role.id}>
                  <td>
                    <span className="row-title">{role.title}</span>
                    <span className="row-sub">{role.company ?? "未填写公司"} · {role.text.slice(0, 46)}{role.text.length > 46 ? "…" : ""}</span>
                  </td>
                  <td className="tiny muted nowrap">{role.text.length} 字 · {role.text.split("\n").length} 行</td>
                  <td className="tiny muted nowrap">{new Date(role.updatedAt).toLocaleString("zh-CN")}</td>
                  <td className="cell-actions">
                    <button
                      className="link-action"
                      type="button"
                      onClick={() => {
                        stageRoleForResearch(role);
                        router.push("/research/new");
                      }}
                    >
                      用它新建研究
                    </button>
                    <button
                      className="link-action"
                      type="button"
                      onClick={() => { setDraft({ id: role.id, title: role.title, company: role.company ?? "", text: role.text }); setError(null); }}
                    >
                      编辑
                    </button>
                    <button className="link-action is-danger" type="button" onClick={() => setPendingDelete(role)}>删除</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

      <div className="two-col">
        <Panel title="岗位原文怎么保存" caption="与研究输入的字段一致">
          <ul className="rule-list">
            <li><span className="tag tag-strong">完整</span>粘贴完整岗位描述，包括职责与要求，而不是只写岗位名。</li>
            <li><span className="tag tag-strong">原样</span>不要改写或删减；研究只会把它当作待研究材料。</li>
            <li><span className="tag tag-strong">一个</span>一项研究只针对一个岗位，避免结论混在一起。</li>
          </ul>
        </Panel>
        <Panel title="与研究的关系" caption="保存不等于提交">
          <ul className="rule-list">
            <li><span className="tag tag-strong">带入</span>在列表里点「用它新建研究」，原文会填进新建表单。</li>
            <li><span className="tag tag-strong">不自动</span>保存岗位不会自动发起研究，也不会创建任务。</li>
            <li><span className="tag tag-strong">可比较</span>比较页只并排呈现原文，不做语义分析。</li>
          </ul>
        </Panel>
      </div>

      <CapabilityGap>
        后端没有岗位库接口：这些岗位只存在本浏览器，不会被同步到服务端。需要跨设备共享需要新的后端契约。
      </CapabilityGap>

      <SideDrawer
        open={Boolean(draft)}
        title={draft?.id ? "编辑岗位原文" : "保存一个岗位"}
        caption="只保存在本浏览器"
        onClose={() => setDraft(null)}
        labelledBy="role-drawer-title"
        footer={
          <>
            <button className="btn btn-quiet" type="button" onClick={() => setDraft(null)}>取消</button>
            <button className="btn btn-primary" type="button" onClick={save}>保存岗位</button>
          </>
        }
      >
        {draft ? (
          <>
            <TextField
              id="role-title"
              label="岗位名称"
              maxLength={120}
              value={draft.title}
              onChange={(event) => setDraft({ ...draft, title: event.target.value })}
            />
            <TextField
              id="role-company"
              label="公司（可选）"
              maxLength={120}
              value={draft.company}
              onChange={(event) => setDraft({ ...draft, company: event.target.value })}
            />
            <TextAreaField
              id="role-text"
              label="岗位原文"
              hint={`${draft.text.length} / 12000`}
              maxLength={12000}
              rows={12}
              value={draft.text}
              onChange={(event) => setDraft({ ...draft, text: event.target.value })}
            />
            {error ? <p className="field-error" role="alert">{error}</p> : null}
          </>
        ) : null}
      </SideDrawer>

      <ConfirmDialog
        open={Boolean(pendingDelete)}
        title="删除这个岗位？"
        confirmLabel="删除"
        danger
        onClose={() => setPendingDelete(null)}
        onConfirm={() => {
          if (pendingDelete) setRoles(deleteRole(pendingDelete.id));
          setPendingDelete(null);
        }}
      >
        <p>{pendingDelete?.title}：只从本浏览器删除；已经提交过的研究不会受影响。</p>
      </ConfirmDialog>
    </>
  );
}
