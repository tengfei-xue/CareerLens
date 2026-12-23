export type PreparationOutputKind = "gap_report" | "skill_recommendations" | "interview_checklist";
export const preparationOutputLabels: Record<PreparationOutputKind, string> = {
  gap_report: "岗位要求与简历经历对照",
  skill_recommendations: "技能提升建议",
  interview_checklist: "准备清单",
};
export type PreparationReportItem = {
  requirement_line: number; requirement: string;
  /* 模型给出的考点标签；旧报告没有就按原始要求展示。 */
  short_title?: string | null; category?: string | null;
  answer_outline?: string[];
  background_status: "related_background" | "not_mentioned";
  related_background: { id: string; title: string }[];
  answer_status?: "has_experience" | "no_experience" | "unsure" | "skipped";
  actions: string[]; citation_ids: string[];
  material_status: "keyword_related" | "model_referenced" | "not_found";
};
export type PreparationOverview = {
  verdict: string; summary: string; strengths: string[]; risks: string[];
};
export type PreparationFollowUp = {
  question: string; answer_outline: string[]; rubric: string;
};
export type PreparationFocusPoint = {
  key: string; category: string; short_title: string;
  requirement_lines: number[];
  background_status: "related_background" | "not_mentioned";
  related_background: { id: string; title: string }[];
  action_steps: string[];
  follow_ups: PreparationFollowUp[];
  citation_ids: string[];
  material_status: "keyword_related" | "model_referenced" | "not_found";
};
export type SuggestedAction = {
  focus_key: string; title: string;
  kind: "gap_check" | "interview_practice";
  estimated_minutes: 15 | 20 | 30;
};
export type PreparationReport = {
  schema_version: "interview-preparation-report-v1";
  method: "local-requirement-outline-v1" | "model-requirement-actions-v1";
  draft_id: string; draft_digest: string;
  sections: { kind: PreparationOutputKind; items: PreparationReportItem[] }[];
  limitations: string[];
  overview?: PreparationOverview;
  focus_points?: PreparationFocusPoint[];
  suggested_actions?: SuggestedAction[];
};

const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Invalid preparation report");
  return value as Record<string, unknown>;
}
function text(value: unknown): value is string { return typeof value === "string" && value.trim().length > 0; }
function texts(value: unknown): value is string[] { return Array.isArray(value) && value.every(text); }

