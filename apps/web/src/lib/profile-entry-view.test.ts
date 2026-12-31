import assert from "node:assert/strict";
import { test } from "node:test";
import {
  cleanDescription,
  composeDescription,
  decodeDescription,
  entryTimeLabel,
  externalHref,
  fromDraft,
  inferFormat,
  parsePeriod,
  profileCompleteness,
  toDraft,
  viewEntry,
} from "./profile-entry-view.ts";

const entry = (description: string, period = "2026.06 - 2026.09") => ({
  id: "e1", title: "Java 后端开发实习生", organization: "级数信息科技有限公司", period, description,
});

test("没有结构前缀的旧数据按内容推断格式，不丢内容", () => {
  const bullets = viewEntry(entry("工作内容：\n- 打通审批流转\n- 基于 Redis 设计榜单"), "work");
  assert.equal(bullets.format, "bullets");
  assert.deepEqual(bullets.bullets, ["打通审批流转", "基于 Redis 设计榜单"]);

  const structured = viewEntry(entry("项目描述 ： 面向求职者。\n主要工作与成果\n- 编排状态图"), "projects");
  assert.equal(structured.format, "structured");
  assert.equal(structured.summary, "面向求职者。");
  assert.deepEqual(structured.bullets, ["编排状态图"]);
  const work = viewEntry(entry("职责描述：负责接口治理\n核心工作内容\n- 排查慢 SQL"), "work");
  assert.equal(work.summary, "负责接口治理");
  assert.deepEqual(work.bullets, ["排查慢 SQL"]);

  const paragraph = viewEntry(entry("专业前 5%。\n获得蓝桥杯国家级二等奖。"), "learning");
  assert.equal(paragraph.format, "paragraph");
  assert.equal(paragraph.paragraph, "专业前 5%。\n获得蓝桥杯国家级二等奖。");
  assert.equal(paragraph.canToggle, false);
});

test("概述里的 PDF 折行并回上一行，遇到小标题才结束", () => {
  const decoded = decodeDescription("项目描述：第一行\n第二行\n主要工作与成果\n- 要点一");
  assert.equal(decoded.summary, "第一行第二行");
  assert.deepEqual(decoded.body, ["要点一"]);
  assert.deepEqual(viewEntry(entry("项目描述：第一行\n第二行\n主要工作与成果\n- 要点一"), "projects").bullets, ["要点一"]);
});

test("PDF 硬换行并回上一行：4 条带 · 的工作内容还原成 4 条完整要点", () => {
  const raw = [
    "参与中科院相关合作项目，负责后端核心链路研发。",
    "· 负责订单审批流转模块的设计与实现，",
    "将审批耗时从 3 天缩短到 1 天；",
    "· 基于 Redis 设计排行榜，",
    "支撑日均 10 万次查询；",
    "· 定位并重构核心列表 N+1 查询，",
    "接口耗时由 4s 压缩至 200ms；",
    "· 搭建 CI/CD 流水线，",
    "发布效率提升 40%。",
    "技术栈：Java、Spring Boot、Redis、RabbitMQ",
  ].join("\n");
  const cleaned = cleanDescription(raw, "work");
  assert.equal(cleaned.merged, 4);
  assert.deepEqual(cleaned.stack, ["Java", "Spring Boot", "Redis", "RabbitMQ"]);
  const view = viewEntry(entry(cleaned.description), "work");
  assert.equal(view.format, "structured");
  assert.equal(view.summary, "参与中科院相关合作项目，负责后端核心链路研发。");
  assert.equal(view.bullets.length, 4);
  assert.deepEqual(view.tags, ["Java", "Spring Boot", "Redis", "RabbitMQ"]);
  /* 技术栈行不能留在正文第一条要点里。 */
  assert.ok(!view.bullets.some((bullet) => bullet.includes("技术栈")));
  assert.ok(!view.summary.includes("技术栈"));
});

test("粘连的英文技术词按词边界拆开，纯技术栈行提进标签", () => {
  const raw = [
    "项目描述：面向求职者的研究 Agent。",
    "Next.jsRedisPostgreSQL",
    "· 用 LangGraph 编排状态图",
    "· 用 FastAPIRabbitMQRedis 搭建异步链路",
  ].join("\n");
  const view = viewEntry(entry(cleanDescription(raw, "projects").description), "projects");
  assert.deepEqual(view.tags, ["Next.js", "Redis", "PostgreSQL"]);
  assert.equal(view.bullets[1], "用 FastAPI、RabbitMQ、Redis 搭建异步链路");
});

test("折行断字接回原词，自由段落保留自然换行", () => {
  const folded = cleanDescription("在校期间参与校企/ 级联合培养项目。\n· 获得蓝桥杯国家级二等奖", "learning");
  assert.match(folded.description, /校企\/级联合培养项目/);
  assert.match(cleanDescription("· 通过\nCheckpointer 实现断点续跑。", "work").description, /通过 Checkpointer/);
  const paragraph = cleanDescription("专业前 5%。\n获得蓝桥杯国家级二等奖。", "learning");
  assert.equal(paragraph.description, "专业前 5%。\n获得蓝桥杯国家级二等奖。");
});

