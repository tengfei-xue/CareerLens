import assert from "node:assert/strict";
import { test } from "node:test";
import { deleteSavedResourceFile, downloadSavedResourceFile, fetchSavedResources, fetchSavedResource,
  previewSavedResourceFile, removeResource, removeResources, resourceErrorMessage, ResourceApiError, safeResourceUrl,
  savedResourceSaveHint, saveResource, uploadSavedResourceFile, createResource, resourceEdit } from "./saved-resources-api.ts";

const id = "00000000-0000-4000-8000-000000000001";
const item = { id, revision: 1, title: "合成资料", url: "https://example.invalid/Docs",
  category: "检索评估", note: "100% 笔记", tags: ["RAG"], source_id: null, source_version_id: null,
  file_name: null, file_content_type: null, file_size: null, file_sha256: null,
  file_deleted_at: null, file_available: false,
  created_at: "2026-11-16T08:00:00Z", updated_at: "2026-11-16T08:00:00Z" };
const page = { items: [item], total: 1, limit: 25, offset: 0, categories: [{ name: "检索评估", count: 1 }] };

test("editing a pinned resource preserves its origin and evidence, rejecting stale receipts", async () => {
  const row = { ...item, source: "discover" as const, source_id: id, source_version_id: id };
  const edited = resourceEdit(row, " 修改标题 ", " 修改笔记 ", "https://example.invalid/other");
  assert.deepEqual(edited, { expected_revision: 1, title: "修改标题", note: "修改笔记", url: item.url,
    category: item.category, tags: item.tags, source_id: id, source_version_id: id, origin: "discover" });
  assert.equal(resourceEdit(item, "标题", "笔记", "").url, null);
  const original = globalThis.fetch;
  try {
    globalThis.fetch = async () => Response.json(row);
    await assert.rejects(saveResource(id, edited), /版本不一致/);
  } finally { globalThis.fetch = original; }
});

test("saved-resource filters are encoded and empty category is distinct from all categories", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async (input, init) => {
    const url = new URL(String(input));
    assert.equal(url.pathname, "/v1/saved-resources");
    assert.equal(url.searchParams.get("q"), "100% & API");
    assert.equal(url.searchParams.get("category"), "");
    assert.equal(url.searchParams.get("kind"), "note");
    assert.equal(url.searchParams.get("tag"), "面试准备");
    assert.equal(url.searchParams.get("sort"), "title_desc");
    assert.equal(url.searchParams.get("source"), "discover");
    assert.equal(url.searchParams.get("offset"), "25");
    assert.equal(init?.cache, "no-store");
    return Response.json(page);
  };
  try { assert.deepEqual(await fetchSavedResources({ query: " 100% & API ", category: "", kind: "note", source: "discover", tag: " 面试准备 ", sort: "title_desc", offset: 25 }), page); }
  finally { globalThis.fetch = original; }
});

test("unified create keeps note and attachment; batch delete sends one real request", async () => {
  const original = globalThis.fetch;
  const calls: Request[] = [];
  globalThis.fetch = async (input, init) => {
    const request = new Request(input, init);
    calls.push(request);
    if (request.url.endsWith("/batch-delete")) return Response.json({ removed: 1 });
    return Response.json({ ...item, file_name: "notes.md", file_content_type: "text/markdown", file_size: 4, file_sha256: "a".repeat(64), file_available: true });
  };
  try {
    await createResource(id, { expected_revision: 0, title: item.title, url: null, category: "", note: "随附说明", tags: [], source_id: null, source_version_id: null }, new File(["note"], "notes.md", { type: "text/markdown" }));
    const created = await calls[0]!.json() as Record<string, unknown>;
    assert.equal(created.note, "随附说明");
    assert.equal(created.file_name, "notes.md");
    assert.equal(created.file_content_type, "text/markdown");
    assert.equal(await removeResources([{ id, revision: 1 }]), 1);
    assert.deepEqual(await calls[1]!.json(), { items: [{ id, revision: 1, delete_file: false }] });
  } finally { globalThis.fetch = original; }
});

