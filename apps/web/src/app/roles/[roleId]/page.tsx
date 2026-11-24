"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { useParams } from "next/navigation";
import PageHeader from "../../../components/ui/page-header";
import { Callout, EmptyState, ErrorNotice, LoadingRegion } from "../../../components/ui/states";
import { RoleApiError, roleContextMatches, type RolePreparationContext, type RoleRecord, fetchRolePreparationContext, fetchRoles } from "../../../lib/roles-api";

export default function RolePreparationPage() {
  const params = useParams<{ roleId: string }>();
  const roleId = params.roleId;
  const [roles, setRoles] = useState<RoleRecord[] | null>(null);
  const [context, setContext] = useState<RolePreparationContext | null>(null);
  const [loading, setLoading] = useState(true);
  const [rolesError, setRolesError] = useState(false);
  const [error, setError] = useState<"profile" | "role" | "service" | null>(null);
  const requestGeneration = useRef(0);
  const load = useCallback(async () => {
    const generation = ++requestGeneration.current;
    const requestedRoleId = roleId;
    setLoading(true);
    setError(null);
    setContext(null);
    const [rolesResult, contextResult] = await Promise.allSettled([
      fetchRoles(),
      fetchRolePreparationContext(requestedRoleId),
    ]);
    if (generation !== requestGeneration.current) return;
    if (rolesResult.status === "fulfilled") {
      setRoles(rolesResult.value);
      setRolesError(false);
    } else {
      setRolesError(true);
    }
    if (contextResult.status === "fulfilled") {
      if (roleContextMatches(requestedRoleId, contextResult.value)) {
        setContext(contextResult.value);
      } else {
        setContext(null);
        setError("role");
      }
    } else {
      const cause = contextResult.reason;
      setContext(null);
      if (cause instanceof RoleApiError && cause.status === 409) {
        setContext(null);
        setError("profile");
      } else if (cause instanceof RoleApiError && cause.status === 404) {
        setError("role");
      } else {
        setError("service");
      }
    }
    if (generation === requestGeneration.current) setLoading(false);
  }, [roleId]);
  useEffect(() => {
    void load();
    return () => { requestGeneration.current += 1; };
  }, [load]);
  const contextMatches = roleContextMatches(roleId, context);
  const currentContext = contextMatches ? context : null;
  const role = currentContext?.role ?? null;
  const comparison = currentContext?.comparison ?? null;
  const focus = (comparison?.requirements ?? []).flatMap((item) => {
    const unmentioned = item.skill_coverage?.filter((skill) => !skill.mentioned).map((skill) => skill.name);
    return unmentioned?.length ? [{ line: item.line, text: unmentioned.join("、") }]
      : item.status === "not_mentioned" ? [{ line: item.line, text: item.text }] : [];
  }).slice(0, 3);

  return <div className="role-match-page">
    <PageHeader eyebrow={<Link href="/roles">返回目标岗位</Link>} title="岗位匹配与能力差距"
      subtitle="每个岗位分别与个人背景对照，帮助你确定下一步准备重点。" />
    {loading || (context !== null && !contextMatches) ? <LoadingRegion label="正在读取目标岗位与个人背景…" /> : null}
    {!loading && error === "profile" ? <EmptyState title="先完善个人背景" actions={<Link className="btn btn-primary" href="/profile">完善个人背景</Link>}>
      保存工作、项目或学习经历后，系统才能逐项对照岗位要求。
    </EmptyState> : null}
    {!loading && error === "role" ? <ErrorNotice title="岗位暂不可用" actions={<Link className="btn btn-secondary" href="/roles">返回目标岗位</Link>}>
      该岗位可能已归档或已删除，请从目标岗位列表重新选择。
    </ErrorNotice> : null}
    {!loading && error === "service" ? <ErrorNotice title="暂时无法读取岗位匹配" actions={<button className="btn btn-secondary" type="button" onClick={() => void load()}>重试</button>}>
      岗位或背景服务暂时无法连接。现有资料没有被更改。
    </ErrorNotice> : null}
    {!loading && role && comparison ? <div className="role-match-layout">
      <nav className="role-match-index" aria-label="目标岗位">
        <h2>目标岗位</h2>
        {rolesError ? <p className="tiny muted">岗位列表暂不可用</p> : null}
        {roles?.filter((item) => !item.archived).map((item) => <Link
          className="role-match-index-item"
          data-active={item.id === role.id ? "true" : "false"}
          href={"/roles/" + encodeURIComponent(item.id)}
          key={item.id}
          aria-current={item.id === role.id ? "page" : undefined}
        >
          <strong>{item.title}</strong>
          <span>{[item.company, item.location].filter(Boolean).join(" · ") || "公司与地点待补充"}</span>
        </Link>)}
        <Link className="role-match-add" href="/roles">管理目标岗位</Link>
      </nav>

      <section className="role-match-detail" aria-label="当前岗位匹配情况">
        <header className="role-match-heading">
          <div>
            <h2>{role.title}{role.company ? " · " + role.company : ""}</h2>
            <p>{role.source_kind === "platform" ? "系统推荐岗位" : "你添加的岗位"}{role.location ? " · " + role.location : ""}</p>
          </div>
          <div className="role-match-heading-actions">
            {role.source_url ? <a className="btn btn-secondary" href={role.source_url} target="_blank" rel="noreferrer">查看招聘原页 ↗</a> : null}
            <Link className="btn btn-secondary" href={`/preparation?roleId=${encodeURIComponent(role.id)}&view=week`}>查看准备计划</Link>
            <Link className="btn btn-primary" href={"/research/new?roleId=" + encodeURIComponent(role.id)}>设置面试准备</Link>
          </div>
        </header>

        <Callout tone="info" title="背景未提及，不代表你不具备">
          对照只使用当前保存的个人背景和岗位原文。补充个人背景后，重新打开本页查看更新后的匹配情况。
        </Callout>

        <div className="role-match-section-heading">
          <h3>岗位要求与个人背景</h3>
          {role.source_url ? <a href={role.source_url} target="_blank" rel="noreferrer">查看招聘原文 ↗</a> : null}
        </div>
        {comparison.requirements.length ? <section className="role-requirement-list" aria-label="岗位要求与个人背景逐项对照">
          {comparison.requirements.map((item) => {
            const mentioned = item.skill_coverage?.filter((skill) => skill.mentioned).map((skill) => skill.name) ?? [];
            const unmentioned = item.skill_coverage?.filter((skill) => !skill.mentioned).map((skill) => skill.name) ?? [];
            return <article className="role-requirement-row" key={item.line}>
              <div className="role-requirement-copy"><span>岗位要求 {item.line}</span><p>{item.text}</p></div>
              <div className={"role-requirement-match " + (item.status === "related_background" ? "is-related" : "is-unknown")}>
                <strong>{mentioned.length && unmentioned.length ? "个人背景提及部分要求" : item.status === "related_background" ? "个人背景中找到相关经历" : "个人背景暂未提及"}</strong>
                {mentioned.length ? <p>已提及：{mentioned.join("、")}</p> : null}
                {unmentioned.length ? <p>未提及：{unmentioned.join("、")}</p> : null}
                {item.profile_entries.length ? <ul>{item.profile_entries.map((entry) => <li key={entry.id}><Link href="/profile">{entry.title}</Link></li>)}</ul> : <p>可补充个人背景后再次查看</p>}
              </div>
            </article>;
          })}
        </section> : <EmptyState title="岗位描述中暂未识别到逐项要求">
          可编辑目标岗位，补充清晰的岗位职责和要求后再查看匹配。
        </EmptyState>}

        {focus.length ? <section className="role-preparation-focus" aria-labelledby="role-preparation-focus-title">
          <h3 id="role-preparation-focus-title">本次建议准备重点</h3>
          <ul>{focus.map((item) => <li key={item.line}>核对可用于说明「{item.text}」的经历</li>)}</ul>
          <Link href="/profile">补充个人背景</Link>
        </section> : null}
      </section>
    </div> : null}
  </div>;
}
