"use client";

import { useEffect, useState } from "react";
import { EmptyState, ErrorNotice, LoadingRegion } from "../../components/ui/states";
import { FilterSelect } from "../../components/ui/toolbar";
import { Button, Input } from "../../components/ui/shadcn";
import { fetchSources, sourceKinds, type SourceKind, type SourcePage } from "../../lib/sources-api";

const KIND_LABELS: Record<SourceKind, string> = {
  jd: "岗位描述", personal_file: "个人文件", web: "网页", paper: "论文", repository: "代码仓库",
};
const STATUS_LABELS = { pending: "待处理", active: "可用", disabled: "已停用" };
const PAGE_SIZE = 25;
const ROW_ACTION = "min-h-(--touch-min) max-md:flex-[1_1_auto] max-md:justify-center";

export default function SourceCatalog() {
  const [open, setOpen] = useState(false);
  const [input, setInput] = useState("");
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState<SourceKind | "">("");
  const [accessScope, setAccessScope] = useState<"all" | "private" | "workspace">("all");
  const [offset, setOffset] = useState(0);
  const [retry, setRetry] = useState(0);
  const [page, setPage] = useState<SourcePage | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setPage(null);
    setFailed(false);
    fetchSources({
      query, kind: kind || undefined, accessScope, status: "all", offset, signal: controller.signal,
    }).then((result) => {
      if (!controller.signal.aborted) setPage(result);
    }).catch(() => {
      if (!controller.signal.aborted) setFailed(true);
    });
    return () => controller.abort();
  }, [open, query, kind, accessScope, offset, retry]);

  return <details className="group m-0" onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary className="flex cursor-pointer list-none items-center gap-3 px-5 py-3.5 text-ink transition-colors hover:bg-surface-row [&::-webkit-details-marker]:hidden">
      <span className="min-w-0 flex-1">
        <span className="block text-14 leading-[1.4] font-(--weight-section)">查阅资料目录</span>
        <span className="mt-0.5 block text-12 leading-[1.5] text-ink-muted">全部可用来源，按名称、类型和可见范围检索。</span>
      </span>
      <svg aria-hidden="true" className="size-4 flex-none text-ink-muted transition-transform group-open:rotate-180" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5"><path d="M4 6.5 8 10.5 12 6.5" strokeLinecap="round" strokeLinejoin="round" /></svg>
    </summary>
    {open ? <div className="border-t border-line pt-4">
      <form className="mb-4 flex flex-wrap items-end gap-2" onSubmit={(event) => {
        event.preventDefault();
        setOffset(0);
        setQuery(input.trim());
        setRetry((value) => value + 1);
      }}>
        <label className="grid min-w-0 flex-[1_1_220px] gap-1 text-13">资料名称
          <Input type="search" value={input} maxLength={160} placeholder="输入文件名或来源地址"
            onChange={(event) => setInput(event.target.value)} className="min-h-(--touch-min)" />
        </label>
        <Button variant="secondary" type="submit">搜索目录</Button>
        <FilterSelect label="资料类型" value={kind} onChange={(value) => { setKind(value as SourceKind | ""); setOffset(0); }}
          options={[{ value: "", label: "全部类型" }, ...sourceKinds.map((value) => ({ value, label: KIND_LABELS[value] }))]} />
        <FilterSelect label="可见范围" value={accessScope}
          onChange={(value) => { setAccessScope(value as typeof accessScope); setOffset(0); }}
          options={[{ value: "all", label: "全部范围" }, { value: "private", label: "仅自己可见" }, { value: "workspace", label: "工作区共享" }]} />
      </form>
      {failed ? <ErrorNotice title="资料目录暂时无法读取"
        actions={<Button variant="secondary" type="button" onClick={() => setRetry((value) => value + 1)}>重试读取目录</Button>}>
        可以继续使用系统查找和我的收藏。
      </ErrorNotice> : page === null ? <LoadingRegion label="正在读取资料目录…" /> : <>
        {page.items.length ? <ul className="m-0 list-none border-t border-line p-0">
          {page.items.map((item) => <li key={item.id} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 overflow-hidden py-3 [overflow-wrap:anywhere] border-b border-line">
            <div className="grid min-w-0 gap-1">
              <strong>{item.display_name}</strong>
              <span className="text-13 text-ink-secondary">{KIND_LABELS[item.kind]} · {item.access_scope === "private" ? "仅自己可见" : "工作区共享"} · {STATUS_LABELS[item.status]}</span>
              {item.active_version?.commit_sha ? <code title={item.active_version.commit_sha} className="text-12 text-ink-muted">{item.active_version.commit_sha.slice(0, 12)}</code> : null}
            </div>
            {item.url ? <Button variant="link" asChild className={ROW_ACTION}>
              <a href={item.url} target="_blank" rel="noreferrer" aria-label={"打开原始链接 " + item.display_name}>打开原始链接</a>
            </Button> : null}
          </li>)}
        </ul> : <EmptyState title={query || kind || accessScope !== "all" ? "找不到符合条件的资料" : "资料目录为空"} />}
        {page.total > PAGE_SIZE || offset > 0 ? <div className="mt-4 flex flex-wrap items-center gap-2" aria-label="资料目录分页">
          <span className="mr-auto text-13 text-ink-secondary">共 {page.total} 条</span>
          <Button variant="secondary" type="button" disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>上一页</Button>
          <Button variant="secondary" type="button" disabled={offset + PAGE_SIZE >= page.total || offset + PAGE_SIZE > 10000}
            onClick={() => setOffset(offset + PAGE_SIZE)}>下一页</Button>
        </div> : null}
      </>}
    </div> : null}
  </details>;
}
