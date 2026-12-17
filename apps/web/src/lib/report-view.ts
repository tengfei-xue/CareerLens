import { createElement, type MouseEvent as ReactMouseEvent, type ReactNode } from "react";
import type { ResearchReport } from "./research-api.ts";
import { experienceFollowupsAvailable } from "./experience-followups.ts";
import { preparationOutputLabels, type PreparationReport, type PreparationReportItem } from "./preparation-report.ts";
import type {
  InterviewExpressionKind,
  InterviewExpressionOutline,
  InterviewExpressions,
} from "./interview-expressions.ts";

type Claim = ResearchReport["body_json"]["claims"][number];
type Citation = ResearchReport["citations"][number];
type PreparationReportSection = PreparationReport["sections"][number];
type LocatorEntry = { label: string; value: string; href?: string };
const interviewExpressionLabels: Record<InterviewExpressionKind, string> = {
  self_introduction: "自我介绍",
  project_story: "项目讲述",
  behavioral_answer: "行为面试回答",
};
const REPORT_SUMMARY_LINE = "mt-3 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-13 text-ink-muted";
/* 分隔点只是排版符号，但它和两边的 13px 说明文字是同一行内容，
   对比度要跟着正文走，不能用控件边界的颜色（3.33:1）。 */
const REPORT_SUMMARY_DOT = "text-ink-muted";

// 概览接口的目标是固定句式，页面上只留岗位名，避免同一句话铺两遍。
function goalSubject(goal: string): string {
  const match = goal.trim().match(/^围绕(.+?)整理本次面试准备内容$/);
  return match ? match[1]!.trim() : goal.trim();
}
const REPORT_TITLE = "mt-2 min-w-0 text-28 leading-[1.15] font-(--weight-title) tracking-[-0.025em] [overflow-wrap:anywhere]";
const REPORT_SUMMARY = "mt-2.5 max-w-[62ch] min-w-0 text-15 leading-[1.6] text-ink-secondary [overflow-wrap:anywhere]";
const REPORT_TITLE_ROW = "mt-2 flex min-w-0 flex-wrap items-center gap-x-4 gap-y-2";
/* 操作区顶端对齐：主操作下面会多出一行结果说明，居中对齐会把「导出」甩到
   说明文字旁边，看起来像是说明的一部分。 */
const REPORT_ACTIONS = "flex min-w-0 flex-wrap items-start gap-x-2 gap-y-2";
const REPORT_EXPORT = "inline-flex items-center gap-1.5 rounded-control border border-line-strong bg-paper px-3 py-[7px] text-13 text-ink hover:bg-surface-row";
const PANEL_TITLE = "text-15 font-semibold";
const REPORT_NOTICE = "block my-4 rounded-control bg-surface-row px-4 py-3 text-13 leading-normal text-ink-secondary";
const REPORT_OUTLINE = "sticky top-[72px] max-h-[calc(100vh-108px)] overflow-y-auto rounded-none border-0 bg-transparent p-0";
const REPORT_OUTLINE_LIST = "mt-3 flex list-none flex-col gap-1.5 border-l border-line pl-0 text-12 leading-[1.5] text-ink-secondary [&_li]:min-w-0 [&_li]:border-l-2 [&_li]:border-l-transparent [&_li]:pl-3 [&_li]:[overflow-wrap:anywhere] [&_a]:text-ink-secondary [&_a]:no-underline hover:[&_a]:text-action-hover";
const CLAIMS_LIST = "m-0 flex list-none flex-col gap-5 p-0";
const CLAIM = "min-w-0 max-w-[72ch] rounded-none border-0 bg-transparent p-0 [scroll-margin-top:calc(var(--topbar-height)+16px)]";
const CLAIM_HEADING = "flex items-center gap-3 text-12 text-ink-muted";
const CLAIM_NUMBER = "font-(--weight-section) text-ink";
const CLAIM_TEXT = "mt-2.5 min-w-0 text-14 leading-[1.7] text-ink [overflow-wrap:anywhere]";
const CLAIM_TEXT_EXCERT = `${CLAIM_TEXT} whitespace-pre-wrap text-12 text-ink-secondary`;
const CLAIM_FOLD = "mt-2 min-w-0 [&>summary]:w-fit [&>summary]:cursor-pointer [&>summary]:text-12 [&>summary]:text-ink-muted hover:[&>summary]:text-ink open:[&>summary]:mb-2";
const LINK_ACTION = "border-0 bg-none px-0 py-1 min-h-0 text-action-text text-12 font-semibold hover:text-action-hover hover:underline hover:underline-offset-3";
const META_GRID = "grid grid-cols-[max-content_minmax(0,1fr)] gap-x-5 gap-y-1 items-baseline [&>div]:contents [&_dt]:text-12 [&_dt]:text-ink-muted [&_dt]:whitespace-nowrap [&_dd]:m-0 [&_dd]:font-mono [&_dd]:text-12 [&_dd]:text-ink-secondary [&_dd]:[overflow-wrap:anywhere]";
/* The report is a reading page, so it is built from separate white regions on
   the grey canvas instead of one very long card: a page head, a sticky
   section strip, one region per section and a page-level footnote. */
const REPORT_PAGE = "grid min-w-0 gap-6";
const REPORT_HEAD = "min-w-0";
const REPORT_BLOCK = "min-w-0 rounded-card bg-paper px-6 py-6 md:px-8 md:py-7";
const REPORT_NAV = "sticky top-0 z-10 -mx-2 flex min-w-0 flex-wrap items-stretch gap-x-6 border-b border-line bg-canvas px-2";
/* 这几项是页内跳转，点了会滚动到对应章节，必须一眼看得出能点。
   原来用灰色正文色，和旁边不可点的说明文字没有区别，用户不会去点。 */
const REPORT_NAV_ITEM = "inline-flex shrink-0 items-center border-b-2 border-transparent py-2.5 text-14 whitespace-nowrap text-action-text no-underline transition-colors hover:border-action hover:text-action-hover";
const REPORT_FOOTNOTE = "min-w-0 px-1";
const REPORT_READING = "grid min-w-0 items-start gap-x-12 gap-y-7";
const REPORT_READING_WITH_OUTLINE = `${REPORT_READING} grid-cols-[minmax(0,200px)_minmax(0,1fr)] max-lg:grid-cols-1`;
const REPORT_MAIN = "min-w-0";
const REPORT_SECTION_TITLE = "m-0 mb-4 text-20 leading-[1.25] font-(--weight-section) tracking-[-0.02em] text-ink";
const PREPARATION_RESULTS = "m-0 min-w-0";
const PREPARATION_RESULT = "m-0 [scroll-margin-top:20px]";
const PREPARATION_RESULT_HEADING = "flex items-baseline justify-between gap-4 pb-1 [&_h2]:m-0 [&_h2]:text-20 [&_h2]:leading-[1.25] [&_h2]:font-(--weight-section) [&_h2]:tracking-[-0.02em] [&>span]:whitespace-nowrap [&>span]:text-12 [&>span]:text-ink-secondary max-md:flex-col max-md:items-start max-md:gap-1";
const PREPARATION_ITEMS = "m-0 grid list-none grid-cols-1 p-0";
const PREPARATION_ITEM = "grid grid-cols-[28px_minmax(0,1fr)] gap-x-4 border-b border-line-quiet py-3 last:border-b-0 [overflow-wrap:anywhere]";
/* 分隔线和上下留白都归 li：details 是 li 的唯一子元素，自己再画一条会和 li 的那条叠在一起。 */
const EXPRESSION_ITEM = "min-w-0 [overflow-wrap:anywhere]";
/* 分隔线只画在条目上：details 是 li 的唯一子元素，两层各画一条会叠在同一位置。 */
const EXPRESSION_LIST = "m-0 grid list-none grid-cols-1 p-0 [&>li]:border-b [&>li]:border-line-quiet [&>li]:py-3 [&>li]:last:border-b-0";
/* 这一行是整块可点开的控件，不是一行标题：悬停有底色，箭头用强调色，
   点开区域延伸到文字两侧，右侧不再留一大段点不动的空白。 */
