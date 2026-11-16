"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import PageHeader from "../../../components/ui/page-header";
import { Callout, EmptyState, ErrorNotice } from "../../../components/ui/states";
import { RoleApiError, type RoleProfileComparison, fetchRole, fetchRoleProfileComparison, type RoleRecord } from "../../../lib/roles-api";

export default function RolePreparationPage() {
  const params = useParams<{ roleId: string }>();
  const roleId = params.roleId;
  const [role, setRole] = useState<RoleRecord | null>(null);
  const [comparison, setComparison] = useState<RoleProfileComparison | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<"profile" | "role" | "service" | null>(null);
  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [savedRole, result] = await Promise.all([fetchRole(roleId), fetchRoleProfileComparison(roleId)]);
      setRole(savedRole);
      setComparison(result);
    } catch (cause) {
      setComparison(null);
      setError(cause instanceof RoleApiError && cause.status === 409 ? "profile" : cause instanceof RoleApiError && cause.status === 404 ? "role" : "service");
    } finally { setLoading(false); }
  }, [roleId]);
  useEffect(() => { void load(); }, [load]);

  return <div className="role-preparation-page">
    <PageHeader eyebrow={<Link href="/roles">目标岗位</Link>} title="岗位匹配与能力差距"
      subtitle={role ? role.title + (role.company ? " · " + role.company : "") + " · 对照个人背景" : "查看岗位要求与已保存经历的对应情况。"}
      actions={<Link className="btn btn-secondary" href="/roles">返回目标岗位</Link>} />
    {loading ? <div role="status">正在读取岗位与个人背景版本…</div> : null}
    {!loading && error === "profile" ? <EmptyState title="先完善个人背景">保存个人经历后，系统才能将岗位要求与背景内容逐项对照。<Link className="btn btn-primary" href="/profile">完善个人背景</Link></EmptyState> : null}
    {!loading && error === "role" ? <ErrorNotice title="岗位暂不可用">岗位可能已归档或已删除。返回目标岗位列表重新选择。</ErrorNotice> : null}
    {!loading && error === "service" ? <ErrorNotice title="暂时无法读取岗位对照" actions={<button className="btn btn-secondary" type="button" onClick={() => void load()}>重试</button>}>当前内容没有被更新。请连接恢复后重试。</ErrorNotice> : null}
    {!loading && role && comparison ? <>
      <div className="role-comparison-context">
        <div><span>岗位版本</span><strong>{comparison.role_revision}</strong></div>
        <div><span>个人背景版本</span><strong>{comparison.profile_revision}</strong></div>
        <div><span>找到相关经历</span><strong>{comparison.summary.related_background_count} / {comparison.summary.requirement_count}</strong></div>
      </div>
      <Callout tone="info" title="如何理解这份对照">“背景未提及”只表示当前保存的个人背景中没有找到相关内容，不代表你不具备这项能力。更新岗位或个人背景后，请重新读取对照。</Callout>
      {comparison.requirements.length ? <section className="role-requirement-list" aria-label="岗位要求与个人背景逐项对照">
        {comparison.requirements.map((item) => <article className="role-requirement-row" key={String(item.line) + item.text}>
          <div className="role-requirement-copy"><span>岗位要求 {item.line}</span><p>{item.text}</p></div>
          <div className={"role-requirement-match " + (item.status === "related_background" ? "is-related" : "is-unknown")}>
            <strong>{item.status === "related_background" ? "找到相关经历" : "背景未提及"}</strong>
            {item.profile_entries.length ? <ul>{item.profile_entries.map((entry) => <li key={entry.id}><Link href="/profile">{entry.title}</Link></li>)}</ul> : <p>可补充个人背景后再次查看</p>}
          </div>
        </article>)}
      </section> : <EmptyState title="岗位原文尚无可对照要求">编辑岗位并补充逐行岗位要求，再重新查看。</EmptyState>}
      <footer className="role-preparation-actions"><span>对照使用岗位版本 {comparison.role_revision} 与个人背景版本 {comparison.profile_revision}</span>
        <Link className="btn btn-primary" href={"/research/new?roleId=" + encodeURIComponent(role.id)}>设置本次面试准备</Link>
      </footer>
    </> : null}
  </div>;
}
