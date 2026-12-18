"use client";

import { useId, useState } from "react";
import { X } from "lucide-react";
import SideDrawer from "../ui/overlays";
import { cn } from "../ui/lib/utils";
import { BTN_GHOST, BTN_PRIMARY, SAAS_INPUT } from "../ui/saas-surface";
import {
  DEGREES,
  DESCRIPTION_LIMIT,
  ENTRY_FORMATS,
  ENTRY_LIMITS,
  composeDescription,
  fromDraft,
  type EntryDraft,
  type EntrySection,
} from "../../lib/profile-entry-view";
import type { ProfileEntry } from "../../lib/profile-api";
import { Field, FooterHint } from "./profile-fields";

const SECTION_META: Record<EntrySection, {
  label: string;
  titleLabel: string;
  titlePlaceholder: string;
  orgLabel: string;
  orgPlaceholder: string;
  tagsLabel: string;
  bodyLabel: Record<EntryDraft["format"], string>;
}> = {
  work: {
    label: "工作经历",
    titleLabel: "职位",
    titlePlaceholder: "例如：Java 后端开发实习生",
    orgLabel: "公司",
    orgPlaceholder: "例如：级数信息科技有限公司",
    tagsLabel: "技术栈 / 关键词（回车添加）",
    bodyLabel: { structured: "工作内容与成果（每行一条）", bullets: "经历要点（每行一条）", paragraph: "完整描述（按自然段落原样展示）" },
  },
  projects: {
    label: "项目经历",
    titleLabel: "项目名称",
    titlePlaceholder: "例如：CareerLens — 个人求职研究 Agent",
    orgLabel: "角色 / 所属（选填）",
    orgPlaceholder: "例如：个人独立项目",
    tagsLabel: "核心技术栈（回车添加）",
    bodyLabel: { structured: "主要工作与成果（每行一条）", bullets: "项目要点（每行一条）", paragraph: "完整描述（按自然段落原样展示）" },
  },
  learning: {
    label: "教育经历",
    titleLabel: "专业",
    titlePlaceholder: "例如：数据科学与大数据技术",
    orgLabel: "学校",
    orgPlaceholder: "例如：河南科技学院",
    tagsLabel: "荣誉 / 标签（回车添加）",
    bodyLabel: { structured: "在校表现与荣誉（每行一条）", bullets: "在校表现与荣誉（每行一条）", paragraph: "完整描述（按自然段落原样展示）" },
  },
};

