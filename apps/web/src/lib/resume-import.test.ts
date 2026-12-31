import assert from "node:assert/strict";
import { test } from "node:test";
import { EMPTY_PROFILE } from "./profile-api.ts";
import { mergeResume, parseResume, prefillBasics, stripRedundantDescription, summarySupplement, MAX_RESUME_BYTES, type ResumeEntry } from "./resume-import.ts";

const entry: ResumeEntry = { id: "entry-1", title: "任务队列", description: "使用 Python 与 Redis", organization: "", period: "", section: "projects", selected: true };

test("resume merge preserves existing entries and only saves reviewed classifications", () => {
  const base = structuredClone(EMPTY_PROFILE);
  base.work.push({ ...entry, id: "old", title: "已有工作", description: "已有内容" });
  const merged = mergeResume(base, [entry], { city: "杭州", target: "后端", summary: "", job_city: "" });
  assert.equal(merged.error, null);
  assert.equal(merged.added, 1);
  assert.deepEqual(merged.content.work, base.work);
  assert.equal(base.projects.length, 0);
  assert.equal(merged.content.projects[0]?.title, entry.title);
  assert.match(mergeResume(base, [{ ...entry, section: "unassigned" }], base.basics).error!, /保存位置/);
  assert.match(mergeResume(base, [{ ...entry, selected: false }], base.basics).error!, /请勾选/);
});

test("resume merge skips an entry that only repeats its own header line", () => {
  const base = structuredClone(EMPTY_PROFILE);
  base.projects.push({
    id: "saved", title: "订单履约平台", organization: "", period: "2022.03-2024.12",
    description: "用 Spring Boot + PostgreSQL 实现订单状态机，接入 RocketMQ 处理异步通知。",
  });
  // The parser keeps the header line inside the description; the saved entry keeps
  // only the body, so comparing raw descriptions would never match and importing
  // the same resume again would stack a second copy.
  const parsed: ResumeEntry = {
    id: "parsed", title: "订单履约平台", organization: "", period: "2022.03-2024.12",
    description: "订单履约平台  2022.03-2024.12\n用 Spring Boot + PostgreSQL 实现订单状态机，接入 RocketMQ 处理异步通知。",
    section: "projects", selected: true,
  };
  const merged = mergeResume(base, [parsed], structuredClone(EMPTY_PROFILE.basics));
  assert.equal(merged.duplicates, 1);
  assert.equal(merged.added, 0);
  assert.equal(merged.content.projects.length, 1);
  assert.equal(merged.content.projects[0]?.id, "saved");
  assert.match(merged.error!, /已存在/);
});

test("resume merge still adds content that is genuinely new after stripping the header", () => {
  const base = structuredClone(EMPTY_PROFILE);
  base.learning.push({
    id: "saved", title: "软件工程", organization: "杭州电子科技大学", period: "2016.09-2020.06",
    description: "本科，系统学习数据结构与分布式系统。",
  });
  const parsed: ResumeEntry = {
    id: "parsed", title: "数据科学与大数据技术", organization: "河南科技学院", period: "2018.09-2022.06",
    description: "河南科技学院-数据科学与大数据技术 2018.09-2022.06 本科",
    section: "learning", selected: true,
  };
  const merged = mergeResume(base, [parsed], structuredClone(EMPTY_PROFILE.basics));
  assert.equal(merged.duplicates, 0);
  assert.equal(merged.added, 1);
  assert.equal(merged.content.learning.length, 2);
  assert.equal(merged.content.learning[1]?.organization, "河南科技学院");
  assert.equal(merged.content.learning[1]?.title, "数据科学与大数据技术");
});

test("resume header stripping keeps the body and drops only the repeated fields", () => {
  const body = stripRedundantDescription({
    organization: "杭州电子科技大学", title: "软件工程 本科", period: "2016.09-2020.06",
    description: "杭州电子科技大学-软件工程 2016.09-2020.06 本科\n系统学习数据结构与算法。",
  });
  assert.equal(body, "系统学习数据结构与算法。");
  assert.equal(stripRedundantDescription({ organization: "", title: "", period: "", description: "" }), "");
});