export function parsePreparationReport(value: unknown, verifiedChunks: ReadonlySet<string>): PreparationReport {
  const data = record(value);
  if (data.schema_version !== "interview-preparation-report-v1" ||
      (data.method !== "local-requirement-outline-v1" && data.method !== "model-requirement-actions-v1") ||
      !text(data.draft_id) || !uuid.test(data.draft_id) || !text(data.draft_digest) || !/^[0-9a-f]{64}$/.test(data.draft_digest) ||
      !Array.isArray(data.sections) || data.sections.length < 1 || data.sections.length > 3 ||
      !texts(data.limitations) || !data.limitations.length) throw new Error("Invalid preparation report");
  const kinds = new Set<string>();
  let expectedLines: string | undefined;
  const sections = data.sections.map((raw) => {
    const section = record(raw);
    if (!text(section.kind) || !Object.hasOwn(preparationOutputLabels, section.kind) || kinds.has(section.kind) ||
        !Array.isArray(section.items) || !section.items.length) throw new Error("Invalid preparation sections");
    kinds.add(section.kind);
    const items = section.items.map((rawItem): PreparationReportItem => {
      const item = record(rawItem);
      if (!Number.isSafeInteger(item.requirement_line) || (item.requirement_line as number) < 1 || !text(item.requirement) ||
          !["related_background", "not_mentioned"].includes(String(item.background_status)) ||
          (item.answer_status !== undefined &&
            !["has_experience", "no_experience", "unsure", "skipped"].includes(String(item.answer_status))) ||
          !Array.isArray(item.related_background) || !texts(item.actions) || !item.actions.length ||
          !texts(item.citation_ids) || new Set(item.citation_ids).size !== item.citation_ids.length ||
          !item.citation_ids.every((id) => uuid.test(id) && verifiedChunks.has(id)) ||
          item.material_status !== (item.citation_ids.length
            ? data.method === "model-requirement-actions-v1" ? "model_referenced" : "keyword_related"
            : "not_found") ||
          (item.related_background.length > 0) !== (item.background_status === "related_background"))
        throw new Error("Invalid preparation item");
      const related = item.related_background.map((rawLink) => {
        const link = record(rawLink);
        if (!text(link.id) || !text(link.title)) throw new Error("Invalid background link");
        return { id: link.id, title: link.title };
      });
      const optionalText = (value: unknown, label: string): string | null => {
        if (value === undefined || value === null) return null;
        if (typeof value !== "string") throw new Error(`Invalid preparation ${label}`);
        return value.trim() || null;
      };
      const shortTitle = optionalText(item.short_title, "short_title");
      const category = optionalText(item.category, "category");
      /* 回答思路是可选字段：缺失或不是字符串数组都按「后端没给」处理，
         不因为一个展示字段让整份报告解析失败。 */
      const answerOutline = item.answer_outline === undefined || item.answer_outline === null
        ? [] : Array.isArray(item.answer_outline) && item.answer_outline.length <= 3
          && item.answer_outline.every((entry) => typeof entry === "string" && entry.trim().length > 0)
          ? item.answer_outline.map((entry) => (entry as string).trim()) : null;
      if (answerOutline === null) throw new Error("Invalid preparation answer_outline");
      return { requirement_line: item.requirement_line as number, requirement: item.requirement,
        background_status: item.background_status as PreparationReportItem["background_status"],
        related_background: related, actions: item.actions, citation_ids: item.citation_ids,
        ...(shortTitle ? { short_title: shortTitle } : {}),
        ...(category ? { category } : {}),
        ...(answerOutline.length ? { answer_outline: answerOutline } : {}),
        ...(item.answer_status !== undefined ? { answer_status: item.answer_status as PreparationReportItem["answer_status"] } : {}),
        material_status: item.material_status as PreparationReportItem["material_status"] };
    });
    const lines = items.map((item) => item.requirement_line);
    const signature = JSON.stringify(items.map((item) => [item.requirement_line, item.requirement, item.background_status, item.related_background, item.answer_status]));
    if (new Set(lines).size !== lines.length || (expectedLines !== undefined && expectedLines !== signature))
      throw new Error("Inconsistent preparation coverage");
    expectedLines = signature;
    return { kind: section.kind as PreparationOutputKind, items };
  });
  const optionalOverview = (value: unknown): PreparationOverview | undefined => {
    if (value === undefined || value === null) return undefined;
    const overview = record(value);
    if (!text(overview.verdict) || !text(overview.summary) ||
        !texts(overview.strengths) || !texts(overview.risks) ||
        overview.strengths.length > 4 || overview.risks.length > 4) {
      throw new Error("Invalid preparation overview");
    }
    return { verdict: overview.verdict, summary: overview.summary, strengths: overview.strengths, risks: overview.risks };
  };
  const citations = (value: unknown): string[] => {
    if (!texts(value) || new Set(value).size !== value.length ||
        !value.every((id) => uuid.test(id) && verifiedChunks.has(id))) {
      throw new Error("Invalid preparation citations");
    }
    return value;
  };
  const optionalFocusPoints = (value: unknown): PreparationFocusPoint[] | undefined => {
    if (value === undefined || value === null) return undefined;
    if (!Array.isArray(value) || value.length > 8) throw new Error("Invalid preparation focus points");
    const points = value.map((rawPoint): PreparationFocusPoint => {
      const point = record(rawPoint);
      if (!text(point.key) || !text(point.category) || !text(point.short_title) ||
          !Array.isArray(point.requirement_lines) || !point.requirement_lines.length ||
          !point.requirement_lines.every((line) => Number.isSafeInteger(line) && (line as number) > 0) ||
          !["related_background", "not_mentioned"].includes(String(point.background_status)) ||
          !Array.isArray(point.related_background) || !texts(point.action_steps) || !point.action_steps.length ||
          !Array.isArray(point.follow_ups) || !point.follow_ups.length ||
          !["keyword_related", "model_referenced", "not_found"].includes(String(point.material_status))) {
        throw new Error("Invalid preparation focus point");
      }
      const related = point.related_background.map((rawLink) => {
        const link = record(rawLink);
        if (!text(link.id) || !text(link.title)) throw new Error("Invalid background link");
        return { id: link.id, title: link.title };
      });
      const focusCitations = point.citation_ids === undefined ? [] : citations(point.citation_ids);
      if ((focusCitations.length > 0) !== (point.material_status !== "not_found") ||
          (related.length > 0) !== (point.background_status === "related_background")) {
        throw new Error("Inconsistent preparation focus point");
      }
      const followUps = point.follow_ups.map((rawFollowUp): PreparationFollowUp => {
        const followUp = record(rawFollowUp);
        if (!text(followUp.question) || !texts(followUp.answer_outline) || !followUp.answer_outline.length ||
            followUp.answer_outline.length > 3 || !text(followUp.rubric)) {
          throw new Error("Invalid preparation follow up");
        }
        return { question: followUp.question, answer_outline: followUp.answer_outline, rubric: followUp.rubric };
      });
      return {
        key: point.key, category: point.category, short_title: point.short_title,
        requirement_lines: point.requirement_lines as number[],
        background_status: point.background_status as PreparationFocusPoint["background_status"],
        related_background: related, action_steps: point.action_steps, follow_ups: followUps,
        citation_ids: focusCitations,
        material_status: point.material_status as PreparationFocusPoint["material_status"],
      };
    });
    if (new Set(points.map((point) => point.key)).size !== points.length) {
      throw new Error("Duplicate preparation focus point keys");
    }
    return points;
  };
  const optionalSuggestedActions = (value: unknown, focusPoints: PreparationFocusPoint[] | undefined) => {
    if (value === undefined || value === null) return undefined;
    if (!Array.isArray(value) || value.length > 12) throw new Error("Invalid suggested actions");
    const keys = new Set(focusPoints?.map((point) => point.key) ?? []);
    const titles = new Set<string>();
    const actions = value.map((rawAction): SuggestedAction => {
      const action = record(rawAction);
      if (!text(action.focus_key) || !keys.has(action.focus_key) || !text(action.title) ||
          !["gap_check", "interview_practice"].includes(String(action.kind)) ||
          ![15, 20, 30].includes(action.estimated_minutes as number) ||
          titles.has(action.title.trim())) {
        throw new Error("Invalid suggested action");
      }
      titles.add(action.title.trim());
      return {
        focus_key: action.focus_key, title: action.title,
        kind: action.kind as SuggestedAction["kind"],
        estimated_minutes: action.estimated_minutes as SuggestedAction["estimated_minutes"],
      };
    });
    return actions;
  };
  const overview = optionalOverview(data.overview);
  const focusPoints = optionalFocusPoints(data.focus_points);
  const suggestedActions = optionalSuggestedActions(data.suggested_actions, focusPoints);
  return { schema_version: data.schema_version, method: data.method, draft_id: data.draft_id,
    draft_digest: data.draft_digest, sections, limitations: data.limitations,
    ...(overview ? { overview } : {}),
    ...(focusPoints?.length ? { focus_points: focusPoints } : {}),
    ...(suggestedActions?.length ? { suggested_actions: suggestedActions } : {}) };
}