const EXPRESSION_SUMMARY = "group -mx-2 flex min-w-0 cursor-pointer list-none items-center gap-x-4 gap-y-1 rounded-control px-2 py-2 hover:bg-surface-row marker:content-none [&::-webkit-details-marker]:hidden";
const EXPRESSION_CHEVRON = "flex-none text-14 leading-none text-action-text transition-transform group-hover:text-action-hover";
/* 原文和空状态都是这一条练习的上下文，用同一块浅底圈出来，
   不再和正文混成一片没有边界的灰字。 */
const EXPRESSION_CONTEXT = "mt-2 min-w-0 rounded-control bg-surface-row px-4 py-3 text-13 leading-[1.6] text-ink-secondary";
const EXPRESSION_FOLD = "mt-2 min-w-0 [&>summary]:flex [&>summary]:min-h-7 [&>summary]:w-fit [&>summary]:cursor-pointer [&>summary]:list-none [&>summary]:items-center [&>summary]:gap-1.5 [&>summary]:text-12 [&>summary]:font-(--weight-control) [&>summary]:text-action-text [&>summary]:marker:content-none hover:[&>summary]:text-action-hover open:[&>summary]:mb-2 [&>summary::-webkit-details-marker]:hidden";
const EXPRESSION_FOLD_CHEVRON = "flex-none text-12 leading-none transition-transform";
const EXPRESSION_CAPTION = "mt-1.5 mb-4 max-w-[72ch] text-13 leading-[1.6] text-ink-muted";
const PREPARATION_REQUIREMENT = "flex min-w-0 items-baseline gap-3 max-md:flex-wrap max-md:[&_h3]:flex-basis-[calc(100%-32px)]";
const PREPARATION_LINE = "text-12 text-ink-secondary tabular-nums";
const PREPARATION_BACKGROUND = "shrink-0 text-11 text-ink-muted max-md:ml-8";
const PREPARATION_ITEM_BODY = "min-w-0";
/* 准备清单和建议就是这份报告的正文：默认展开，用户不必逐条点开才知道报告写了什么。
   仍保留折叠能力，但摘要行只说明这里有什么，不要求用户先点击。 */
/* A disclosure is a control, so its summary carries the accent rather than the
   muted ink used for the explanatory text beside it. */
const PREPARATION_DISCLOSURE = "mt-2 min-w-0 [&>summary]:flex [&>summary]:min-h-7 [&>summary]:w-fit [&>summary]:cursor-pointer [&>summary]:list-none [&>summary]:items-center [&>summary]:gap-1.5 [&>summary]:text-12 [&>summary]:font-(--weight-control) [&>summary]:text-action-text [&>summary]:marker:content-none hover:[&>summary]:text-action-hover open:[&>summary]:mb-2 [&>summary::-webkit-details-marker]:hidden";
const PREPARATION_DISCLOSURE_CHEVRON = "prep-chevron flex-none text-14 leading-none transition-transform";
const PREPARATION_BACKGROUND_TEXT = "mt-1.5 mb-3 text-12 leading-[1.6] text-ink-muted";
/* 一条要求下面有两组内容（准备清单、对照建议）。只有浅灰小标题把它们分开时，
   两组读起来是同一段文字；给每组一块浅底 + 内边距，边界一眼可见。 */
const PREPARATION_GROUP = "mt-3 first:mt-0 rounded-control bg-surface-row px-4 py-3";
const PREPARATION_GROUP_LABEL = "m-0 mb-2 text-12 font-(--weight-control) text-ink-secondary";
const PREPARATION_ACTIONS = "m-0 list-none p-0 text-13 leading-[1.7] [&_li+li]:mt-1";
/* 准备清单是阅读内容，不是待办控件：这里用编号而不是方框。
   此前每项前面画一个 12px 的描边方块，看上去像可以勾选的复选框，
   实际点不动（aria-hidden 的纯装饰），用户会以为页面坏了。 */
const PREPARATION_CHECK = "m-0 list-none p-0 text-13 leading-[1.7] [&_li+li]:mt-1 [&_li]:grid [&_li]:grid-cols-[18px_minmax(0,1fr)] [&_li]:gap-x-2.5";
const PREPARATION_CHECK_NUMBER = "text-12 leading-[1.7] tabular-nums text-ink-muted";
const PREPARATION_CHECK_BODY = "min-w-0 [&_p+p]:mt-1 [&_strong]:font-(--weight-control) [&_strong]:text-ink";

/* 模型输出的清单条目会把"自问：…完成检查：…"写进同一句话，用户得自己从一段文字里
   拆出两件事。这里只在展示层按前缀拆成两行，数据与接口都不变；没有这两个前缀的
   条目原样输出。
   原来要求条目必须含「自问：」才拆，结果只有「完成检查：」的条目（实测 02 条第 2 项、
   04 条第 1 项）没拆，标签埋在句子里，和旁边拆过的条目不是一个样子。 */
function checklistBody(action: string) {
  const parts = action.split(/(?=自问：|完成检查：)/).map((part) => part.trim()).filter(Boolean);
  const labelled = parts.filter((part) => part.startsWith("自问：") || part.startsWith("完成检查："));
  if (!labelled.length) return action;
  return createElement("div", { className: PREPARATION_CHECK_BODY },
    parts.map((part, index) => {
      const label = part.startsWith("自问：") ? "自问：" : part.startsWith("完成检查：") ? "完成检查：" : null;
      return createElement("p", { key: index, className: "m-0" },
        label ? createElement("strong", null, label) : null,
        label ? part.slice(label.length) : part);
    }));
}
const PREPARATION_MATERIALS = "mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-12 text-ink-secondary";
const CITATION_QUOTE = "mt-2 min-w-0 text-12 leading-[1.65] whitespace-pre-wrap text-ink-secondary [overflow-wrap:anywhere]";

