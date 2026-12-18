"use client";

import { useId, useState } from "react";
import SideDrawer from "../ui/overlays";
import { BTN_GHOST, BTN_PRIMARY, SAAS_INPUT } from "../ui/saas-surface";
import { BASICS_LIMITS } from "../../lib/profile-entry-view";
import type { PersonalProfile } from "../../lib/profile-api";
import { Field, FooterHint } from "./profile-fields";

export default function BasicsDrawer({
  basics,
  onClose,
  onSave,
}: {
  basics: PersonalProfile["basics"];
  onClose: () => void;
  onSave: (value: PersonalProfile["basics"]) => void;
}) {
  const baseId = useId();
  const [draft, setDraft] = useState(basics);
  const [touched, setTouched] = useState(false);
  const dirty = touched && JSON.stringify(draft) !== JSON.stringify(basics);
  const blockedReason = !draft.city.trim() || !draft.target.trim() ? "请填写必填项后再保存" : null;

  function patch(next: Partial<PersonalProfile["basics"]>) {
    setDraft((value) => ({ ...value, ...next }));
    setTouched(true);
  }

  return (
    <SideDrawer
      open
      title="编辑基本信息"
      caption={<span className="font-medium text-[#0066ff]">个人背景</span>}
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
                onSave({ ...draft, city: draft.city.trim(), target: draft.target.trim(), summary: draft.summary.trim() });
              }}
              className={`${BTN_PRIMARY} h-[34px] px-4 text-[12.5px] font-medium`}
            >
              保存修改
            </button>
          </div>
        </>
      }
    >
      <div className="grid gap-4">
        <Field label="所在城市" htmlFor={`${baseId}-city`} required count={draft.city.length} max={BASICS_LIMITS.city}>
          <input
            id={`${baseId}-city`}
            className={`${SAAS_INPUT} h-9 px-3`}
            maxLength={BASICS_LIMITS.city}
            value={draft.city}
            onChange={(event) => patch({ city: event.target.value })}
          />
        </Field>
        <Field
          label="求职方向"
          htmlFor={`${baseId}-target`}
          required
          count={draft.target.length}
          max={BASICS_LIMITS.target}
          hint="修改后会用于后续的岗位发现与匹配对照。"
        >
          <input
            id={`${baseId}-target`}
            className={`${SAAS_INPUT} h-9 px-3`}
            maxLength={BASICS_LIMITS.target}
            value={draft.target}
            onChange={(event) => patch({ target: event.target.value })}
          />
        </Field>
        <Field label="职业概况" htmlFor={`${baseId}-summary`} count={draft.summary.length} max={BASICS_LIMITS.summary}>
          <textarea
            id={`${baseId}-summary`}
            className={`${SAAS_INPUT} min-h-[200px] resize-y p-3 text-[13px] leading-relaxed`}
            maxLength={BASICS_LIMITS.summary}
            value={draft.summary}
            onChange={(event) => patch({ summary: event.target.value })}
          />
        </Field>
      </div>
    </SideDrawer>
  );
}
