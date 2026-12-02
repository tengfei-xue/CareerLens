"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "../../../../components/research/task-history-link";
import TaskTabs from "../../../../components/research/task-tabs";
import Icon from "../../../../components/ui/icon";
import { Panel } from "../../../../components/ui/page-header";
import StatusLabel, { CapabilityGap } from "../../../../components/ui/status";
import { EmptyState, ErrorNotice, LoadingRegion } from "../../../../components/ui/states";
import { fetchResearchReport, type ResearchReport } from "../../../../lib/research-api";
import { evidenceForClaim } from "../../../../lib/report-view";
import { normalizeTaskId } from "../../../../lib/task-session";
import { Button } from "../../../../components/ui/shadcn";

const FLOW = "grid min-w-0 gap-5 *:min-w-0";
const BACK_LINK = "mb-2 inline-flex min-h-(--touch-min) items-center gap-1 text-12 text-ink-muted no-underline hover:text-action";

type SourceGroup = {
  key: string;
  file: string;
  commit: string | null;
  link: string | null;
  chunks: number;
  claims: Array<{ index: number; text: string; claimId: string; quote: string; line: string | null }>;
};

function groupSources(report: ResearchReport): SourceGroup[] {
  const groups = new Map<string, SourceGroup>();
  report.body_json.claims.forEach((claim, index) => {
    for (const { citation, locator, sameAsClaim } of evidenceForClaim(report, claim.id)) {
      const file = locator.find((entry) => entry.label === "文件")?.value ?? citation.source_id;
      const commit = locator.find((entry) => entry.label === "提交")?.value ?? null;
      const link = locator.find((entry) => entry.label === "源码链接")?.href ?? null;
      const line = locator.find((entry) => entry.label === "行")?.value ?? null;
      const key = `${file}|${citation.source_version_id}`;
      const group = groups.get(key) ?? { key, file, commit, link, chunks: 0, claims: [] };
      group.chunks += 1;
      group.claims.push({
        index: index + 1,
        text: claim.text,
        claimId: claim.id,
        quote: sameAsClaim ? "" : citation.quote,
        line,
      });
      groups.set(key, group);
    }
  });
  return [...groups.values()].sort((a, b) => b.chunks - a.chunks);
}

export default function SourcesWorkspace({ taskId }: { taskId: string }) {
  const validId = normalizeTaskId(taskId);
  const [report, setReport] = useState<ResearchReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(true);

  const load = useCallback(async (id: string) => {
    setBusy(true);
    setError(null);
    try {
      setReport(await fetchResearchReport(id));
    } catch {
      setError("报告与来源暂时无法读取。来源列表只在报告存在时可用。");
      setReport(null);
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => {
    if (!validId) {
      setBusy(false);
      setError("链接里的任务 ID 不完整或格式不对。");
      return;
    }
    void load(validId);
  }, [load, validId]);

  if (!validId) {
    return <div className={FLOW}><ErrorNotice title="链接无效">{error}</ErrorNotice></div>;
  }

  const groups = report ? groupSources(report) : [];
  const totalChunks = groups.reduce((sum, group) => sum + group.chunks, 0);

  return (
    <div className={FLOW}>
      <Link className={BACK_LINK} href={`/research/${validId}`}><Icon name="arrowLeft" size={14} />任务进展</Link>
      <TaskTabs taskId={validId} reportAvailable={Boolean(report)} />

      <header className="flex min-w-0 flex-wrap items-start justify-between gap-6 border-b border-line-quiet pb-4 max-md:items-start">
        <div>
          <h1 className="m-0 text-24 font-(--weight-title) leading-(--line-heading) [overflow-wrap:anywhere] max-md:text-20">本次任务的引用与原文</h1>
          <p className="mt-2 mb-0 max-w-[62ch] text-14 leading-normal text-ink-secondary">
            下面按来源文件列出被结论引用的原文片段。条目数量直接来自报告引用，不是预先设定的资料库。
          </p>
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2 pt-1 max-md:w-full max-md:pt-0">
          {report ? <StatusLabel label={`${groups.length} 个来源 · ${totalChunks} 条引用`} tone="blue" /> : null}
          <Button variant="secondary" asChild className="max-md:w-full"><Link href={`/research/${validId}/report`}>返回报告</Link></Button>
        </div>
      </header>

      {busy ? <LoadingRegion label="正在读取报告引用…" /> : null}
      {error ? <ErrorNotice title="来源列表不可用">{error}</ErrorNotice> : null}

      {report && !busy && !groups.length ? (
        <EmptyState title="这次任务没有可用引用">
          报告存在，但没有绑定到结论的来源片段。缺少引用不代表结论为否，只是这份报告无法给出证据。
        </EmptyState>
      ) : null}

      {groups.map((group) => (
        <Panel
          key={group.key}
          title={group.file}
          caption={group.commit ? `固定提交 ${group.commit}` : "提交未返回"}
          bodyFull
          headAction={group.link ? (
            <Button variant="secondary" size="sm" asChild><a href={group.link} target="_blank" rel="noopener noreferrer">
              打开源码<Icon name="external" size={12} />
            </a></Button>
          ) : null}
        >
          <div className="overflow-auto">
            <table className="w-full border-collapse text-left text-12">
              <thead>
                <tr><th className="h-[38px] border-b border-line bg-surface-row px-3 text-12 font-semibold text-ink-muted" scope="col">结论</th><th className="h-[38px] border-b border-line bg-surface-row px-3 text-12 font-semibold text-ink-muted" scope="col">引用原文</th><th className="h-[38px] border-b border-line bg-surface-row px-3 text-12 font-semibold text-ink-muted" scope="col">行号</th></tr>
              </thead>
              <tbody className="[&>tr:hover>td]:bg-surface-row [&>tr:last-child>td]:border-b-0">
                {group.claims.map((claim) => (
                  <tr key={`${claim.claimId}-${claim.line ?? claim.index}`}>
                    <td className="h-(--touch-min) border-b border-line-quiet px-3 py-2 align-middle text-ink-secondary"><Link className="border-0 bg-none px-0 py-1 min-h-0 text-action text-12 font-semibold hover:text-action-hover hover:underline hover:underline-offset-3" href={`/research/${validId}/report#claim-${claim.index}`}>结论 {claim.index}</Link></td>
                    <td className="h-(--touch-min) border-b border-line-quiet px-3 py-2 align-middle text-ink-secondary">
                      {claim.quote
                        ? <span className="block mt-1 max-h-[144px] overflow-auto text-12 text-ink-muted [overflow-wrap:anywhere]">{claim.quote}</span>
                        : <span className="text-12 text-ink-muted">—</span>}
                    </td>
                    <td className="h-(--touch-min) border-b border-line-quiet px-3 py-2 align-middle text-12 whitespace-nowrap text-ink-muted">{claim.line ?? "未提供行号"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      ))}

      {report ? (
        <CapabilityGap>
          这里只显示当前成果引用的资料。查看其他学习内容，请前往学习资料。
        </CapabilityGap>
      ) : null}
    </div>
  );
}