function exportMenu(onExport?: (format: "markdown" | "print") => void) {
  if (!onExport) return null;
  const choose = (format: "markdown" | "print") => (event: ReactMouseEvent<HTMLButtonElement>) => {
    event.currentTarget.closest("details")?.removeAttribute("open");
    onExport(format);
  };
  return createElement("details", { className: "relative [&>summary]:list-none [&>summary]:cursor-pointer [&>summary]:marker:content-none [&>summary::-webkit-details-marker]:hidden" },
    createElement("summary", { className: REPORT_EXPORT }, "导出"),
    /* 这份菜单挂在页头里，而页头下面紧跟着一条吸顶的目录条。两者同为 z-10 时，
       DOM 靠后的目录条会盖住菜单，鼠标点不到「导出 Markdown」和「打印」。
       浮层必须高于页内吸顶条，所以单独抬到 z-20（仍在抽屉 z-30 之下）。 */
    createElement("div", { className: "absolute left-0 top-full z-20 mt-1 grid min-w-[168px] gap-1 rounded-card border border-line bg-paper p-1 shadow-(--shadow-float) sm:left-auto sm:right-0" },
      createElement("button", { className: "rounded-control px-3 py-2 text-left text-13 text-ink hover:bg-surface-row", type: "button", onClick: choose("markdown") }, "导出 Markdown"),
      createElement("button", { className: "rounded-control px-3 py-2 text-left text-13 text-ink hover:bg-surface-row", type: "button", onClick: choose("print") }, "打印")));
}

// Pure presentational component, written without JSX so the repository's
// `node --experimental-strip-types --test` runner can render it directly.
// It performs no data fetching and treats every server string as untrusted text.
export default function ReportView({ report, taskId, onOpenEvidence, preparationAction, secondaryActions, onExport }: {
  report: ResearchReport;
  taskId?: string | null;
  onOpenEvidence?: (claimId: string) => void;
  preparationAction?: ReactNode;
  secondaryActions?: ReactNode;
  onExport?: (format: "markdown" | "print") => void;
}) {
  const { goal, claims, unknowns, preparation } = report.body_json;
  const interviewExpressions = report.interview_expressions;
  const excerptsOnly = report.body_json.adapter === "deterministic-copy-v1";
  const requirementCount = preparation?.sections[0]?.items.length ?? 0;
  const itemLabel = excerptsOnly ? "摘录" : "结论";
  const contentLabel = excerptsOnly ? "资料摘录" : "准备内容";
  const longExcerpt = (claim: Claim) => claim.type === "fact" && claim.review_status === "verified" && claim.text.length > 400;
  const conclusions = claims.filter((claim) => !longExcerpt(claim));
  const sourceExcerpts = claims.filter(longExcerpt);
  /* 页头左边是标题、右边是操作。右边那句结果说明比标题长得多，
     用 auto 列会把左边挤到只剩一个字宽，标题被折成一列竖排。
     这里让右边按内容换行、左边保住一个可读的最小宽度。 */
  const header = createElement("header", { className: "grid min-w-0 grid-cols-[minmax(16rem,1fr)_minmax(0,auto)] items-end gap-x-10 gap-y-5 max-lg:grid-cols-1" },
    createElement("div", { className: "min-w-0" },
      createElement("p", { className: "sr-only" }, excerptsOnly && !preparation ? "资料摘录整理" : "面试报告", ` · 本次准备目标：${goal}`),
      createElement("div", { className: REPORT_TITLE_ROW },
        createElement("h1", { className: REPORT_TITLE, id: "report-heading" }, excerptsOnly && !preparation ? "资料摘录整理" : goalSubject(goal))),
      preparation || claims.length === 0 ? null : createElement("p", { className: REPORT_SUMMARY }, excerptsOnly
        ? `本次整理了 ${claims.length} 条相关资料原文，不是岗位能力诊断，不代表你已经掌握。`
        : `${claims.length} 条准备内容，可逐条核对引用出处。`),
      (() => {
        const parts: ReactNode[] = [];
        if (preparation) {
          const withSources = preparation.sections[0].items.filter((item) => item.citation_ids.length > 0).length;
          parts.push(`共 ${requirementCount} 项岗位要求`);
          if (withSources) parts.push(`${withSources} 项有参考资料`);
          parts.push(`${report.citations.length} 条引用`);
        } else {
          parts.push(`${claims.length} 条内容`, `${report.citations.length} 条引用`);
        }
        return createElement("p", { className: REPORT_SUMMARY_LINE }, parts.flatMap((part, index) => index === 0
          ? [part]
          : [createElement("span", { key: `dot-${index}`, className: REPORT_SUMMARY_DOT, "aria-hidden": "true" }, "·"), part]));
      })()),
    createElement("div", { className: REPORT_ACTIONS },
      preparation ? preparationAction ?? null : null,
      preparation ? secondaryActions : null,
      exportMenu(onExport)));

  // A preparation report already labels every requirement with its background
  // status, so the same lines would otherwise be listed a second time here.
  const unresolved = unknowns.length > 0 && !preparation
    ? createElement("aside", { className: "min-w-0 rounded-none border-0 bg-transparent p-0", id: "report-unknowns", "aria-label": "尚未确认" },
      createElement("div", { className: "flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 pb-1" },
        createElement("h2", { className: "m-0 text-20 font-(--weight-section) leading-[1.25] tracking-[-0.02em] text-ink" }, "尚未确认"),
        createElement("span", { className: "text-12 tabular-nums text-ink-muted" }, `${unknowns.length} 项`)),
      createElement("p", { className: "mt-2 mb-0 max-w-[76ch] text-13 leading-[1.6] text-ink-muted [overflow-wrap:anywhere]" }, "没找到依据，不代表你不会。"),
      createElement("ol", { className: "m-0 mt-1 grid list-none grid-cols-1 p-0 [&>li]:grid [&>li]:grid-cols-[2rem_minmax(0,1fr)] [&>li]:gap-x-2 [&>li]:border-b [&>li]:border-line-quiet [&>li]:py-2.5 [&>li]:text-13 [&>li]:leading-[1.6] [&>li]:text-ink-secondary [&>li]:last:border-b-0" },
        unknowns.map((item, index) => createElement("li", { key: `${index}-${item}` },
          createElement("span", { className: "flex-none tabular-nums text-12 text-ink-muted" }, String(index + 1).padStart(2, "0")),
          createElement("span", { className: "min-w-0 [overflow-wrap:anywhere]" }, item)))))
    : null;

  const empty = claims.length === 0 && !preparation
    ? createElement("p", { className: REPORT_NOTICE }, "当前没有可核验的内容；可以先检查引用资料或完善个人背景。")
    : null;

  const outline = conclusions.length > 3
    ? createElement("nav", { className: REPORT_OUTLINE, "aria-label": `${itemLabel}目录` },
      createElement("h2", { className: PANEL_TITLE }, `${itemLabel}目录`),
      createElement("ol", { className: REPORT_OUTLINE_LIST }, conclusions.map((claim, index) => createElement("li", { key: claim.id },
        createElement("a", { href: `#claim-${index + 1}`, className: "flex gap-2" },
          createElement("span", { className: "flex-none text-ink-muted tabular-nums" }, String(index + 1).padStart(2, "0")),
          createElement("span", { className: "min-w-0" }, outlineText(claim.text)))))))
    : null;

  const body = createElement("ol", { className: CLAIMS_LIST }, conclusions.map((claim, index) =>
    createElement("li", { key: claim.id, id: `claim-${index + 1}` }, claimArticle(claim, index, report.citations, onOpenEvidence, excerptsOnly))));

  const excerpts = sourceExcerpts.length
    ? createElement("details", { className: "mt-6 [&>summary]:w-fit [&>summary]:cursor-pointer [&>summary]:text-12 [&>summary]:text-ink-muted hover:[&>summary]:text-ink open:[&>summary]:mb-4" },
      createElement("summary", null, `资料原文摘录（${sourceExcerpts.length} 条，未作为结论）`),
      createElement("p", { className: "mb-3 mt-2 text-12 leading-[1.6] text-ink-muted" }, "以下为来源原文拷贝，保留用于核对；它们不是岗位能力诊断或准备建议。"),
      createElement("ol", { className: CLAIMS_LIST }, sourceExcerpts.map((claim) =>
        createElement("li", { key: claim.id }, claimArticle(claim, claims.indexOf(claim), report.citations, onOpenEvidence, excerptsOnly)))))
    : null;

  const hasContent = conclusions.length > 0 || sourceExcerpts.length > 0 || Boolean(unresolved) || Boolean(empty);
  const navigation = createElement("nav", { className: REPORT_NAV, "aria-label": "报告内容" },
    preparation ? createElement("a", { className: REPORT_NAV_ITEM, href: "#report-requirements" }, "岗位要求") : null,
    interviewExpressions ? createElement("a", { className: REPORT_NAV_ITEM, href: "#report-expressions" }, "面试表达") : null,
    hasContent ? createElement("a", { className: REPORT_NAV_ITEM, href: "#report-evidence" }, "资料与引用") : null);
  const preparationParts = preparation ? preparationSections(report, onOpenEvidence) : null;
  const preparationBlock = preparationParts
    ? createElement("section", { className: `${REPORT_BLOCK} [scroll-margin-top:72px]`, id: "report-requirements", "aria-label": "岗位要求与准备建议" }, preparationParts.requirementSection)
    : null;
  const expressionBlock = interviewExpressions
    ? createElement("section", { className: `${REPORT_BLOCK} [scroll-margin-top:72px]`, id: "report-expressions" },
      interviewExpressionSection(interviewExpressions, experienceFollowupsAvailable(report)))
    : null;
  const contentBlock = createElement("section", {
    className: `${REPORT_BLOCK} [scroll-margin-top:72px]`,
    id: "report-evidence",
    ...(conclusions.length || !preparation ? { "aria-labelledby": "report-content-heading" } : { "aria-label": "引用与原文摘录" }),
  },
    createElement("div", { className: outline ? REPORT_READING_WITH_OUTLINE : REPORT_READING, id: "report-content" },
      outline ? createElement("aside", { className: "min-w-0 max-lg:order-2" }, outline) : null,
      createElement("div", { className: REPORT_MAIN },
        conclusions.length || !preparation ? createElement("h2", { className: REPORT_SECTION_TITLE, id: "report-content-heading" }, "资料与引用") : null,
        empty, body, unresolved, excerpts)));
  return createElement("div", { className: REPORT_PAGE },
    createElement("div", { className: REPORT_HEAD, role: "article", "aria-labelledby": "report-heading" }, header),
    navigation,
    preparationBlock,
    expressionBlock,
    hasContent ? contentBlock : null,
    preparationParts ? preparationParts.methodNote : null);
}

