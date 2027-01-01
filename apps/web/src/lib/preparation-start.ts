import type { PreparationDeliverable } from "./roles-api.ts";

export type PreparationPreset = "all" | "deep" | "sprint";

export const PREPARATION_PRESETS: Array<{ id: PreparationPreset; label: string }> = [
  { id: "all", label: "全面准备" },
  { id: "deep", label: "一面深挖项目" },
  { id: "sprint", label: "考前冲刺" },
];

const ALL_OUTPUTS: PreparationDeliverable[] = ["gap_report", "skill_recommendations", "interview_checklist"];

export function presetSettings(preset: PreparationPreset): {
  deliverables: PreparationDeliverable[];
  timeBudgetSeconds: 600 | 1200 | 1800;
} {
  if (preset === "deep") return { deliverables: ["interview_checklist"], timeBudgetSeconds: 1200 };
  if (preset === "sprint") return { deliverables: ["gap_report", "interview_checklist"], timeBudgetSeconds: 600 };
  return { deliverables: ALL_OUTPUTS, timeBudgetSeconds: 1200 };
}

export function matchingPreset(settings: ReturnType<typeof presetSettings>): PreparationPreset | null {
  return PREPARATION_PRESETS.find(({ id }) => {
    const preset = presetSettings(id);
    return settings.timeBudgetSeconds === preset.timeBudgetSeconds &&
      settings.deliverables.length === preset.deliverables.length &&
      preset.deliverables.every((item) => settings.deliverables.includes(item));
  })?.id ?? null;
}

export function filterPreparationRoles<T extends { title: string; company: string | null }>(
  roles: readonly T[], query: string,
): T[] {
  const keyword = query.trim().toLocaleLowerCase();
  return keyword ? roles.filter((role) => `${role.company ?? ""} ${role.title}`.toLocaleLowerCase().includes(keyword)) : [...roles];
}

export function draftDateLabel(value: string): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).formatToParts(new Date(value));
  const part = (name: Intl.DateTimeFormatPartTypes) => parts.find((item) => item.type === name)?.value ?? "";
  return `${part("year")}-${part("month")}-${part("day")} ${part("hour")}:${part("minute")}`;
}
