"use client";

import { useEffect, useId, useState } from "react";
import { X } from "lucide-react";
import { cn } from "../ui/lib/utils";
import { BTN_GHOST, BTN_PRIMARY, SAAS_INPUT } from "../ui/saas-surface";
import { parseRoleUrl, RoleApiError, roleDraftSaveHint, saveRole, type RoleRecord } from "../../lib/roles-api";

const PARSE_REASONS: Record<string, string> = {
  UNSUPPORTED_URL: "暂只支持牛客的 HTTPS 公开岗位链接。",
  ROBOTS_DISALLOWED: "招聘平台不允许自动读取此页面，请手动填写岗位信息。",
  ROBOTS_UNAVAILABLE: "暂时无法核实招聘平台的页面访问规则，请手动填写岗位信息。",
  REDIRECT_DENIED: "页面发生跳转，请打开招聘页面后复制最终链接。",
  JOB_UNAVAILABLE: "岗位已下架或链接已失效。",
  SOURCE_TIMEOUT: "招聘页面读取超时。",
  JOB_DETAILS_NOT_FOUND: "未找到完整职位信息，页面可能需要登录或无法公开读取。",
  MULTIPLE_JOBS_FOUND: "此页面包含多个岗位，请复制单个职位的详情链接。",
  JOB_DETAILS_TOO_LONG: "职位内容超出导入上限，请手动整理岗位要求。",
  ROLE_PARSE_RATE_LIMITED: "读取岗位链接过于频繁，请稍后再试。",
  ROLE_PARSE_RATE_LIMIT_UNAVAILABLE: "岗位链接读取服务暂时不可用。",
};

type Draft = { title: string; company: string; location: string; text: string; url: string };

function toDraft(role: RoleRecord): Draft {
  return {
    title: role.title,
    company: role.company ?? "",
    location: role.location ?? "",
    text: role.description,
    url: role.source_url ?? "",
  };
}