/* Publication provenance is audit data, not report content. It is rendered by the
   report page inside its single technical appendix instead of as a second
   collapsed block at the end of the report body. */
export function publicationMetaRows(report: ResearchReport): Array<[label: string, value: string]> {
  const publication = report.publication;
  if (!publication) return [];
  return [
    ["发布操作", publication.operation_id],
    ["结果摘要", publication.result_sha256],
    ["回读摘要", publication.readback_sha256],
  ];
}

export function exportReportMarkdown(report: ResearchReport): string {
  const excerptsOnly = report.body_json.adapter === "deterministic-copy-v1";
  const preparation = report.body_json.preparation;
  const sections = [preparation ? "# 面试报告" : excerptsOnly ? "# 资料摘录整理" : "# 面试报告", "", "## 本次准备目标", "", markdownInline(report.body_json.goal), ""];
  if (excerptsOnly && !preparation) sections.push("本文件仅整理相关资料原文，不是岗位能力诊断、个性化提升建议或完整面试清单，也不代表用户已经掌握。", "");
  if (preparation) {
    if (!preparation.sections[0].items.some((item) => item.citation_ids.length > 0)) {
      sections.push("这次没有资料覆盖岗位要求，所以没有生成引用；这不代表你不会。可以在资料库补充资料后，用相同岗位重新准备。", "");
    }
    sections.push(...preparation.limitations.map((item) => `- ${markdownInline(item)}`), "");
    for (const section of preparation.sections) {
      sections.push(`## ${preparationOutputLabels[section.kind]}`, "");
      for (const item of section.items) {
        sections.push(`### ${item.requirement_line}. ${markdownInline(item.requirement)}`, "",
          item.background_status === "related_background"
            ? `关联经历：${item.related_background.map((entry) => markdownInline(entry.title)).join("、")}`
            : preparationBackgroundText(item), "",
          ...item.actions.map((action) => `${section.kind === "interview_checklist" ? "- [ ]" : "-"} ${markdownInline(action)}`),
          "", item.citation_ids.length ? `${item.material_status === "model_referenced" ? "参考资料引用" : "关键词相关引用"}：${item.citation_ids.map((id) => markdownInline(id)).join("、")}` : "相关资料：待补充", "");
      }
    }
  }
  if (report.interview_expressions) {
    sections.push(...interviewExpressionMarkdown(report.interview_expressions));
  }
  sections.push(excerptsOnly ? "## 资料摘录" : "## 准备内容", "");
  if (report.publication) {
    sections.push(
      "## Publication provenance", "",
      `- 发布操作：${markdownInline(report.publication.operation_id)}`,
      `- 结果摘要：${markdownInline(report.publication.result_sha256)}`,
      `- 回读摘要：${markdownInline(report.publication.readback_sha256)}`, "",
    );
  }
  if (report.body_json.claims.length === 0) {
    sections.push("当前没有可核验的结论。", "");
  }
  for (const [index, claim] of report.body_json.claims.entries()) {
    sections.push(`### ${excerptsOnly ? "摘录" : "结论"} ${index + 1}（${markdownInline(claim.type)} · ${markdownInline(claim.review_status)}）`, "", markdownInline(claim.text), "");
    const citations = citedBy(claim, report.citations);
    for (const [citationIndex, citation] of citations.entries()) {
      sections.push(`**证据 ${citationIndex + 1}**`, "",
        `- 来源 ID：${markdownInline(citation.source_id)}`,
        `- 来源版本：${markdownInline(citation.source_version_id)}`);
      for (const entry of locatorEntries(citation.locator_json)) {
        if (entry.href) sections.push(`- ${markdownInline(entry.label)}：[${markdownInline(entry.value)}](${entry.href})`);
        else sections.push(`- ${markdownInline(entry.label)}：${markdownInline(entry.value)}`);
      }
      sections.push("", ...markdownText(citation.quote).split("\n").map((line) => `> ${line}`), "");
    }
  }
  if (report.body_json.unknowns.length > 0) {
    sections.push("## 尚未确认", "", ...report.body_json.unknowns.map((item) => `- ${markdownInline(item)}`), "");
  }
  return `${sections.join("\n").trimEnd()}\n`;
}