test("save and remove use server API without client identity or automatic retries", async () => {
  const original = globalThis.fetch;
  const calls: Request[] = [];
  globalThis.fetch = async (input, init) => {
    calls.push(new Request(input, init));
    return init?.method === "DELETE" ? new Response(null, { status: 204 }) : Response.json(item);
  };
  try {
    const input = { expected_revision: 0, title: item.title, url: item.url, category: item.category, note: item.note, tags: item.tags, source_id: null, source_version_id: null };
    assert.deepEqual(await saveResource(id, input), item);
    assert.deepEqual(await calls[0]!.json(), input);
    await removeResource(id, 1);
    assert.equal(calls.length, 2);
    assert.equal(calls[1]!.method, "DELETE");
    assert.equal(calls[1]!.url, "http://127.0.0.1:8000/v1/saved-resources/" + id + "?revision=1");
    await assert.rejects(removeResource("../settings", 1));
    assert.equal(calls.length, 2);
  } finally { globalThis.fetch = original; }
});

test("fetchSavedResource validates the requested owner-scoped resource without mutation", async () => {
  const original = globalThis.fetch;
  const calls: Request[] = [];
  globalThis.fetch = async (input, init) => {
    calls.push(new Request(input, init));
    return Response.json(item);
  };
  try {
    assert.deepEqual(await fetchSavedResource(id), item);
    assert.equal(calls[0]?.method, "GET");
    assert.equal(calls[0]?.url, "http://127.0.0.1:8000/v1/saved-resources/" + id);
    await assert.rejects(fetchSavedResource("../settings"));
    globalThis.fetch = async () => Response.json({ ...item, id: "00000000-0000-4000-8000-000000000009" });
    await assert.rejects(fetchSavedResource(id), /无法识别/);
    assert.equal(calls.length, 1);
  } finally { globalThis.fetch = original; }
});

test("malformed data and unsafe links are errors instead of an empty success", async () => {
  const original = globalThis.fetch;
  try {
    for (const bad of [null, { ...page, total: -1 }, { ...page, categories: [{ name: 1, count: 1 }] },
      ...[{ id: "../settings" }, { revision: 0 }, { url: "javascript:alert(1)" },
        { url: "https://user:secret@example.invalid" }, { tags: [null] }, { source_id: id }, { title: " " }]
        .map((change) => ({ ...page, items: [{ ...item, ...change }] }))]) {
      globalThis.fetch = async () => Response.json(bad);
      await assert.rejects(fetchSavedResources());
    }
    globalThis.fetch = async () => Response.json({ error: { code: "SAVED_RESOURCE_DUPLICATE_URL", message: "private backend details" } }, { status: 409 });
    await assert.rejects(fetchSavedResources(), (error: unknown) => {
      assert.ok(error instanceof ResourceApiError);
      assert.equal(error.status, 409);
      assert.equal(error.message.includes("private"), false);
      assert.match(resourceErrorMessage(error), /已在收藏中/);
      return true;
    });
  } finally { globalThis.fetch = original; }
});

test("resource links reject scripts, credentials, control characters and backslashes", () => {
  for (const url of ["javascript:alert(1)", "data:text/html,x", "//example.invalid", "https://user:p@example.invalid", "https://example.invalid/" + String.fromCharCode(10), "https://example.invalid/" + String.fromCharCode(92)]) {
    assert.equal(safeResourceUrl(url), false, url);
  }
  assert.equal(safeResourceUrl("https://example.invalid/a#part"), true);
});