test("技术栈行放不下时整行留在正文，不悄悄丢字", () => {
  const raw = `· 要点一\n${Array.from({ length: 14 }, (_, index) => `Tech${index}`).join("、")}`;
  const cleaned = cleanDescription(raw, "work");
  assert.deepEqual(cleaned.stack, []);
  assert.ok(cleaned.description.includes("Tech13"));
});

test("标签、学历与链接通过结构化字段保存后能原样读回", () => {
  const saved = fromDraft({
    id: "e2", title: "数据科学与大数据技术", organization: "河南科技学院",
    startMonth: "2024-09", endMonth: "2028-07", isCurrent: false, rawPeriod: "",
    degree: "本科", link: "", tags: ["专业前 5%", "蓝桥杯国二"],
    format: "bullets", summary: "", body: "专业前 5%\n获蓝桥杯国二",
  }, "learning");
  assert.equal(saved.period, "2024.09 - 2028.07");
  assert.equal(saved.description, "专业前 5%\n获蓝桥杯国二");
  assert.deepEqual(saved.tags, ["专业前 5%", "蓝桥杯国二"]);
  assert.equal(saved.degree, "本科");

  const view = viewEntry(saved, "learning");
  assert.deepEqual(view.tags, ["专业前 5%", "蓝桥杯国二"]);
  assert.equal(view.degree, "本科");
  assert.equal(view.collapsedLabel, "展开全部 2 条要点");
});

test("「至今」与解析不出年月的旧写法都不会被改坏", () => {
  assert.deepEqual(parsePeriod("2026.09 - 至今"), { startMonth: "2026-09", endMonth: "", isCurrent: true });
  assert.equal(entryTimeLabel({ id: "x", title: "", organization: "", period: "2023 至今", description: "" }), "2023 至今");
  const draft = toDraft(entry("自由段落。", "2023 至今"), "work");
  assert.equal(fromDraft(draft, "work").period, "2023 至今");
});

test("概述 + 要点格式下保存的 description 仍是可读正文", () => {
  const description = composeDescription({
    id: "e3", title: "", organization: "", startMonth: "", endMonth: "", isCurrent: false, rawPeriod: "",
    degree: "", link: "orasap.cn", tags: ["Java"], format: "structured",
    summary: "参与后端核心链路研发。", body: "打通审批流转\n定位 N+1 瓶颈",
  }, "work");
  assert.equal(description, "标签：Java\n链接：orasap.cn\n职责概述：参与后端核心链路研发。\n打通审批流转\n定位 N+1 瓶颈");
  assert.equal(inferFormat(decodeDescription(description)), "structured");
});

test("新格式保存结构化字段，旧编码正文仍可原样读取", () => {
  const draft = {
    id: "entry", title: "项目", organization: "团队", startMonth: "", endMonth: "", isCurrent: false,
    rawPeriod: "", degree: "本科", link: "example.com", tags: ["Java"], format: "structured" as const,
    summary: "背景说明", body: "第一项\n第二项",
  };
  const saved = fromDraft(draft, "learning");
  assert.equal(saved.format, "structured");
  assert.equal(saved.summary, "背景说明");
  assert.deepEqual(saved.tags, ["Java"]);
  assert.equal(saved.description, "第一项\n第二项");
  assert.equal(viewEntry(saved, "learning").bullets.length, 2);
  assert.equal(toDraft(saved, "learning").summary, "背景说明");
  const legacy = { ...saved, format: undefined, summary: undefined, tags: undefined, degree: undefined, link: undefined, description: "标签：Java\n学历：本科\n链接：example.com\n在校概述：背景说明\n- 第一项\n- 第二项" };
  assert.equal(viewEntry(legacy, "learning").summary, "背景说明");
});

test("在线链接补齐 https 且只放行 http(s)", () => {
  assert.equal(externalHref("orasap.cn"), "https://orasap.cn/");
  assert.equal(externalHref("https://a.com/x"), "https://a.com/x");
  assert.equal(externalHref("javascript:alert(1)"), "");
  assert.equal(externalHref(""), "");
});

test("档案完整度按真实字段计算", () => {
  const empty = profileCompleteness({ basics: { city: "", target: "", summary: "" }, work: [], projects: [], learning: [] });
  assert.equal(empty.percent, 0);
  const full = profileCompleteness({
    basics: { city: "上海", target: "Java", summary: "概况" },
    work: [entry("x")], projects: [entry("y")], learning: [entry("z")],
  });
  assert.equal(full.percent, 100);
  assert.ok(full.parts.every((part) => part.done));
});