function preparationSections(report: ResearchReport, onOpenEvidence?: (claimId: string) => void) {
  const preparation = report.body_json.preparation!;
  const referencedCount = preparation.sections[0].items.filter((item) => item.citation_ids.length > 0).length;
  const uncovered = [...new Set(preparation.sections.flatMap((section) => section.items
    .filter((item) => item.citation_ids.length === 0)
    .map((item) => item.requirement.trim().replace(/[。；;]+$/, ""))))];
  const sourceHref = (() => {
    const params = new URLSearchParams();
    if (report.role_id) params.set("roleId", report.role_id);
    // 资料库只用 gap 在岗位方向里挑一个预填主题，塞整句要求会让链接长到不可读。
    // 取每条要求的第一个小句并截断，保留可检索的关键词即可。
    if (uncovered.length) params.set("gap", uncovered.slice(0, 2).map(gapKeyword).join(" "));
    const query = params.toString();
    return query ? `/sources?${query}` : "/sources";
  })();
  const missingNotice = referencedCount === 0
    ? createElement("div", { className: REPORT_NOTICE },
      "这次没有资料覆盖岗位要求，所以没有生成引用；这不代表你不会。重新准备时，系统会先自动查找并换上更匹配的资料。",
      createElement("a", {
        className: "ml-1.5 inline-flex min-h-7 items-center text-12 font-semibold text-action-text no-underline hover:underline",
        href: report.role_id ? `/research/new?roleId=${encodeURIComponent(report.role_id)}` : sourceHref,
      }, "用匹配资料重新准备"))
    : null;
  const requirements = new Map<number, { item: PreparationReportItem; groups: Array<{ kind: PreparationReportSection["kind"]; actions: string[] }> }>();
  for (const section of preparation.sections) {
    for (const item of section.items) {
      const entry = requirements.get(item.requirement_line) ?? { item, groups: [] };
      entry.groups.push({ kind: section.kind, actions: item.actions });
      requirements.set(item.requirement_line, entry);
    }
  }
  const requirementList = createElement("ol", { className: PREPARATION_ITEMS },
    [...requirements.values()].map(({ item, groups }) =>
      createElement("li", { key: item.requirement_line }, preparationRequirementItem(item, groups))));

  const requirementSection = createElement("section", {
    className: PREPARATION_RESULT,
    id: "preparation-gap_report",
    "aria-labelledby": "preparation-heading",
  },
    createElement("div", { className: PREPARATION_RESULT_HEADING },
      createElement("h2", { id: "preparation-heading" }, "岗位要求与准备建议")),
    sectionSourceLine(report, preparation.sections[0]),
    missingNotice,
    requirementList);

  /* This is a disclosure about how the whole report was produced, not part of
     the requirement list, so the report renders it as a page-level footnote. */
  const methodNote = createElement("details", { className: `${REPORT_FOOTNOTE} [&[open]_.footnote-chevron]:rotate-90` },
    createElement("summary", { className: "flex min-h-7 w-fit cursor-pointer list-none items-center gap-1.5 text-13 text-ink-muted [&::-webkit-details-marker]:hidden hover:text-ink open:mb-3" },
      createElement("span", { className: "footnote-chevron flex-none text-14 leading-none transition-transform", "aria-hidden": true }, "›"),
      createElement("span", null, "本次内容的生成方式与限制")),
    createElement("ul", { className: "m-0 max-w-[76ch] list-disc pl-5 text-13 leading-[1.7] text-ink-secondary" },
      preparation.limitations.map((item, index) => createElement("li", { key: index }, item))));

  return { requirementSection, methodNote };
}

function preparationRequirementItem(
  item: PreparationReportItem,
  groups: Array<{ kind: PreparationReportSection["kind"]; actions: string[] }>,
) {
  const checklist = groups.filter((group) => group.kind === "interview_checklist").flatMap((group) => group.actions);
  const notes = groups.filter((group) => group.kind !== "interview_checklist");
  // 条目标签已经说明"有关联经历/已补充经历"，这里只补充用户真正需要的信息：
  // 关联到哪段经历。没有关联经历时不重复解释标签的含义。
  const backgroundText = item.related_background.length
    ? `关联经历：${item.related_background.map((entry) => entry.title).join("、")}`
    : null;
  const checklistNode = checklist.length
    ? createElement("div", { className: PREPARATION_GROUP },
      createElement("p", { className: PREPARATION_GROUP_LABEL }, "准备清单"),
      createElement("ol", { className: PREPARATION_CHECK },
        checklist.map((action, index) => createElement("li", { key: index },
          createElement("span", { className: PREPARATION_CHECK_NUMBER, "aria-hidden": true }, `${index + 1}.`),
          createElement("span", null, checklistBody(action))))))
    : null;
  const noteNodes = notes.map((group) => createElement("div", { key: group.kind, className: PREPARATION_GROUP },
    createElement("p", { className: PREPARATION_GROUP_LABEL }, preparationOutputLabels[group.kind]),
    createElement("ol", { className: PREPARATION_ACTIONS },
      group.actions.map((action, index) => createElement("li", { key: index }, action)))));
  const actionCount = checklist.length + notes.reduce((sum, group) => sum + group.actions.length, 0);
  const contentNode = actionCount
    ? createElement("details", { className: `${PREPARATION_DISCLOSURE} [&[open]_.prep-chevron]:rotate-90`, open: true },
      createElement("summary", null,
        createElement("span", null, `准备清单与建议 · ${actionCount} 项`),
        createElement("span", { className: PREPARATION_DISCLOSURE_CHEVRON, "aria-hidden": true }, "›")),
      checklistNode,
      ...noteNodes)
    : null;
  return createElement("div", { className: "border-b border-line-quiet py-4 last:border-b-0" },
    createElement("div", { className: PREPARATION_REQUIREMENT },
      createElement("span", { className: PREPARATION_LINE }, String(item.requirement_line).padStart(2, "0")),
      createElement("h3", { className: "m-0 min-w-0 text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em] text-ink [overflow-wrap:anywhere]" }, item.requirement),
      /* 蓝色只表示可以点。这个状态标签点不动，用绿色：它回答的是「这条有底」，
         不是「点这里」。之前涂成蓝色，用户会当成入口去点。 */
      createElement("span", { className: `${PREPARATION_BACKGROUND} ${item.background_status === "related_background" || item.answer_status === "has_experience" ? "text-success" : ""}` }, preparationBackgroundLabel(item))),
    createElement("div", { className: PREPARATION_ITEM_BODY },
      backgroundText
        ? createElement("p", { className: "mt-1.5 mb-0 text-12 leading-[1.6] text-ink-muted [overflow-wrap:anywhere]" }, backgroundText)
        : null,
      contentNode));
}

