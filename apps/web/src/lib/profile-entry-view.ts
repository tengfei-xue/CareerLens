/* 经历条目的「展示 / 录入」视图模型。

   后端 ProfileEntry 的 schema 只有 id / title / organization / period / description 五个字段，
   原型里的标签、学历、链接、内容格式与概述后端都不认识。这里不改后端 schema，
   把这些结构编码成 description 开头的几行可读前缀：

       标签：Java、RabbitMQ
       学历：本科
       链接：orasap.cn
       项目描述：……        ← 仅「概述 + 要点」格式
       - 要点一             ← 「分条要点」每行以 "- " 开头
       ……                  ← 「自由段落」原样保留自然段

   后端读到的仍然是一段完整可读正文（岗位匹配、记忆建议都照常消费），
   起止年月写进 period 字符串（「2026.06 - 2026.09」「2026.09 - 至今」）。

   没有这些前缀的旧数据（简历导入、既有档案）按内容推断格式再展示：
   有概述前缀就按「概述 + 要点」，多行带条目标记就按「分条要点」，其余按「自由段落」原样展示，
   不强行拆成圆点，也不丢内容。 */

import type { ProfileEntry } from "./profile-api";

export type EntrySection = "work" | "projects" | "learning";
export type EntryFormat = "structured" | "bullets" | "paragraph";

export const ENTRY_FORMATS: Array<{ id: EntryFormat; label: string }> = [
  { id: "structured", label: "概述 + 要点" },
  { id: "bullets", label: "分条要点" },
  { id: "paragraph", label: "自由段落" },
];

export const DEGREES = ["本科", "硕士", "博士", "大专", "其他"] as const;

/* 字数上限取自原型；后端上限更宽（title 160 / organization 160 / description 2400），
   这里是更严的一道。 */
export const ENTRY_LIMITS = {
  title: 60,
  organization: 50,
  summary: 400,
  body: 2000,
  link: 120,
  tag: 24,
  tags: 12,
} as const;

export const BASICS_LIMITS = { city: 24, target: 40, summary: 600 } as const;

/** description 合计不得超过后端上限。 */
export const DESCRIPTION_LIMIT = 2400;

/* 简历里冒号前后常带空格（「项目描述 ：」），两种写法都要认。 */
const SUMMARY_HEAD = /^(?:项目描述|职责概述|项目背景|背景概述|项目简介|在校概述|职责背景|简介)\s*[：:]\s*(.*)$/;
const BULLET_HEAD = /^(?:工作内容|工作职责|主要职责|核心职责|主要工作与成果|核心工作内容|主要工作|工作成果|核心成果|在校表现与荣誉|在校表现|荣誉)\s*[：:]\s*(.*)$/;
/* 只有小标题、没有冒号的一行：它开启要点段落，自身不作为要点。 */
const BULLET_HEADING = /^(?:工作内容|工作职责|主要职责|核心职责|主要工作与成果|核心工作内容|主要工作|工作成果|核心成果|在校表现与荣誉|在校表现|荣誉|主要成果)$/;
const TAGS_HEAD = /^标签\s*[：:]\s*(.+)$/;
const DEGREE_HEAD = /^学历\s*[：:]\s*(.+)$/;
const LINK_HEAD = /^(?:链接|项目访问地址|项目地址|项目链接|在线地址|演示地址|代码地址|网址)\s*[：:]\s*(\S+)\s*$/;
const BULLET_MARK = /^\s*(?:[-•·*▪]|\d+[.、)])\s+/;
const URL_PATTERN = /https?:\/\/[^\s，。；、)）】]+/g;

const SUMMARY_PREFIX: Record<EntrySection, string> = {
  work: "职责概述：",
  projects: "项目描述：",
  learning: "在校概述：",
};

function rows(value: string): string[] {
  return value.split("\n").map((line) => line.trim()).filter(Boolean);
}

function stripMark(value: string): string {
  return value.replace(BULLET_MARK, "").trim();
}

export function summaryPrefix(section: EntrySection): string {
  return SUMMARY_PREFIX[section];
}

/** 从 description 里拆出结构：标签 / 学历 / 链接 / 概述 / 正文行。 */
export function decodeDescription(description: string): {
  tags: string[];
  degree: string;
  link: string;
  summary: string;
  body: string[];
} {
  let tags: string[] = [];
  let degree = "";
  let link = "";
  const summaryParts: string[] = [];
  const body: string[] = [];
  let inSummary = false;
  let seenBody = false;
  for (const row of rows(description)) {
    const tagsHead = TAGS_HEAD.exec(row);
    if (tagsHead) { tags = tagsHead[1]!.split(/[、,，]/).map((tag) => tag.trim()).filter(Boolean); continue; }
    const degreeHead = DEGREE_HEAD.exec(row);
    if (degreeHead) { degree = degreeHead[1]!.trim(); continue; }
    const linkHead = LINK_HEAD.exec(row);
    if (linkHead) { link = linkHead[1]!.trim(); continue; }
    const summaryHead = SUMMARY_HEAD.exec(row);
    if (summaryHead) {
      inSummary = true;
      seenBody = false;
      if (summaryHead[1]?.trim()) summaryParts.push(summaryHead[1].trim());
      continue;
    }
    const bulletHead = BULLET_HEAD.exec(row);
    if (bulletHead) {
      inSummary = false;
      seenBody = true;
      if (bulletHead[1]?.trim()) body.push(bulletHead[1].trim());
      continue;
    }
    if (BULLET_HEADING.test(row)) {
      inSummary = false;
      seenBody = true;
      continue;
    }
    /* 概述可以跨多行；一旦出现条目标记或「工作内容：」小标题，概述就结束。 */
    if (inSummary && !seenBody && !BULLET_MARK.test(row)) { summaryParts.push(row); continue; }
    inSummary = false;
    seenBody = true;
    body.push(row);
  }
  return { tags, degree, link, summary: summaryParts.join("\n"), body };
}

