import type { SavedResource } from "../../lib/saved-resources-api";

export default function SavedList({ rows, onOpen, onRemove }: {
  rows: SavedResource[]; onOpen: (row: SavedResource) => void; onRemove: (row: SavedResource) => void;
}) {
  return <div className="saved-table table-wrap"><table className="data">
    <thead><tr><th scope="col">资料</th><th scope="col">添加方式</th><th scope="col">分类</th><th scope="col">备注</th><th scope="col">操作</th></tr></thead>
    <tbody>{rows.map((row) => <tr key={row.id}>
      <td><button className="saved-title" type="button" onClick={() => onOpen(row)}>{row.title}</button>
        <span className="row-sub">{row.url ? new URL(row.url).hostname : "我的笔记"}</span>
        {row.tags.length ? <span className="row-sub">{row.tags.join(" · ")}</span> : null}
      </td>
      <td data-label="添加方式">{row.source_version_id ? "来自任务引用" : row.url ? "我添加的链接" : "我写的笔记"}</td>
      <td data-label="分类">{row.category || "未分类"}</td>
      <td data-label="备注"><span className="saved-note-preview">{row.note || "—"}</span></td>
      <td className="saved-row-actions">
        <button className="link-action" type="button" onClick={() => onOpen(row)} aria-label={"查看与编辑：" + row.title}>查看</button>
        <button className="link-action" type="button" onClick={() => onRemove(row)} aria-label={"移除收藏：" + row.title}>移除</button>
      </td>
    </tr>)}</tbody>
  </table></div>;
}