/* One requirement block often shares a single source across every line. Listing
   its excerpts once above the list keeps the section readable instead of
   repeating the same links under each requirement. */
function sectionSourceLine(report: ResearchReport, section: PreparationReportSection) {
  const lines = new Set(section.items.flatMap((item) => item.citation_ids));
  if (!lines.size) return null;
  const seen = new Set<string>();
  const claims = report.body_json.claims.filter((claim) => {
    if (!claim.citation_ids.some((id) => lines.has(id)) || seen.has(claim.id)) return false;
    seen.add(claim.id);
    return true;
  });
  if (!claims.length) return null;
  const referenced = section.items.some((item) => item.material_status === "model_referenced");
  return createElement("div", { className: `${PREPARATION_MATERIALS} mb-3` },
    createElement("span", { key: "label" }, referenced ? "本页参考资料" : "关键词相关资料"),
    createElement("a", { key: "refs", className: LINK_ACTION, href: "#report-evidence" }, `${claims.length} 条引用`));
}

function interviewExpressionSection(value: InterviewExpressions, followupsOnPage = false) {
  return createElement("section", {
    className: PREPARATION_RESULTS,
    id: "interview-expressions",
    "aria-labelledby": "interview-expressions-heading",
  },
  createElement("div", { className: PREPARATION_RESULT_HEADING },
    createElement("div", null,
      createElement("h2", { id: "interview-expressions-heading" }, "面试表达"),
      createElement("span", { className: "sr-only" }, `围绕 ${value.role_title}`),
      createElement("p", { className: EXPRESSION_CAPTION }, "先核对原文，再按提纲补充自己的职责、取舍和结果。"))),
  createElement("ol", { className: EXPRESSION_LIST },
    value.outlines.map((outline, index) => createElement("li", { key: outline.kind },
      interviewExpressionItem(outline, followupsOnPage, index)))));
}

function interviewExpressionItem(outline: InterviewExpressionOutline, followupsOnPage: boolean, index = 0) {
  const label = interviewExpressionLabels[outline.kind];
  return createElement("details", { className: `${EXPRESSION_ITEM} [&[open]_.expr-chevron]:rotate-90 [&[open]_.expr-fold-chevron]:rotate-90`, open: index === 0 },
    createElement("summary", { className: EXPRESSION_SUMMARY },
      createElement("span", { className: "flex min-w-0 flex-1 flex-wrap items-baseline gap-x-3 gap-y-1" },
        createElement("h3", { className: "m-0 text-16 font-(--weight-section) leading-[1.35] tracking-[-0.012em] text-ink" }, label),
        createElement("span", { className: PREPARATION_BACKGROUND },
          outline.kind === "behavioral_answer" ? "对应岗位要求" : "个人表达"),
        createElement("span", { className: "text-11 text-ink-muted" }, `${outline.prompts.length} 条练习提示`)),
      createElement("span", { className: `expr-chevron ${EXPRESSION_CHEVRON}`, "aria-hidden": true }, "›")),
    createElement("article", { className: "mt-1 px-2" },
      outline.requirement
        ? createElement("p", { className: "mt-2 mb-0 text-13 leading-[1.6] text-ink-secondary [overflow-wrap:anywhere]" },
          createElement("strong", { className: "font-(--weight-control) text-ink" }, `要求 ${String(outline.requirement.line).padStart(2, "0")}`),
          ` · ${outline.requirement.text}`)
        : null,
      outline.source
        ? createElement("details", { className: EXPRESSION_FOLD },
          createElement("summary", null,
            createElement("span", { className: `expr-fold-chevron ${EXPRESSION_FOLD_CHEVRON}`, "aria-hidden": true }, "›"),
            createElement("span", null, `${outline.source.origin === "profile" ? "个人背景原文" : "你的自述"} · ${outline.source.label}`)),
          createElement("blockquote", { className: `${CITATION_QUOTE} border-l-2 border-line pl-3` }, outline.source.excerpt))
        : interviewExpressionEmptyState(outline.kind, followupsOnPage),
      createElement("div", { className: PREPARATION_GROUP },
        createElement("p", { className: PREPARATION_GROUP_LABEL }, "练习提示"),
        createElement("ol", { className: PREPARATION_CHECK },
          outline.prompts.map((prompt, promptIndex) => createElement("li", { key: promptIndex },
            createElement("span", { className: PREPARATION_CHECK_NUMBER, "aria-hidden": true }, `${promptIndex + 1}.`),
            createElement("span", null, prompt)))))));
}

function interviewExpressionEmptyState(kind: InterviewExpressionKind, followupsOnPage: boolean) {
  /* 这段话原来固定写「或在本页下方补充这段经历」，但页面下方那张补充表单只在
     本次准备确实追问了经历时才渲染。没有表单时这句话指向一个不存在的入口，
     用户照着找半天找不到。所以入口在不在，文案必须跟着变。 */
  const message = kind === "self_introduction"
    ? "还没有可用的个人背景原文。完善个人背景后，再回来完善自我介绍。"
    : kind === "project_story"
      ? "还没有可用的项目经历原文。补充个人背景中的项目经历后，再回来完善项目讲述。"
      : followupsOnPage
        ? [
          "还没有你的补充说明。先按下面的问题练习，",
          createElement("a", {
            key: "followups",
            className: "ml-1 inline-flex min-h-7 items-center font-(--weight-control) text-action-text no-underline hover:underline",
            href: "#experience-followups-section",
            /* 那张表单默认是收起的。跳过去只滚动不展开，等于让用户再多找一次开关。 */
            onClick: () => {
              const section = document.getElementById("experience-followups-section");
              if (section instanceof HTMLDetailsElement) section.open = true;
            },
          }, "或在本页下方补充这段经历"),
          "。",
        ]
        : "这次准备里没有记录你对这条要求的补充说明，先按下面的问题练习。";
  return createElement("div", { className: EXPRESSION_CONTEXT, role: "note" },
    createElement("strong", { className: "font-(--weight-control) text-ink" }, "可以先补齐这段信息"),
    createElement("p", { className: "mt-1 mb-0" }, message));
}

function gapKeyword(text: string) {
  const first = text.split(/[，。；、,.;:：\s]/).find((part) => part.trim().length > 0) ?? text;
  return first.trim().slice(0, 24);
}

