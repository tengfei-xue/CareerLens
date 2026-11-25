"use client";

import { useEffect, useState } from "react";
import { EmptyState, ErrorNotice, LoadingRegion } from "../../components/ui/states";
import { FilterSelect } from "../../components/ui/toolbar";
import { fetchSources, sourceKinds, type SourceKind, type SourcePage } from "../../lib/sources-api";

const KIND_LABELS: Record<SourceKind, string> = {
  jd: "岗位描述", personal_file: "个人文件", web: "网页", paper: "论文", repository: "代码仓库",
};
const STATUS_LABELS = { pending: "待处理", active: "可用", disabled: "已停用" };
const PAGE_SIZE = 25;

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

  return <details className="source-catalog panel" onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>查阅资料目录</summary>
    {open ? <div className="source-catalog-content">
      <form className="source-catalog-filters" onSubmit={(event) => {
        event.preventDefault();
        setOffset(0);
        setQuery(input.trim());
        setRetry((value) => value + 1);
      }}>
        <label className="source-catalog-search">资料名称
          <input type="search" value={input} maxLength={160} placeholder="输入文件名或来源地址"
            onChange={(event) => setInput(event.target.value)} />
        </label>
        <button className="btn btn-secondary" type="submit">搜索目录</button>
        <FilterSelect label="资料类型" value={kind} onChange={(value) => { setKind(value as SourceKind | ""); setOffset(0); }}
          options={[{ value: "", label: "全部类型" }, ...sourceKinds.map((value) => ({ value, label: KIND_LABELS[value] }))]} />
        <FilterSelect label="可见范围" value={accessScope}
          onChange={(value) => { setAccessScope(value as typeof accessScope); setOffset(0); }}
          options={[{ value: "all", label: "全部范围" }, { value: "private", label: "仅自己可见" }, { value: "workspace", label: "工作区共享" }]} />
      </form>
      {failed ? <ErrorNotice title="资料目录暂时无法读取"
        actions={<button type="button" className="btn btn-secondary" onClick={() => setRetry((value) => value + 1)}>重试读取目录</button>}>
        可以继续使用系统查找和我的收藏。
      </ErrorNotice> : page === null ? <LoadingRegion label="正在读取资料目录…" /> : <>
        {page.items.length ? <ul className="source-catalog-rows">
          {page.items.map((item) => <li key={item.id}>
            <div>
              <strong>{item.display_name}</strong>
              <span>{KIND_LABELS[item.kind]} · {item.access_scope === "private" ? "仅自己可见" : "工作区共享"} · {STATUS_LABELS[item.status]}</span>
              {item.active_version?.commit_sha ? <code title={item.active_version.commit_sha}>{item.active_version.commit_sha.slice(0, 12)}</code> : null}
            </div>
            {item.url ? <a href={item.url} target="_blank" rel="noreferrer" className="link-action"
              aria-label={"打开原始链接 " + item.display_name}>打开原始链接</a> : null}
          </li>)}
        </ul> : <EmptyState title={query || kind || accessScope !== "all" ? "找不到符合条件的资料" : "资料目录为空"} />}
        {page.total > PAGE_SIZE || offset > 0 ? <div className="source-catalog-pagination" aria-label="资料目录分页">
          <span>共 {page.total} 条</span>
          <button className="btn btn-secondary" type="button" disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>上一页</button>
          <button className="btn btn-secondary" type="button" disabled={offset + PAGE_SIZE >= page.total || offset + PAGE_SIZE > 10000}
            onClick={() => setOffset(offset + PAGE_SIZE)}>下一页</button>
        </div> : null}
      </>}
    </div> : null}
  </details>;
}