/** 没有格式字段的旧数据按内容判断；认不出就按自由段落原样展示。 */
export function inferFormat(decoded: ReturnType<typeof decodeDescription>, description: string): EntryFormat {
  if (decoded.summary) return "structured";
  const all = rows(description);
  if (all.some((row) => SUMMARY_HEAD.test(row))) return "structured";
  /* 「工作内容：」「主要工作与成果：」这类小标题已经说明它是分条内容，不是自然段。 */
  if (all.some((row) => BULLET_HEAD.test(row) || BULLET_HEADING.test(row))) return "bullets";
  if (decoded.body.length >= 2 && decoded.body.filter((row) => BULLET_MARK.test(row)).length >= 2) return "bullets";
  return "paragraph";
}

export function parsePeriod(period: string): { startMonth: string; endMonth: string; isCurrent: boolean } {
  const value = period.trim();
  const months = value.match(/(\d{4})\s*[.年/-]\s*(\d{1,2})/g) ?? [];
  const toMonth = (raw: string | undefined) => {
    const match = raw ? /(\d{4})\s*[.年/-]\s*(\d{1,2})/.exec(raw) : null;
    if (!match) return "";
    const month = Number(match[2]);
    if (month < 1 || month > 12) return "";
    return `${match[1]}-${String(month).padStart(2, "0")}`;
  };
  const isCurrent = /至今|现在|present/i.test(value);
  return {
    startMonth: toMonth(months[0]),
    endMonth: isCurrent ? "" : toMonth(months[1]),
    isCurrent,
  };
}

export function formatPeriod(startMonth: string, endMonth: string, isCurrent: boolean): string {
  const show = (value: string) => value.replace("-", ".");
  const start = show(startMonth);
  const end = isCurrent ? "至今" : show(endMonth);
  if (start && end) return `${start} - ${end}`;
  return start || end;
}

export type EntryDraft = {
  id: string;
  title: string;
  organization: string;
  startMonth: string;
  endMonth: string;
  isCurrent: boolean;
  /* 旧数据里的时间写法解析不出年月时原样留着，用户没动年月就不改写它。 */
  rawPeriod: string;
  degree: string;
  link: string;
  tags: string[];
  format: EntryFormat;
  summary: string;
  body: string;
};

export function toDraft(entry: ProfileEntry, section: EntrySection): EntryDraft {
  const decoded = decodeDescription(entry.description);
  const format = inferFormat(decoded, entry.description);
  const period = parsePeriod(entry.period);
  const body = format === "paragraph"
    ? decoded.body.join("\n")
    : decoded.body.map(stripMark).join("\n");
  return {
    id: entry.id,
    title: entry.title,
    organization: entry.organization,
    startMonth: period.startMonth,
    endMonth: period.endMonth,
    isCurrent: period.isCurrent,
    rawPeriod: entry.period,
    degree: section === "learning" ? decoded.degree : "",
    link: decoded.link,
    tags: decoded.tags,
    format,
    summary: format === "structured" ? decoded.summary : "",
    body,
  };
}

export function emptyDraft(id: string, section: EntrySection): EntryDraft {
  return {
    id,
    title: "",
    organization: "",
    startMonth: "",
    endMonth: "",
    isCurrent: false,
    rawPeriod: "",
    degree: "",
    link: "",
    tags: [],
    format: section === "learning" ? "bullets" : "structured",
    summary: "",
    body: "",
  };
}

/** 组装 description：前缀行 + 概述行 + 正文行。 */
export function composeDescription(draft: EntryDraft, section: EntrySection): string {
  const head: string[] = [];
  if (draft.tags.length) head.push(`标签：${draft.tags.join("、")}`);
  if (section === "learning" && draft.degree) head.push(`学历：${draft.degree}`);
  if (draft.link.trim()) head.push(`链接：${draft.link.trim()}`);
  if (draft.format === "structured" && draft.summary.trim()) head.push(summaryPrefix(section) + draft.summary.trim());
  if (draft.format === "paragraph") {
    return [...head, draft.body.trim()].filter(Boolean).join("\n");
  }
  const bullets = draft.body.split("\n").map((line) => stripMark(line)).filter(Boolean).map((line) => `- ${line}`);
  return [...head, ...bullets].join("\n");
}