function interviewExpressionMarkdown(value: InterviewExpressions): string[] {
  const sections = ["## 面试表达", "", `围绕 ${markdownInline(value.role_title)}，先核对原文，再按提纲补充自己的职责、取舍和结果。`, ""];
  for (const outline of value.outlines) {
    sections.push(`### ${interviewExpressionLabels[outline.kind]}`, "");
    if (outline.requirement) {
      sections.push(`**对应岗位要求**：${markdownInline(outline.requirement.text)}`, "");
    }
    if (outline.source) {
      const sourceKind = outline.source.origin === "profile" ? "个人背景原文" : "你的自述";
      sections.push(`**${sourceKind} · ${markdownInline(outline.source.label)}**`, "",
        ...markdownText(outline.source.excerpt).split("\n").map((line) => `> ${line}`), "");
    } else {
      sections.push("**来源**：尚未提供", "");
    }
    sections.push("**练习提示**", "", ...outline.prompts.map((prompt) =>
      `- [ ] ${markdownInline(prompt)}`), "");
  }
  return sections;
}

function preparationBackgroundLabel(item: PreparationReportItem): string {
  if (item.answer_status) return { has_experience: "已补充经历", no_experience: "暂无相关经历", unsure: "暂不确定", skipped: "已暂时跳过" }[item.answer_status];
  return item.background_status === "related_background" ? "有关联经历" : "待补充";
}

function preparationBackgroundText(item: PreparationReportItem): string {
  if (item.answer_status) return {
    has_experience: "你已为本次准备补充相关经历，下面的建议已纳入回答；这不代表能力已验证。",
    no_experience: "你表示暂无相关经历，下面优先安排学习与实践。",
    unsure: "你暂不确定是否有相关经历，可结合下面的建议回顾项目与工作。",
    skipped: "你已暂时跳过此项，仍保留为待确认内容。",
  }[item.answer_status];
  return "待补充：个人背景尚未提到，不代表不会。";
}

export function downloadReportMarkdown(
  report: ResearchReport,
  platform: {
    createObjectURL: (blob: Blob) => string;
    clickDownload: (url: string, filename: string) => void;
    revokeObjectURL: (url: string) => void;
  } = {
    createObjectURL: (blob) => URL.createObjectURL(blob),
    clickDownload: (url, filename) => {
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = filename;
      anchor.click();
    },
    revokeObjectURL: (url) => URL.revokeObjectURL(url),
  },
): void {
  const blob = new Blob([exportReportMarkdown(report)], { type: "text/markdown;charset=utf-8" });
  const url = platform.createObjectURL(blob);
  try { platform.clickDownload(url, "research-report.md"); }
  finally { platform.revokeObjectURL(url); }
}