test("file preview, attach, delete, filter, and download use the owner-scoped API contract", async () => {
  const original = globalThis.fetch;
  const bytes = new TextEncoder().encode("# interview notes\nEvidence review.");
  const file = new File([bytes], "interview.md", { type: "text/markdown" });
  const digest = [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))]
    .map((byte) => byte.toString(16).padStart(2, "0")).join("");
  const calls: Array<{ url: URL; init?: RequestInit }> = [];
  globalThis.fetch = async (input, init) => {
    const url = new URL(String(input));
    calls.push({ url, init });
    if (url.pathname.endsWith("/file-preview")) return Response.json({
      schema_version: "saved-resource-file-preview-v1", file_name: file.name,
      file_size: file.size, file_sha256: digest, preview_text: "Evidence review.", preview_truncated: false,
    });
    if (url.pathname.endsWith("/file") && init?.method === "PUT") return Response.json({
      ...item, url: null, note: "", revision: 1, file_name: file.name,
      file_content_type: file.type, file_size: file.size, file_sha256: digest,
      file_deleted_at: null, file_available: true,
    });
    if (url.pathname.endsWith("/file") && (init?.method ?? "GET") === "GET") return new Response(bytes, {
      headers: { "content-disposition": "attachment; filename*=UTF-8''interview.md", "x-file-sha256": digest },
    });
    if (url.pathname === "/v1/saved-resources") return Response.json({ ...page, items: [], total: 0, categories: [] });
    return new Response(null, { status: 204 });
  };
  try {
    const preview = await previewSavedResourceFile(id, file);
    const saved = await uploadSavedResourceFile(id, file, preview, {
      expected_revision: 0, title: "面试笔记", category: "面试准备", note: "", tags: [],
    });
    assert.equal(saved.file_available, true);
    assert.equal(calls[0]?.url.search, "");
    assert.equal(JSON.parse(String(calls[0]?.init?.body)).file_format, "md");
    assert.equal(calls[1]?.init?.method, "PUT");
    assert.equal(calls[1]?.url.search, "");
    assert.equal(JSON.parse(String(calls[1]?.init?.body)).expected_sha256, digest);
    assert.equal(calls[2]?.init?.method ?? "GET", "GET");
    assert.deepEqual(await downloadSavedResourceFile(id), { blob: new Blob([bytes]), fileName: file.name, sha256: digest });
    await deleteSavedResourceFile(id, 1);
    assert.equal(calls[3]?.init?.method, "DELETE");
    await fetchSavedResources({ kind: "file" });
    assert.equal(calls[4]?.url.searchParams.get("kind"), "file");
  } finally { globalThis.fetch = original; }
});

test("file download rejects bytes that do not match the server SHA-256", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => new Response("modified", {
    headers: { "content-disposition": "attachment; filename*=UTF-8''notes.txt", "x-file-sha256": "0".repeat(64) },
  });
  try { await assert.rejects(downloadSavedResourceFile(id), /校验失败/); }
  finally { globalThis.fetch = original; }
});

test("没改动时保存按钮置灰并说明原因，新建资料不拦", () => {
  const draft = { title: "合成资料", note: "" };
  const original = JSON.stringify(draft);
  assert.equal(savedResourceSaveHint(original, draft, false, false), "还没有改动，改完再保存。");
  assert.equal(savedResourceSaveHint(original, { ...draft, note: "改过" }, false, false), "");
  assert.equal(savedResourceSaveHint(original, draft, true, false), "");
  assert.equal(savedResourceSaveHint(original, draft, false, true), "");
});

test("one deletion includes explicit file choices and different revisions, and rejects partial receipts", async () => {
  const original = globalThis.fetch;
  const items = [{ id, revision: 1, delete_file: true }, { id: "00000000-0000-4000-8000-000000000085", revision: 3, delete_file: false }];
  let calls = 0;
  try {
    globalThis.fetch = async (_, init) => {
      assert.deepEqual(JSON.parse(String(init?.body)), { items });
      calls++;
      return Response.json({ removed: calls === 1 ? 2 : 1 });
    };
    assert.equal(await removeResources(items), 2);
    assert.equal(calls, 1);
    await assert.rejects(removeResources(items), /删除结果/);
    await assert.rejects(removeResources([items[0]!, items[0]!]), /删除参数/);
    assert.equal(calls, 2);
  } finally { globalThis.fetch = original; }
});