export function fromDraft(draft: EntryDraft, section: EntrySection): ProfileEntry {
  /* 旧写法解析不出年月（如「2023 至今」）时原样保留，不拿「至今」两个字顶替。
     用户一旦动过起止时间，EntryDrawer 会把 rawPeriod 清空，这时才用结构化的结果。 */
  const structured = formatPeriod(draft.startMonth, draft.endMonth, draft.isCurrent);
  const period = !draft.startMonth && !draft.endMonth && draft.rawPeriod.trim() ? draft.rawPeriod.trim() : structured;
  return {
    id: draft.id,
    title: draft.title.trim(),
    organization: draft.organization.trim(),
    period: period.slice(0, 80),
    description: composeDescription(draft, section),
  };
}

export type EntryView = {
  format: EntryFormat;
  tags: string[];
  degree: string;
  link: string;
  summary: string;
  summaryLabel: string;
  bullets: string[];
  paragraph: string;
  /** 默认只展示 2 条要点，超过才出现展开按钮。 */
  visibleBullets: number;
  canToggle: boolean;
  collapsedLabel: string;
  expandedLabel: string;
  heading: string;
};

export function viewEntry(entry: ProfileEntry, section: EntrySection): EntryView {
  const decoded = decodeDescription(entry.description);
  const format = inferFormat(decoded, entry.description);
  const heading = section === "projects" ? "主要工作与成果" : section === "learning" ? "在校表现与荣誉" : "核心工作内容";
  const summaryLabel = section === "projects" ? "项目描述" : section === "learning" ? "在校概述" : "职责概述";
  if (format === "paragraph") {
    const paragraph = decoded.body.join("\n");
    return {
      format,
      tags: decoded.tags,
      degree: decoded.degree,
      link: decoded.link,
      summary: "",
      summaryLabel,
      bullets: [],
      paragraph,
      visibleBullets: 0,
      canToggle: paragraph.length > 120,
      collapsedLabel: "展开全文",
      expandedLabel: "收起",
      heading,
    };
  }
  const bullets = decoded.body.map(stripMark).filter(Boolean);
  return {
    format,
    tags: decoded.tags,
    degree: decoded.degree,
    link: decoded.link,
    summary: decoded.summary,
    summaryLabel,
    bullets,
    paragraph: "",
    visibleBullets: 2,
    canToggle: bullets.length > 2,
    collapsedLabel: format === "structured" ? `展开全部 ${bullets.length} 条工作内容` : `展开全部 ${bullets.length} 条要点`,
    expandedLabel: "收起",
    heading,
  };
}

export function entryTimeLabel(entry: ProfileEntry): string {
  const period = parsePeriod(entry.period);
  /* 解析不出任何年月时（如「2023 至今」）原样展示，不拿一个残缺的结果顶替。 */
  if (!period.startMonth && !period.endMonth) return entry.period.trim();
  return formatPeriod(period.startMonth, period.endMonth, period.isCurrent) || entry.period.trim();
}

export type TextPart = { text: string; href?: string };

/** 正文里的链接保持原文字，只把链接部分变成外链。 */
export function linkParts(line: string): TextPart[] {
  const parts: TextPart[] = [];
  let index = 0;
  for (const match of line.matchAll(URL_PATTERN)) {
    const start = match.index ?? 0;
    if (start > index) parts.push({ text: line.slice(index, start) });
    parts.push({ text: match[0], href: match[0] });
    index = start + match[0].length;
  }
  if (index < line.length) parts.push({ text: line.slice(index) });
  return parts.length ? parts : [{ text: line }];
}

/** 在线链接自动补齐 https://，只放行 http(s)。 */
export function externalHref(value: string): string {
  const raw = value.trim();
  if (!raw) return "";
  try {
    const url = new URL(/^https?:\/\//i.test(raw) ? raw : `https://${raw}`);
    return url.protocol === "http:" || url.protocol === "https:" ? url.toString() : "";
  } catch {
    return "";
  }
}

export type Completeness = { percent: number; parts: Array<{ label: string; done: boolean }> };

/** 档案完整度按真实字段算，不写死百分比。 */
export function profileCompleteness(profile: {
  basics: { city: string; target: string; summary: string };
  work: ProfileEntry[];
  projects: ProfileEntry[];
  learning: ProfileEntry[];
}): Completeness {
  const parts = [
    { label: "求职方向", done: Boolean(profile.basics.target.trim()), weight: 10 },
    { label: "所在城市", done: Boolean(profile.basics.city.trim()), weight: 5 },
    { label: "职业概况", done: Boolean(profile.basics.summary.trim()), weight: 15 },
    { label: "工作经历", done: profile.work.length > 0, weight: 25 },
    { label: "项目经历", done: profile.projects.length > 0, weight: 25 },
    { label: "教育经历", done: profile.learning.length > 0, weight: 20 },
  ];
  return {
    percent: parts.reduce((total, part) => total + (part.done ? part.weight : 0), 0),
    parts: parts.map(({ label, done }) => ({ label, done })),
  };
}