function markdownText(value: string): string {
  return value.replace(/[\\`*_{}\[\]()#+!|<>]/g, "\\$&").replace(/\r\n?/g, "\n");
}

function markdownInline(value: string): string {
  return markdownText(value).replace(/[ \t]*(?:\n[ \t]*)+/g, " ");
}

function claimArticle(claim: Claim, index: number, citations: readonly Citation[], onOpenEvidence?: (claimId: string) => void, excerptsOnly = false) {
  const bound = citedBy(claim, citations);
  const copiedFact = excerptsOnly && claim.type === "fact";
  const heading = createElement("p", { className: CLAIM_HEADING },
    createElement("span", { className: CLAIM_NUMBER }, `${excerptsOnly ? "摘录" : "结论"} ${index + 1}`),
    createElement("span", null, copiedFact ? "资料原文" : claimTypeLabel(claim.type)),
    createElement("span", { className: `ml-auto rounded-(--radius-marker) px-2 py-1 text-12 ${claim.review_status === "verified" ? "bg-success-tint text-success" : "bg-warning-tint text-warning"}` }, copiedFact && claim.review_status === "verified" ? "原文已核对" : reviewLabel(claim.review_status)));
  const quotes = bound.map((citation) => citationBlock(citation, citation.quote === claim.text));
  const evidenceAction = onOpenEvidence && bound.length
    ? createElement("button", {
      className: `${LINK_ACTION} mt-2`,
      type: "button",
      onClick: () => onOpenEvidence(claim.id),
    }, `查看引用出处（${bound.length}）`)
    : null;
  return createElement("article", { className: CLAIM },
    heading,
    claimText(claim),
    evidenceAction,
    quotes);
}

function claimText(claim: Claim) {
  const text = claim.text;
  const fold = text.length > 360 || text.split("\n").length > 6;
  if (!fold) {
    return createElement("p", { className: claim.type === "fact" && text.includes("\n") ? CLAIM_TEXT_EXCERT : CLAIM_TEXT }, text);
  }
  const preview = text.split("\n").slice(0, 3).join("\n").slice(0, 320).trim();
  return createElement("div", { className: "mt-3 min-w-0" },
    createElement("p", { className: CLAIM_TEXT_EXCERT }, `${preview}…`),
    createElement("details", { className: CLAIM_FOLD },
      createElement("summary", null, `展开全文（${text.length} 字符）`),
      createElement("p", { className: CLAIM_TEXT_EXCERT }, text)));
}

function citationBlock(citation: Citation, sameAsClaim: boolean) {
  const locator = locatorEntries(citation.locator_json);
  const value = (label: string) => locator.find((entry) => entry.label === label);
  const file = value("文件"); const line = value("行"); const commit = value("提交"); const link = value("源码链接");
  const where = createElement("p", { className: "flex flex-wrap items-center gap-2 text-12 text-ink-muted" },
    createElement("span", { className: "font-(--weight-section) text-ink-secondary" }, sameAsClaim ? "原文出处" : "来源原文"),
    file ? createElement("span", null, file.value) : null,
    line ? createElement("span", null, line.value) : null,
    commit ? createElement("span", { className: "max-w-[18ch] truncate whitespace-nowrap font-mono text-12", title: commit.value }, commit.value) : null,
    link?.href ? createElement("a", { href: link.href, target: "_blank", rel: "noopener noreferrer" }, link.value) : null);
  const details = createElement("details", { className: "mt-2 [&>summary]:w-fit [&>summary]:cursor-pointer [&>summary]:text-12 [&>summary]:text-ink-muted hover:[&>summary]:text-ink open:[&>summary]:mb-3 [&>dl]:mt-2 max-md:[&>summary]:inline-flex max-md:[&>summary]:min-h-(--touch-min) max-md:[&>summary]:items-center" },
    createElement("summary", null, "完整定位信息"),
    createElement("dl", { className: META_GRID },
      metaRow("来源", citation.source_id),
      metaRow("版本", citation.source_version_id),
      ...locator.filter((entry) => entry.label !== "源码链接").map((entry) => metaRow(entry.label, entry.value))),
    createElement("button", {
      className: LINK_ACTION,
      type: "button",
      onClick: () => { void copyEvidence(citation, locator); },
    }, "复制证据摘要"));
  return createElement("blockquote", { key: `${citation.chunk_id}-${citation.ordinal}` },
    where,
    sameAsClaim ? null : citationQuote(citation.quote),
    details);
}

function citationQuote(quote: string) {
  const readable = readableQuote(quote);
  if (readable.length <= 400) return createElement("p", { className: CITATION_QUOTE }, readable);
  const preview = readable.split("\n").slice(0, 3).join("\n").slice(0, 320).trim();
  return createElement("div", { className: "mt-2 min-w-0" },
    createElement("p", { className: `${CITATION_QUOTE} mt-0` }, `${preview}…`),
    createElement("details", { className: CLAIM_FOLD },
      createElement("summary", null, `展开原文（${readable.length} 字符）`),
      createElement("p", { className: CITATION_QUOTE }, readable)));
}

// Source excerpts often arrive as raw README/Markdown: badge images, bare URLs
// and tables. Strip the markup for reading here so the quote starts with prose;
// the stored citation and exported evidence stay unchanged.
export function readableQuote(value: string): string {
  const cleaned = value
    .replace(/\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)/g, "")
    .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/<img[^>]*>/gi, "")
    .replace(/<[^>]+>/g, "")
    .replace(/https?:\/\/\S+/g, "")
    .replace(/^#{1,6}\s*/gm, "")
    .replace(/^\s*\|?[\s:|-]{6,}\|?\s*$/gm, "")
    .replace(/[ \t]{2,}/g, " ")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
  return cleaned || value.trim();
}

function outlineText(text: string): string {
  const flat = text
    .replace(/!\[[^\]]*\]\([^)]*\)/g, " ")
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/<[^>]*>/g, " ")
    .replace(/[#>*_`|-]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  return flat.length > 26 ? `${flat.slice(0, 26)}…` : flat;
}

async function copyEvidence(citation: Citation, locator: readonly LocatorEntry[]): Promise<void> {
  await copyEvidenceSummary(citation, locator);
}

export async function copyEvidenceSummary(
  citation: Citation,
  locator: readonly LocatorEntry[],
  writeText: ((text: string) => Promise<void>) | undefined =
    typeof navigator === "undefined" || !navigator.clipboard?.writeText
      ? undefined
      : navigator.clipboard.writeText.bind(navigator.clipboard),
): Promise<void> {
  if (!writeText) return;
  try { await writeText(formatEvidenceSummary(citation, locator)); } catch { /* clipboard is optional */ }
}

export function formatEvidenceSummary(citation: Citation, locator: readonly LocatorEntry[]): string {
  const source = locator.find((entry) => entry.label === "文件")?.value;
  const commit = locator.find((entry) => entry.label === "提交")?.value;
  const line = locator.find((entry) => entry.label === "行")?.value;
  const link = locator.find((entry) => entry.label === "源码链接")?.href;
  const lines = [`引用：${citation.quote}`, `来源：${source ?? citation.source_id}`];
  if (commit) lines.push(`提交：${commit}`);
  if (line) lines.push(line);
  if (link) lines.push(`源码：${link}`);
  return lines.join("\n");
}

function metaRow(label: string, value: string, href?: string) {
  return createElement("div", { key: label },
    createElement("dt", null, label),
    createElement("dd", null, href
      ? createElement("a", { href, target: "_blank", rel: "noopener noreferrer" }, value)
      : value));
}

// Both the claim binding and its named chunk must match.
function citedBy(claim: Claim, citations: readonly Citation[]): Citation[] {
  return citations.filter((citation) => citation.claim_id === claim.id && claim.citation_ids.includes(citation.chunk_id));
}

/** Evidence bound to one claim, exposed for the evidence drawer and sources page. */
export function evidenceForClaim(report: ResearchReport, claimId: string) {
  const claim = report.body_json.claims.find((item) => item.id === claimId);
  if (!claim) return [];
  return citedBy(claim, report.citations).map((citation) => ({
    citation,
    locator: locatorEntries(citation.locator_json),
    sameAsClaim: citation.quote === claim.text,
  }));
}

export type EvidenceEntry = ReturnType<typeof evidenceForClaim>[number];

function claimTypeLabel(value: string) {
  return value === "unknown" ? "未知" : value === "inference" ? "推断" : "资料事实";
}

function reviewLabel(value: string) {
  return value === "verified" ? "已核验" : value === "unverified" ? "未核验" : "未知";
}

export function locatorEntries(value: Record<string, unknown>): LocatorEntry[] {
  const entries: LocatorEntry[] = [];
  const source = isRecord(value.source) ? value.source : null;
  const path = nonEmptyString(source?.path);
  const commit = nonEmptyString(source?.commit_sha);
  if (path) entries.push({ label: "文件", value: path });
  if (commit) entries.push({ label: "提交", value: commit });
  addRange(entries, "行", value.line_start, value.line_end);
  addHalfOpenRange(entries, "字符区间", value.char_start, value.char_end);
  addHalfOpenRange(entries, "字节区间", value.byte_start, value.byte_end);
  const snapshot = nonEmptyString(value.snapshot_sha256);
  if (snapshot) entries.push({ label: "快照", value: snapshot });
  const sourceLink = githubSourceLink(value);
  if (sourceLink) entries.push({ label: "源码链接", value: "在 GitHub 中打开", href: sourceLink });
  return entries.length > 0 ? entries : [{ label: "定位", value: "未提供可读定位信息" }];
}

function githubSourceLink(value: Record<string, unknown>): string | null {
  const source = isRecord(value.source) ? value.source : null;
  const repository = nonEmptyString(source?.repository_uri);
  const path = nonEmptyString(source?.path);
  const commit = nonEmptyString(source?.commit_sha);
  const start = value.line_start;
  const end = value.line_end;
  if (!repository || !path || !commit || typeof start !== "number" || typeof end !== "number" ||
      !isRange(start, end) || start < 1 || end < start || !/^[0-9a-f]{40}$/.test(commit)) {
    return null;
  }
  let parsed: URL;
  try { parsed = new URL(repository); } catch { return null; }
  if (parsed.protocol !== "https:" || parsed.hostname !== "github.com" || parsed.port ||
      parsed.username || parsed.password || parsed.search || parsed.hash) {
    return null;
  }
  const parts = parsed.pathname.split("/").filter(Boolean);
  if (parts.length !== 2 || parts.some((part) => part === "." || part === "..")) return null;
  const pathParts = path.split("/");
  if (!pathParts.length || path.startsWith("/") || path.includes("\\") || /[\x00-\x1f\x7f]/.test(path) ||
      pathParts.some((part) => !part || part === "." || part === "..")) return null;
  const repoPath = parts.map(encodeURIComponent).join("/");
  const filePath = pathParts.map(encodeURIComponent).join("/");
  return `https://github.com/${repoPath}/blob/${commit}/${filePath}#L${start}-L${end}`;
}

function addRange(entries: LocatorEntry[], label: string, start: unknown, end: unknown) {
  if (isRange(start, end)) entries.push({ label, value: `${label} ${start}-${end}` });
}

function addHalfOpenRange(entries: LocatorEntry[], label: string, start: unknown, end: unknown) {
  if (isRange(start, end)) entries.push({ label, value: `${label} [${start}, ${end})` });
}

function isRange(start: unknown, end: unknown): boolean {
  return typeof start === "number" && typeof end === "number" &&
    Number.isInteger(start) && Number.isInteger(end) && start >= 0 && end >= 0;
}

function nonEmptyString(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
