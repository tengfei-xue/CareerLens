"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { Panel } from "../../components/ui/page-header";
import { Callout, EmptyState } from "../../components/ui/states";
import SideDrawer, { ConfirmDialog } from "../../components/ui/overlays";
import { TextAreaField, TextField } from "../../components/ui/form";
import { deleteRole, readRoles, saveRole, stageRoleForResearch, type RoleSnapshot } from "../../lib/roles";

type Draft = { id: string | null; title: string; company: string; text: string };

const EMPTY: Draft = { id: null, title: "", company: "", text: "" };

export default function RolesPage() {
  const router = useRouter();
  const [roles, setRoles] = useState<RoleSnapshot[] | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<RoleSnapshot | null>(null);
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<string[]>([]);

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

  const visible = useMemo(() => {
    if (!roles) return [];
    const needle = query.trim().toLowerCase();
    if (!needle) return roles;
    return roles.filter((role) =>
      role.title.toLowerCase().includes(needle) || (role.company ?? "").toLowerCase().includes(needle));
  }, [roles, query]);

  function toggle(id: string) {
    setSelected((current) => (current.includes(id) ? current.filter((item) => item !== id) : [...current, id]));
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1 className="page-title">目标岗位管理</h1>
          <p className="page-subtitle">管理你关注的目标岗位，基于保存的招聘原文进行解析与跟踪。</p>
        </div>
      </div>

      <div className="toolbar">
        <label className="search">
          <span aria-hidden="true">⌕</span>
          <input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="搜索岗位名称或公司…"
            aria-label="搜索岗位"
          />
        </label>
        <span className="toolbar-spacer" />
        <Link className="btn btn-secondary" href="/roles/compare">选择比较</Link>
        <button className="btn btn-primary" type="button" onClick={() => { setDraft({ ...EMPTY }); setError(null); }}>
          添加岗位
        </button>
      </div>

      {roles && !roles.length ? (
        <EmptyState title="还没有保存的岗位" actions={
          <button className="btn btn-primary" type="button" onClick={() => setDraft({ ...EMPTY })}>添加岗位</button>
        }>
          粘贴一份岗位描述，保存后会出现在这里。研究一次只针对一个岗位。
        </EmptyState>
      ) : null}

      {visible.length ? (
        <div className="table-wrap panel">
          <table className="data">
            <thead>
              <tr>
                <th scope="col" className="check-cell" />
                <th scope="col">岗位</th>
                <th scope="col">保存时间</th>
                <th scope="col">原文规模</th>
                <th scope="col">解析状态</th>
                <th scope="col">来源状态</th>
                <th scope="col" className="cell-actions">操作</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((role) => (
                <tr key={role.id}>
                  <td className="check-cell">
                    <input
                      type="checkbox"
                      aria-label={`选择 ${role.title}`}
                      checked={selected.includes(role.id)}
                      onChange={() => toggle(role.id)}
                    />
                  </td>
                  <td>
                    <span className="row-title">{role.title}</span>
                    <span className="row-sub">{role.company ?? "未填写公司"}</span>
                  </td>
                  <td className="tiny muted nowrap">{new Date(role.updatedAt).toLocaleString("zh-CN")}</td>
                  <td className="tiny muted nowrap">{role.text.length} 字 · {role.text.split("\n").length} 行</td>
                  <td><span className="state green">原文已保存</span></td>
                  <td><span className="tag">本机快照</span></td>
                  <td className="cell-actions">
                    <button
                      className="link-action"
                      type="button"
                      onClick={() => { setDraft({ id: role.id, title: role.title, company: role.company ?? "", text: role.text }); setError(null); }}
                    >
                      查看
                    </button>
                    <span className="cell-divider" aria-hidden="true">|</span>
                    <button className="link-action is-danger" type="button" onClick={() => setPendingDelete(role)}>删除</button>
                    <button
                      className="link-action"
                      type="button"
                      onClick={() => { stageRoleForResearch(role); router.push("/research/new"); }}
                    >
                      用它新建研究
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

      <Callout tone="info">
        岗位信息依据保存的招聘原文，不通过岗位标题推测。
      </Callout>

      <Panel title="失效链接处理" caption="粘贴原文后可直接用于新建研究">
        <div className="inline-form">
          <p className="tiny muted">遇到链接失效时，把岗位原文粘贴进上方的「添加岗位」，无需解析链接。</p>
          <button className="btn btn-secondary" type="button" onClick={() => setDraft({ ...EMPTY })}>粘贴原文</button>
        </div>
      </Panel>

      <SideDrawer
        open={Boolean(draft)}
        title={draft?.id ? "岗位原文" : "添加岗位"}
        caption="只保存在本浏览器"
        onClose={() => setDraft(null)}
        labelledBy="role-drawer-title"
        footer={
          <>
            <button className="btn btn-secondary" type="button" onClick={() => setDraft(null)}>取消</button>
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