/* 编辑已保存岗位：保留原有的解析链接、冲突提示与保存校验。 */
export default function RoleEditDrawer({
  role,
  onClose,
  onSaved,
}: {
  role: RoleRecord | null;
  onClose: () => void;
  onSaved: (saved: RoleRecord) => void;
}) {
  const baseId = useId();
  const [draft, setDraft] = useState<Draft | null>(null);
  const [original, setOriginal] = useState("");
  const [parsing, setParsing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);

  useEffect(() => {
    if (!role) { setDraft(null); return; }
    const next = toDraft(role);
    setDraft(next);
    setOriginal(JSON.stringify(next));
    setError(null);
    setConflict(false);
  }, [role]);

  useEffect(() => {
    if (!role) return;
    const onKeyDown = (event: KeyboardEvent) => { if (event.key === "Escape" && !saving && !parsing) onClose(); };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [role, saving, parsing, onClose]);

  if (!role || !draft) return null;
  const hint = roleDraftSaveHint(original, draft, false);
  const missing = !draft.title.trim() || !draft.text.trim();
  const disabledReason = saving ? "正在保存…"
    : conflict ? "岗位已在其他位置更新，请关闭后重新打开"
    : missing ? "请填写岗位名称与岗位要求"
    : hint || "已就绪";

  async function parse() {
    if (!draft || parsing || saving) return;
    if (!draft.url.trim()) { setError("请先粘贴招聘页面链接。"); return; }
    setParsing(true);
    setError(null);
    try {
      const parsed = await parseRoleUrl(draft.url.trim());
      setDraft({ ...draft, title: parsed.title, company: parsed.company ?? "", location: parsed.location ?? "", text: parsed.description });
    } catch (cause) {
      const reason = cause instanceof RoleApiError && cause.code ? PARSE_REASONS[cause.code] : null;
      setError((reason ?? "暂时无法读取该招聘页面。") + "链接和已有内容已保留，你可以手动填写继续。");
    } finally {
      setParsing(false);
    }
  }

  async function save() {
    if (!draft || saving || parsing || missing || hint || conflict) return;
    if (draft.url.trim()) {
      try {
        const url = new URL(draft.url.trim());
        if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) throw new Error();
      } catch {
        setError("请输入有效的 HTTP 或 HTTPS 招聘链接。");
        return;
      }
    }
    setSaving(true);
    setError(null);
    try {
      const saved = await saveRole({
        id: role!.id,
        expected_revision: role!.revision,
        request_id: crypto.randomUUID(),
        title: draft.title.trim(),
        company: draft.company.trim() || null,
        location: draft.location.trim() || null,
        source_kind: draft.url.trim() ? "user_url" : "manual",
        source_url: draft.url.trim() || null,
        description: draft.text.trim(),
      });
      onSaved(saved);
    } catch (cause) {
      const isConflict = cause instanceof RoleApiError && cause.status === 409;
      setConflict(isConflict);
      setError(isConflict ? "这个岗位已在其他位置更新。请关闭后重新打开再编辑。" : "保存失败，岗位内容尚未同步。请检查服务连接后重试。");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-slate-900/28 backdrop-blur-[2px]" onClick={(event) => { if (event.target === event.currentTarget && !saving && !parsing) onClose(); }}>
      <div role="dialog" aria-modal="true" aria-labelledby={`${baseId}-title`} className="flex h-full w-[min(560px,100vw)] flex-col bg-white shadow-[-12px_0_40px_rgba(15,23,42,0.12)]">
        <div className="flex shrink-0 items-start justify-between gap-4 border-b border-slate-900/[0.07] px-6 py-4">
          <div className="min-w-0">
            <div className="text-[11px] font-medium tracking-wide text-[#0066ff]">编辑岗位</div>
            <h2 id={`${baseId}-title`} className="m-0 mt-0.5 truncate text-[17px] font-semibold text-slate-900">{role.title}</h2>
          </div>
          <button type="button" onClick={onClose} disabled={saving || parsing} aria-label="关闭" className="grid size-8 shrink-0 cursor-pointer place-items-center rounded-lg border-0 bg-transparent text-slate-400 hover:bg-slate-100 hover:text-slate-700 disabled:cursor-not-allowed">
            <X className="size-4" />
          </button>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto px-6 py-5">
          <div>
            <label className="mb-1.5 block text-[12.5px] font-medium text-slate-700" htmlFor={`${baseId}-url`}>招聘页面链接（选填）</label>
            <div className="flex items-center gap-2">
              <input id={`${baseId}-url`} type="url" value={draft.url} onChange={(event) => setDraft({ ...draft, url: event.target.value })} className={cn(SAAS_INPUT, "h-9 px-3")} placeholder="粘贴招聘链接" />
              <button type="button" disabled={parsing || saving || !draft.url.trim()} onClick={() => void parse()} className={cn(BTN_GHOST, "h-9 shrink-0 cursor-pointer px-3 text-[12.5px] font-medium")}>
                {parsing ? "正在读取…" : "重新解析"}
              </button>
            </div>
          </div>
          <div>
            <label className="mb-1.5 block text-[12.5px] font-medium text-slate-700" htmlFor={`${baseId}-name`}>
              岗位名称 <span className="text-red-500">*</span>
            </label>
            <input id={`${baseId}-name`} type="text" maxLength={120} value={draft.title} onChange={(event) => setDraft({ ...draft, title: event.target.value })} className={cn(SAAS_INPUT, "h-9 px-3")} />
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1.5 block text-[12.5px] font-medium text-slate-700" htmlFor={`${baseId}-company`}>公司（选填）</label>
              <input id={`${baseId}-company`} type="text" maxLength={120} value={draft.company} onChange={(event) => setDraft({ ...draft, company: event.target.value })} className={cn(SAAS_INPUT, "h-9 px-3")} />
            </div>
            <div>
              <label className="mb-1.5 block text-[12.5px] font-medium text-slate-700" htmlFor={`${baseId}-location`}>岗位城市（选填）</label>
              <input id={`${baseId}-location`} type="text" maxLength={120} value={draft.location} onChange={(event) => setDraft({ ...draft, location: event.target.value })} className={cn(SAAS_INPUT, "h-9 px-3")} />
            </div>
          </div>
          <div>
            <div className="mb-1.5 flex items-center justify-between">
              <label className="text-[12.5px] font-medium text-slate-700" htmlFor={`${baseId}-text`}>
                岗位要求 <span className="text-red-500">*</span>
              </label>
              <span className="text-[11px] text-slate-400 tabular-nums">{draft.text.length} / 12000</span>
            </div>
            <textarea id={`${baseId}-text`} rows={10} maxLength={12000} value={draft.text} onChange={(event) => setDraft({ ...draft, text: event.target.value })} className={cn(SAAS_INPUT, "min-h-[190px] resize-y p-3 leading-relaxed")} />
          </div>
          {error ? <p className="m-0 text-[12px] text-red-600" role="alert">{error}</p> : null}
        </div>

        <div className="flex shrink-0 items-center justify-between gap-3 border-t border-slate-900/[0.07] bg-[#fbfcfd] px-6 py-3.5">
          <span className="text-[12px] text-slate-400" role="status">{disabledReason}</span>
          <div className="flex items-center gap-2">
            <button type="button" onClick={onClose} disabled={saving || parsing} className={cn(BTN_GHOST, "h-[34px] cursor-pointer px-3.5 text-[12.5px] font-medium text-slate-700")}>取消</button>
            <button type="button" onClick={() => void save()} disabled={saving || parsing || missing || Boolean(hint) || conflict} className={cn(BTN_PRIMARY, "h-[34px] cursor-pointer px-4 text-[12.5px] font-medium")}>
              {saving ? "正在保存…" : "保存岗位"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
