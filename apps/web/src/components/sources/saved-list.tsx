import type { SavedResource } from "../../lib/saved-resources-api";

export default function SavedList({ rows, onOpen, onRemove, onDownloadFile, onDeleteFile, onReplaceFile, selectedIds, onToggleSelection }: {
  rows: SavedResource[]; onOpen: (row: SavedResource) => void; onRemove: (row: SavedResource) => void;
  onDownloadFile: (row: SavedResource) => void; onDeleteFile: (row: SavedResource) => void;
  onReplaceFile: (row: SavedResource) => void;
  selectedIds: string[] | null;
  onToggleSelection: (row: SavedResource) => void;
}) {
  return <div className="saved-table table-wrap"><table className="data">
    <thead><tr><th scope="col">资料</th><th scope="col">添加方式</th><th scope="col">分类</th><th scope="col">备注</th><th scope="col">操作</th></tr></thead>
    <tbody>{rows.map((row) => <tr key={row.id}>
      <td>{selectedIds !== null ? <label className="saved-batch-select">
          <input type="checkbox" aria-label={"选择收藏：" + row.title} checked={selectedIds.includes(row.id)}
            disabled={row.file_available} onChange={() => onToggleSelection(row)} />
          <span>{row.file_available ? "先删除附件" : "选择"}</span>
        </label> : null}
        <button className="saved-title" type="button" onClick={() => onOpen(row)}>{row.title}</button>
        <span className="row-sub">{row.file_name ? "文件 · " + row.file_name : row.url ? new URL(row.url).hostname : "我的笔记"}</span>
        {row.tags.length ? <span className="row-sub">{row.tags.join(" · ")}</span> : null}
      </td>
      <td data-label="添加方式">{row.source_version_id ? "来自任务引用" : row.file_name ? "我上传的文件" : row.url ? "我添加的链接" : "我写的笔记"}</td>
      <td data-label="分类">{row.category || "未分类"}</td>
      <td data-label="备注"><span className="saved-note-preview">{row.note || "—"}</span></td>
      <td className="saved-row-actions">
        <button className="link-action" type="button" onClick={() => onOpen(row)} aria-label={"查看与编辑：" + row.title}>查看</button>
        {row.file_available ? <button className="link-action" type="button" onClick={() => onDownloadFile(row)} aria-label={"下载文件：" + row.title}>下载</button> : null}
        {row.file_available ? <button className="link-action" type="button" onClick={() => onDeleteFile(row)} aria-label={"删除文件：" + row.title}>删除文件</button> : null}
        {row.file_name && !row.file_available ? <button className="link-action" type="button" onClick={() => onReplaceFile(row)} aria-label={"重新上传文件：" + row.title}>重新上传</button> : null}
        <button className="link-action" type="button" disabled={row.file_available} title={row.file_available ? "请先单独删除文件" : undefined}
          onClick={() => onRemove(row)} aria-label={"移除收藏：" + row.title}>{row.file_available ? "先删文件" : "移除"}</button>
      </td>
    </tr>)}</tbody>
  </table></div>;
}