test("resume parse prefills empty basics but keeps values the user already saved", () => {
  const parsed = { city: "上海", target: "Java 后端工程师", summary: "熟悉 Java 与 PostgreSQL" };
  assert.deepEqual(prefillBasics({ city: "", target: "", summary: "", job_city: "" }, parsed), { ...parsed, job_city: "" });
  assert.deepEqual(prefillBasics({ city: "杭州", target: "后端", summary: "已有概况", job_city: "北京" }, parsed), { city: "杭州", target: "后端", summary: "已有概况", job_city: "北京" });
  assert.deepEqual(prefillBasics({ city: "杭州", target: "", summary: "", job_city: "" }, parsed), { city: "杭州", target: parsed.target, summary: parsed.summary, job_city: "" });
  assert.equal(prefillBasics({ ...EMPTY_PROFILE.basics, job_city: "深圳" }, parsed).job_city, "深圳");
});

test("resume skills stay importable when the saved summary already has content", () => {
  const base = { city: "", target: "", summary: "已有概况", job_city: "" };
  const parsed = { city: "", target: "", summary: "熟悉 Java 与 PostgreSQL", job_city: "" };
  const supplemented = summarySupplement([entry], base, parsed);
  assert.equal(supplemented.length, 2);
  assert.equal(supplemented[1]?.section, "summary");
  assert.equal(supplemented[1]?.selected, true);
  assert.deepEqual(summarySupplement([entry], parsed, parsed), [entry]);
  assert.deepEqual(summarySupplement([entry], { ...base, summary: "已有概况，熟悉 Java 与 PostgreSQL" }, parsed), [entry]);
  assert.deepEqual(summarySupplement([entry], base, { city: "", target: "", summary: "", job_city: "" }), [entry]);
  const merged = mergeResume({ ...EMPTY_PROFILE, basics: base }, supplemented, base);
  assert.equal(merged.error, null);
  assert.match(merged.content.basics.summary, /已有概况[\s\S]*熟悉 Java 与 PostgreSQL/);
});

test("resume merges skills into the summary and detects stable and textual duplicates", () => {
  const first = mergeResume(EMPTY_PROFILE, [entry, { ...entry, id: "skills", description: "Python、SQL", section: "summary" }], EMPTY_PROFILE.basics);
  assert.equal(first.content.basics.summary, "Python、SQL");
  const repeated = mergeResume(first.content, [{ ...entry, id: "reencoded" }], first.content.basics);
  assert.equal(repeated.duplicates, 1);
  assert.equal(repeated.content.projects.length, 1);
  assert.match(repeated.error!, /已存在/);
  assert.match(mergeResume(EMPTY_PROFILE, [{ ...entry, section: "summary", description: "长".repeat(1201) }], EMPTY_PROFILE.basics).error!, /1,200/);
  assert.match(mergeResume(EMPTY_PROFILE, [{ ...entry, title: "" }], EMPTY_PROFILE.basics).error!, /经历名称/);
});

test("resume upload validates size and maps known failures without exposing the file", async () => {
  await assert.rejects(parseResume(new File(["x"], "resume.docx")), /请选择/);
  await assert.rejects(parseResume(new File([new Uint8Array(MAX_RESUME_BYTES + 1)], "resume.pdf")), /2 MB/);
  const original = globalThis.fetch;
  let request: Request | undefined;
  globalThis.fetch = async (input, init) => {
    request = new Request(input, init);
    return new Response(JSON.stringify({ error: { code: "RESUME_NO_TEXT" } }), { status: 422 });
  };
  try {
    await assert.rejects(parseResume(new File(["text"], "resume.MD", { type: "text/markdown" })), /扫描版/);
    assert.equal(request?.headers.get("content-type"), "text/plain");
    assert.equal(await request?.text(), "text");
    assert.match(request!.url, /file_format=md$/);
  } finally { globalThis.fetch = original; }
});

test("resume response validates the bounded preview before rendering editable selections", async () => {
  const original = globalThis.fetch;
  const preview = { schema_version: "resume-preview-v1", sha256: "a".repeat(64), page_count: 1, text: "hello", basics: EMPTY_PROFILE.basics, entries: [entry], warnings: ["review_required"] };
  globalThis.fetch = async () => new Response(JSON.stringify(preview));
  try {
    const value = await parseResume(new File(["hello"], "resume.txt"));
    assert.equal(value.entries[0]?.selected, true);
    globalThis.fetch = async () => new Response(JSON.stringify({ ...preview, entries: [{ ...entry, description: null }] }));
    await assert.rejects(parseResume(new File(["hello"], "resume.txt")), /格式无法识别/);
  } finally { globalThis.fetch = original; }
});