export default function EntryDrawer({
  section,
  initial,
  existing,
  onClose,
  onSave,
}: {
  section: EntrySection;
  initial: EntryDraft;
  existing: boolean;
  onClose: () => void;
  onSave: (entry: ProfileEntry) => void;
}) {
  const meta = SECTION_META[section];
  const baseId = useId();
  const [draft, setDraft] = useState<EntryDraft>(initial);
  const [tagInput, setTagInput] = useState("");
  const [touched, setTouched] = useState(false);
  const original = JSON.stringify(initial);

  const patch = (next: Partial<EntryDraft>) => {
    const touchesTime = "startMonth" in next || "endMonth" in next || "isCurrent" in next;
    setDraft((value) => ({ ...value, ...next, ...(touchesTime ? { rawPeriod: "" } : {}) }));
    setTouched(true);
  };

  const timeInvalid = Boolean(
    !draft.isCurrent && draft.startMonth && draft.endMonth && draft.endMonth < draft.startMonth,
  );
  const descriptionLength = composeDescription(draft, section).length;
  const tooLong = descriptionLength > DESCRIPTION_LIMIT;
  const titleMissing = !draft.title.trim();
  const blockedReason = timeInvalid
    ? "结束时间不能早于开始时间"
    : tooLong
      ? `内容超出上限 ${descriptionLength}/${DESCRIPTION_LIMIT}，请精简后再保存`
      : titleMissing
        ? "请填写必填项后再保存"
        : null;
  const dirty = touched && JSON.stringify(draft) !== original;

  function addTag() {
    const value = tagInput.trim().replace(/[,，]/g, "");
    setTagInput("");
    if (!value) return;
    if (draft.tags.length >= ENTRY_LIMITS.tags || draft.tags.includes(value)) return;
    patch({ tags: [...draft.tags, value] });
  }

  return (
    <SideDrawer
      open
      kicker={meta.label}
      title={existing ? `编辑${meta.label}` : `添加${meta.label}`}
      onClose={onClose}
      footer={
        <>
          <FooterHint reason={blockedReason} dirty={dirty} idle="修改后点击保存" />
          <div className="flex shrink-0 items-center gap-2">
            <button type="button" onClick={onClose} className={`${BTN_GHOST} h-[34px] px-3.5 text-[12.5px] font-medium`}>
              取消
            </button>
            <button
              type="button"
              disabled={Boolean(blockedReason)}
              onClick={() => {
                if (blockedReason) return;
                onSave(fromDraft(draft, section));
              }}
              className={`${BTN_PRIMARY} h-[34px] px-4 text-[12.5px] font-medium`}
            >
              保存
            </button>
          </div>
        </>
      }
    >
      <div className="grid gap-4">
        {initial.cleaned && (initial.cleaned.merged || initial.cleaned.stack.length) ? (
          <p className="m-0 rounded-lg bg-[#f8fafc] px-3 py-2 text-[12px] leading-relaxed text-slate-600 ring-1 ring-slate-900/[0.06]">
            已自动整理这段经历：
            {[
              initial.cleaned.merged ? `合并 ${initial.cleaned.merged} 处断行` : "",
              initial.cleaned.stack.length ? `把技术栈行提成 ${initial.cleaned.stack.length} 个标签` : "",
            ].filter(Boolean).join("、")}
            。正文没有丢字，保存后按整理后的内容生效。
          </p>
        ) : null}

        <Field label={meta.titleLabel} htmlFor={`${baseId}-title`} required count={draft.title.length} max={ENTRY_LIMITS.title}>
          <input
            id={`${baseId}-title`}
            className={`${SAAS_INPUT} h-9 px-3`}
            maxLength={ENTRY_LIMITS.title}
            placeholder={meta.titlePlaceholder}
            value={draft.title}
            onChange={(event) => patch({ title: event.target.value })}
          />
        </Field>

        <div className="grid gap-3.5 sm:grid-cols-2">
          <div className={section === "learning" ? "" : "sm:col-span-2"}>
            <Field label={meta.orgLabel} htmlFor={`${baseId}-org`} count={draft.organization.length} max={ENTRY_LIMITS.organization}>
              <input
                id={`${baseId}-org`}
                className={`${SAAS_INPUT} h-9 px-3`}
                maxLength={ENTRY_LIMITS.organization}
                placeholder={meta.orgPlaceholder}
                value={draft.organization}
                onChange={(event) => patch({ organization: event.target.value })}
              />
            </Field>
          </div>
          {section === "learning" ? (
            <Field label="学历" htmlFor={`${baseId}-degree`}>
              <select
                id={`${baseId}-degree`}
                className={`${SAAS_INPUT} h-9 px-2.5`}
                value={draft.degree}
                onChange={(event) => patch({ degree: event.target.value })}
              >
                <option value="">未选择</option>
                {DEGREES.map((degree) => (
                  <option key={degree} value={degree}>{degree}</option>
                ))}
              </select>
            </Field>
          ) : null}
        </div>

        <div>
          <div className="mb-1.5 flex items-center justify-between gap-3">
            <span className="text-[12.5px] font-medium text-slate-700">起止时间</span>
            <label className="inline-flex cursor-pointer items-center gap-1.5 text-[12px] text-slate-600 select-none">
              <input
                type="checkbox"
                className="size-3.5 rounded border-slate-300 accent-[#0066ff]"
                checked={draft.isCurrent}
                onChange={(event) => patch({ isCurrent: event.target.checked, ...(event.target.checked ? { endMonth: "" } : {}) })}
              />
              至今
            </label>
          </div>
          <div className="grid grid-cols-[1fr_auto_1fr] items-center gap-2">
            <input
              type="month"
              aria-label="开始年月"
              className={`${SAAS_INPUT} h-9 px-2.5 text-[13px] tabular-nums`}
              value={draft.startMonth}
              onChange={(event) => patch({ startMonth: event.target.value })}
            />
            <span className="text-[12px] text-slate-300">至</span>
            <input
              type="month"
              aria-label="结束年月"
              className={`${SAAS_INPUT} h-9 px-2.5 text-[13px] tabular-nums`}
              value={draft.endMonth}
              disabled={draft.isCurrent}
              aria-invalid={timeInvalid || undefined}
              onChange={(event) => patch({ endMonth: event.target.value })}
            />
          </div>
          {timeInvalid ? <p className="m-0 mt-1 text-[11.5px] text-red-500">结束时间不能早于开始时间</p> : null}
        </div>

        <Field label={meta.tagsLabel} count={draft.tags.length} max={ENTRY_LIMITS.tags}>
          <div className="flex min-h-[38px] flex-wrap items-center gap-1.5 rounded-lg border border-slate-900/[0.14] bg-white p-1.5 transition-all focus-within:border-[#0066ff] focus-within:shadow-[0_0_0_3px_rgba(0,102,255,0.14)]">
            {draft.tags.map((tag, index) => (
              <span key={tag} className="inline-flex items-center gap-1 rounded-md bg-slate-100 py-0.5 pr-1 pl-2 text-[11.5px] font-medium text-slate-700 ring-1 ring-slate-900/[0.06]">
                {tag}
                <button
                  type="button"
                  aria-label={`移除标签 ${tag}`}
                  className="grid size-3.5 place-items-center rounded text-slate-400 hover:bg-slate-200 hover:text-slate-700"
                  onClick={() => patch({ tags: draft.tags.filter((_, position) => position !== index) })}
                >
                  <X className="size-3" />
                </button>
              </span>
            ))}
            <input
              /* 聚焦样式只留外层容器那一圈 focus-within 蓝环：输入框自己不能再画边框、轮廓或阴影。 */
              className="h-6 min-w-[110px] flex-1 border-0 bg-transparent px-1.5 text-[12.5px] text-slate-900 shadow-none outline-none placeholder:text-slate-400 focus:border-0 focus:shadow-none focus:ring-0 focus:outline-none"
              maxLength={ENTRY_LIMITS.tag}
              placeholder={draft.tags.length >= ENTRY_LIMITS.tags ? "已达 12 个上限" : "输入后按 Enter…"}
              disabled={draft.tags.length >= ENTRY_LIMITS.tags}
              value={tagInput}
              onChange={(event) => setTagInput(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" || event.key === "," || event.key === "，") {
                  event.preventDefault();
                  addTag();
                } else if (event.key === "Backspace" && !tagInput && draft.tags.length) {
                  patch({ tags: draft.tags.slice(0, -1) });
                }
              }}
              onBlur={addTag}
            />
          </div>
        </Field>

        {section === "learning" ? null : (
          <Field label="项目 / 在线链接（选填）" htmlFor={`${baseId}-link`} count={draft.link.length} max={ENTRY_LIMITS.link}>
            <input
              id={`${baseId}-link`}
              className={`${SAAS_INPUT} h-9 px-3`}
              maxLength={ENTRY_LIMITS.link}
              placeholder="例如：orasap.cn 或 https://github.com/..."
              value={draft.link}
              onChange={(event) => patch({ link: event.target.value })}
            />
          </Field>
        )}

        <div className="grid gap-3 border-t border-slate-900/[0.06] pt-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[12.5px] font-medium text-slate-700">内容格式</span>
            <div className="inline-flex rounded-lg bg-slate-100 p-0.5 ring-1 ring-slate-900/[0.05]" role="group" aria-label="内容格式">
              {ENTRY_FORMATS.map((format) => (
                <button
                  key={format.id}
                  type="button"
                  aria-pressed={draft.format === format.id}
                  onClick={() => patch({ format: format.id })}
                  className={cn(
                    "rounded-[6px] px-2.5 py-1 text-[11.5px] font-medium transition-all",
                    draft.format === format.id ? "bg-white text-slate-900 shadow-sm" : "text-slate-500 hover:text-slate-800",
                  )}
                >
                  {format.label}
                </button>
              ))}
            </div>
          </div>

          {draft.format === "structured" ? (
            <Field
              label={section === "projects" ? "项目描述 / 背景概述（选填，按段落展示）" : "职责背景 / 概述（选填，按段落展示）"}
              htmlFor={`${baseId}-summary`}
              count={draft.summary.length}
              max={ENTRY_LIMITS.summary}
            >
              <textarea
                id={`${baseId}-summary`}
                className={`${SAAS_INPUT} min-h-[82px] resize-y p-3 text-[13px] leading-relaxed`}
                maxLength={ENTRY_LIMITS.summary}
                placeholder="用一两句话概括项目背景、业务目标或整体架构…"
                value={draft.summary}
                onChange={(event) => patch({ summary: event.target.value })}
              />
            </Field>
          ) : null}

          <Field
            label={meta.bodyLabel[draft.format]}
            htmlFor={`${baseId}-body`}
            count={draft.body.length}
            max={ENTRY_LIMITS.body}
            error={tooLong ? `与概述合计 ${descriptionLength} / ${DESCRIPTION_LIMIT}，已超出后端上限` : undefined}
            hint={draft.format === "paragraph" ? undefined : "每行一条要点，保存后自动按列表展示。"}
          >
            <textarea
              id={`${baseId}-body`}
              className={`${SAAS_INPUT} min-h-[150px] resize-y p-3 text-[13px] leading-relaxed`}
              maxLength={ENTRY_LIMITS.body}
              placeholder={
                draft.format === "paragraph"
                  ? "直接粘贴或撰写完整段落，系统不会强行拆成圆点列表…"
                  : "每行一条，例如：定位并重构核心列表 N+1 查询，接口耗时由 4s 压缩至 200ms…"
              }
              value={draft.body}
              onChange={(event) => patch({ body: event.target.value })}
            />
          </Field>
        </div>
      </div>
    </SideDrawer>
  );
}
