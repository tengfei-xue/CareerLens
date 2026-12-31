import assert from "node:assert/strict";
import { test } from "node:test";
import { fetchProfile, fetchProfileChanges, ProfileApiError, profileDraftSaveHint, saveProfile, type PersonalProfile } from "./profile-api.ts";

const profile: PersonalProfile = {
  basics: { city: "杭州", target: "后端工程师", summary: "服务端开发经历", job_city: "上海" },
  work: [{ id: "work-1", title: "后端工程师", organization: "示例公司", period: "2023 至今", description: "负责服务端开发" }],
  projects: [],
  learning: [],
};

test("profile read validates the latest version and supports an empty profile", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async (_input, init) => {
    assert.equal(init?.credentials, "include");
    return Response.json({ revision: 0, content: null });
  };
  try {
    assert.deepEqual(await fetchProfile(), { revision: 0, content: null });
  } finally {
    globalThis.fetch = original;
  }
});

test("profile read normalizes omitted background fields while preserving supplied content", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => Response.json({
    revision: 4,
    content: { basics: { summary: "后端开发经历" } },
  });
  try {
    assert.deepEqual(await fetchProfile(), {
      revision: 4,
      content: {
        basics: { city: "", target: "", summary: "后端开发经历", job_city: "" },
        work: [],
        projects: [],
        learning: [],
      },
    });
  } finally {
    globalThis.fetch = original;
  }
});

test("profile read repairs legacy resume headers without inventing missing basics", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => Response.json({
    revision: 6,
    content: {
      basics: { city: "", target: "Java 后端工程师", summary: "" },
      work: [{
        id: "work-1", title: "Java 后端开发实习生", organization: "级数信息科技有限公司",
        period: "2026.06 - 2026.09",
        description: "级数信息科技有限公司 - Java 后端开发实习生 2026.06 - 2026.09\n参与审批与消息链路维护。",
      }],
      projects: [{
        id: "project-1", title: "CareerLens - 个人求职研究 Agent 独立开发",
        organization: "", period: "",
        description: "CareerLens - 个人求职研究 Agent 独立开发\nLangGraph Celery Next.js Redis PostgreSQL",
      }],
      learning: [{
        id: "education-1", title: "河南科技学院-数据科学与大数据技术",
        organization: "", period: "2024.09 - 2028.07",
        description: "河南科技学院-数据科学与大数据技术 2024.09 - 2028.07\n专业前 5%。",
      }],
    },
  });
  try {
    const result = await fetchProfile();
    assert.equal(result.content?.basics.city, "");
    assert.deepEqual(result.content?.learning[0], {
      id: "education-1", title: "数据科学与大数据技术", organization: "河南科技学院",
      period: "2024.09 - 2028.07", description: "专业前 5%。",
    });
    assert.equal(result.content?.work[0]?.description, "参与审批与消息链路维护。");
    assert.equal(result.content?.projects[0]?.description, "LangGraph Celery Next.js Redis PostgreSQL");
  } finally {
    globalThis.fetch = original;
  }
});

test("profile read drops private-use glyphs left by PDF font maps", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => Response.json({
    revision: 7,
    content: {
      basics: { city: "", target: "Java\uE000后端工程师", summary: "熟悉\uF8FF Spring" },
      work: [{
        id: "work-1", title: "后端工程师", organization: "示例公司", period: "2026.06 - 2026.09",
        description: "维护\uE001订单服务。\uE002",
      }],
      projects: [],
      learning: [],
    },
  });
  try {
    const result = await fetchProfile();
    assert.deepEqual(result.content?.basics, {
      city: "", target: "Java后端工程师", summary: "熟悉 Spring", job_city: "",
    });
    assert.equal(result.content?.work[0]?.description, "维护订单服务。");
  } finally {
    globalThis.fetch = original;
  }
});

test("profile save sends an idempotent snapshot payload and parses the response", async () => {
  const originalFetch = globalThis.fetch;
  const originalRandomUUID = crypto.randomUUID;
  let request: Request | undefined;
  globalThis.fetch = async (input, init) => {
    request = new Request(input, init);
    return new Response(JSON.stringify({ revision: 3, content: profile, created_at: "2026-11-15T12:00:00Z" }), { status: 200 });
  };
  Object.defineProperty(crypto, "randomUUID", { configurable: true, value: () => "request-1" });
  try {
    const result = await saveProfile(2, profile, "request-1");
    assert.equal(result.revision, 3);
    assert.deepEqual(result.content, profile);
    assert.equal(request?.method, "PUT");
    assert.deepEqual(await request?.json(), { request_id: "request-1", expected_revision: 2, content: profile });
  } finally {
    globalThis.fetch = originalFetch;
    Object.defineProperty(crypto, "randomUUID", { configurable: true, value: originalRandomUUID });
  }
});

test("profile conflicts remain API errors and malformed snapshots are rejected", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => new Response("{}", { status: 409 });
  try {
    await assert.rejects(fetchProfile(), (error: unknown) => error instanceof ProfileApiError && error.status === 409);
  } finally {
    globalThis.fetch = original;
  }

  globalThis.fetch = async () => new Response(JSON.stringify({
    revision: 1,
    content: { basics: { city: 5 }, work: [], projects: [], learning: [] },
  }), { status: 200 });
  try {
    await assert.rejects(fetchProfile(), /档案数据格式无法识别/);
  } finally {
    globalThis.fetch = original;
  }
});

test("profile changes expose validated section summaries without profile contents", async () => {
  const original = globalThis.fetch;
  let requestUrl = "";
  globalThis.fetch = async (input) => {
    requestUrl = String(input);
    return new Response(JSON.stringify([{
      revision: 2, created_at: "2026-11-15T12:00:00Z", changed_sections: ["项目经历"],
    }]), { status: 200 });
  };
  try {
    assert.deepEqual(await fetchProfileChanges(5), [{
      revision: 2, created_at: "2026-11-15T12:00:00Z", changed_sections: ["项目经历"],
    }]);
    assert.match(requestUrl, /\/v1\/profile\/changes\?limit=5$/);
  } finally {
    globalThis.fetch = original;
  }

  globalThis.fetch = async () => new Response(JSON.stringify([{
    revision: 2, created_at: "2026-11-15T12:00:00Z", changed_sections: ["简历全文"],
  }]), { status: 200 });
  try {
    await assert.rejects(fetchProfileChanges(), /个人背景更新记录格式无法识别/);
  } finally {
    globalThis.fetch = original;
  }
});

test("经历没改动时保存按钮置灰并说明原因，新增经历不拦", () => {
  const entry = { id: "work-1", title: "后端工程师", organization: "示例公司", period: "2023 至今", description: "负责服务端开发" };
  assert.equal(profileDraftSaveHint(entry, { ...entry }), "还没有改动，改完再保存。");
  assert.equal(profileDraftSaveHint(entry, { ...entry, description: "改过" }), "");
  assert.equal(profileDraftSaveHint(null, { ...entry, title: "" }), "");
  assert.equal(profileDraftSaveHint(profile.basics, { ...profile.basics }), "还没有改动，改完再保存。");
  assert.equal(profileDraftSaveHint(profile.basics, { ...profile.basics, city: "北京" }), "");
});
