import assert from "node:assert/strict";
import { test } from "node:test";
import { createJobDiscovery, createPreparationPlan, fetchJobDiscovery, fetchJobDiscoveryRun, fetchJobIntent, fetchNowcoderComparison, fetchPreparationDrafts, fetchPreparationPlan, latestDraftsByRole, saveNowcoderRole, fetchRoles, fetchRolePreparationContext, fetchRoleProfileComparison, parseRoleUrl, RoleApiError, roleContextMatches, roleDraftSaveHint, roleSourceLines, saveRole, saveRoleRequirementDecision, setJobDismissal, type CreatePreparationPlanInput, type RolePreparationContext } from "./roles-api.ts";

const role = {
  id: "00000000-0000-4000-8000-000000000001",
  revision: 2,
  title: "后端工程师",
  company: "示例公司",
  location: "杭州",
  source_kind: "user_url" as const,
  source_url: "https://jobs.example.invalid/1",
  description: "服务端开发",
  content_sha256: "a".repeat(64),
  created_at: "2026-11-15T12:00:00Z",
  archived: false,
};

test("编辑岗位未改动时给出说明，拦下假保存", () => {
  const draft = { title: role.title, company: role.company ?? "", location: role.location ?? "", text: role.description, url: role.source_url ?? "" };
  const original = JSON.stringify(draft);
  assert.equal(roleDraftSaveHint(original, draft, false), "还没有改动，改完再保存。");
  assert.equal(roleDraftSaveHint(original, { ...draft, title: "改过的岗位" }, false), "");
  assert.equal(roleDraftSaveHint(original, { ...draft, text: "改过的岗位要求" }, false), "");
  assert.equal(roleDraftSaveHint(original, draft, true), "");
});

test("job dismissal persists the recommendation identity and supports undo", async () => {
  const original = globalThis.fetch;
  const bodies: unknown[] = [];
  globalThis.fetch = async (input, init) => {
    assert.equal(String(input), "http://127.0.0.1:8000/v1/jobs/dismissals");
    assert.equal(init?.method, "POST");
    bodies.push(JSON.parse(String(init?.body)));
    return new Response(null, { status: 204 });
  };
  try {
    await setJobDismissal(475531, true);
    await setJobDismissal(475531, false);
    assert.deepEqual(bodies, [
      { platform: "nowcoder", platform_job_id: 475531, dismissed: true },
      { platform: "nowcoder", platform_job_id: 475531, dismissed: false },
    ]);
    await assert.rejects(setJobDismissal(0, true));
  } finally { globalThis.fetch = original; }
});

test("role preparation context is renderable only for the URL role and matching comparison", () => {
  const context = {
    role: { id: role.id },
    comparison: { role_id: role.id },
  } as RolePreparationContext;
  assert.equal(roleContextMatches(role.id, context), true);
  assert.equal(roleContextMatches("00000000-0000-4000-8000-000000000009", context), false);
  assert.equal(roleContextMatches(role.id, {
    ...context,
    comparison: { role_id: "other" } as unknown as RolePreparationContext["comparison"],
  }), false);
  assert.equal(roleContextMatches(role.id, null), false);
});

test("role source lines match Python splitlines for CR and Unicode boundaries", () => {
  assert.deepEqual(
    roleSourceLines("公司介绍\rMust Have\u2028Python\u0085Redis\n"),
    ["公司介绍", "Must Have", "Python", "Redis"],
  );
  assert.deepEqual(roleSourceLines("one\r\ntwo\nthree"), ["one", "two", "three"]);
});

test("job intent reads the server suggestion and validates each state", async () => {
  const original = globalThis.fetch;
  try {
    const suggested = {
      schema_version: "job-intent-suggestion-v1",
      profile_revision: 3,
      status: "suggested",
      target: null,
      candidates: [{
        target: "后端工程师",
        evidence: [
          { section: "work", title: "支付平台开发", matched_terms: ["Python", "FastAPI"] },
          { section: "projects", title: "订单服务", matched_terms: ["PostgreSQL"] },
        ],
      }],
    };
    globalThis.fetch = async (input, init) => {
      assert.equal(String(input), "http://127.0.0.1:8000/v1/profile/job-intent");
      assert.equal(init?.method, undefined);
      return Response.json(suggested);
    };
    assert.deepEqual(await fetchJobIntent(), suggested);

    globalThis.fetch = async () => Response.json({
      schema_version: "job-intent-suggestion-v1", profile_revision: 4,
      status: "confirmed", target: "平台工程师", candidates: [],
    });
    assert.equal((await fetchJobIntent()).target, "平台工程师");

    globalThis.fetch = async () => Response.json({
      schema_version: "job-intent-suggestion-v1", profile_revision: 0,
      status: "insufficient", target: null, candidates: [],
    });
    assert.equal((await fetchJobIntent()).status, "insufficient");

    for (const invalid of [
      { ...suggested, schema_version: "job-intent-suggestion-v2" },
      { ...suggested, profile_revision: -1 },
      { ...suggested, status: "confirmed", target: null, candidates: [] },
      { ...suggested, status: "confirmed", target: "后端工程师" },
      { ...suggested, status: "suggested", candidates: [] },
      { ...suggested, status: "insufficient", candidates: suggested.candidates },
      { ...suggested, candidates: [{ ...suggested.candidates[0], evidence: [] }] },
      { ...suggested, candidates: [{
        ...suggested.candidates[0],
        evidence: [{ ...suggested.candidates[0]!.evidence[0], section: "other" }],
      }] },
      { ...suggested, candidates: [{
        ...suggested.candidates[0],
        evidence: [{ ...suggested.candidates[0]!.evidence[0], matched_terms: [""] }],
      }] },
      { ...suggested, candidates: [suggested.candidates[0], suggested.candidates[0]] },
    ]) {
      globalThis.fetch = async () => Response.json(invalid);
      await assert.rejects(fetchJobIntent());
    }
  } finally {
    globalThis.fetch = original;
  }
});

test("Nowcoder discovery validates persisted results and uses the current-identity API", async () => {
  const original = globalThis.fetch;
  const run = {
    id: "00000000-0000-4000-8000-000000000002",
    query: "测试开发", city: "重庆", status: "succeeded", error_code: null,
    scanned_count: 3, skipped_count: 1, discovered_count: 2,
    created_at: role.created_at, updated_at: role.created_at,
  };
  const posting = {
    platform: "nowcoder", platform_job_id: 475531, title: "测试开发工程师",
    company: "传音控股", city: "重庆", salary: "面议", requirements: "熟悉 Python",
    duties: "负责质量保障", career: "测试开发",
    source_url: "https://www.nowcoder.com/jobs/detail/475531",
    fetched_at: role.created_at, deliver_end: null, status: "active",
  };
  const snapshot = {
    schema_version: "job-discovery-snapshot-v1",
    platforms: [{ platform: "nowcoder", status: "available", error_code: null,
      last_success_at: role.created_at, last_success_run: run, latest_run: run, records: [posting] }],
  };
  try {
    globalThis.fetch = async (input, init) => {
      assert.equal(String(input), "http://127.0.0.1:8000/v1/jobs");
      assert.equal(init?.method, undefined);
      return Response.json(snapshot);
    };
    assert.deepEqual(await fetchJobDiscovery(), snapshot);
    globalThis.fetch = async () => Response.json({ ...snapshot, platforms: [{
      ...snapshot.platforms[0], records: [{ ...posting, status: "unknown" }],
    }] });
    const item = (await fetchJobDiscovery()).platforms[0]!.records[0]!;
    assert.equal(item.status, "unknown");
    const recommendationReason = { skill: "Python", profile_title: "后端项目" };
    globalThis.fetch = async () => Response.json({ ...snapshot, platforms: [{
      ...snapshot.platforms[0], records: [{ ...posting, recommendation_reason: recommendationReason }],
    }] });
    assert.deepEqual((await fetchJobDiscovery()).platforms[0]!.records[0]!.recommendation_reason, recommendationReason);
    globalThis.fetch = async () => Response.json({ ...snapshot, platforms: [{
      ...snapshot.platforms[0], records: [{ ...posting, recommendation_reason: { skill: 1, profile_title: "后端项目" } }],
    }] });
    assert.equal((await fetchJobDiscovery()).platforms[0]!.records[0]!.recommendation_reason, null);
    const comparison = {
      job_id: posting.platform_job_id, fetched_at: posting.fetched_at, profile_revision: 1,
      requirements: [{ line: 1, text: "熟悉 Python", status: "related_background", profile_entries: [{ id: "work-1", title: "后端项目" }] }],
    };
    globalThis.fetch = async (input, init) => {
      const url = new URL(String(input));
      assert.equal(url.pathname, "/v1/jobs/nowcoder/475531/comparison");
      assert.equal(url.searchParams.get("fetched_at"), posting.fetched_at);
      assert.equal(init?.method, undefined);
      return Response.json(comparison);
    };
    const signal = new AbortController().signal;
    assert.deepEqual(await fetchNowcoderComparison(item, signal), comparison);
    globalThis.fetch = async () => Response.json({ ...comparison, job_id: 999 });
    await assert.rejects(fetchNowcoderComparison(item, signal));
    globalThis.fetch = async () => Response.json({ ...comparison, fetched_at: "2026-11-01T00:00:00Z" });
    await assert.rejects(fetchNowcoderComparison(item, signal));
    const requestId = role.id;
    const saved = { ...role, source_url: posting.source_url, source_kind: "platform" };
    globalThis.fetch = async (input, init) => {
      assert.equal(String(input), "http://127.0.0.1:8000/v1/jobs/nowcoder/475531/save");
      assert.equal(init?.method, "POST");
      assert.deepEqual(JSON.parse(String(init?.body)), { request_id: requestId, fetched_at: posting.fetched_at });
      return Response.json(saved);
    };
    assert.deepEqual(await saveNowcoderRole(item, requestId), saved);

    globalThis.fetch = async (input, init) => {
      assert.equal(String(input), "http://127.0.0.1:8000/v1/jobs/discover");
      assert.equal(init?.method, "POST");
      const body = JSON.parse(String(init?.body));
      assert.equal(body.query, "测试开发");
      assert.equal(body.city, "重庆");
      assert.equal(body.limit, 30);
      assert.equal(body.platform, "nowcoder");
      assert.equal(typeof body.request_id, "string");
      assert.equal(JSON.stringify(body).includes("个人背景"), false);
      return Response.json(run, { status: 202 });
    };
    assert.deepEqual(await createJobDiscovery("测试开发", "重庆"), run);

    globalThis.fetch = async (input) => {
      assert.equal(String(input), `http://127.0.0.1:8000/v1/jobs/discovery-runs/${run.id}`);
      return Response.json(run);
    };
    assert.deepEqual(await fetchJobDiscoveryRun(run.id), run);

    globalThis.fetch = async () => Response.json({ ...snapshot, platforms: [{
      ...snapshot.platforms[0], records: [{ ...posting, source_url: "https://example.invalid/job" }],
    }] });
    await assert.rejects(fetchJobDiscovery());

    const previousServer = { ...snapshot, platforms: [
      { platform: "zhipin", records: [{ platform_job_id: 9007199254740994 }] },
      ...snapshot.platforms,
    ] };
    globalThis.fetch = async () => Response.json(previousServer);
    assert.deepEqual(await fetchJobDiscovery(), snapshot);
  } finally {
    globalThis.fetch = original;
  }
});

test("role list uses the server endpoint and validates snapshots", async () => {
  const original = globalThis.fetch;
  let url = "";
  globalThis.fetch = async (input) => {
    url = String(input);
    return Response.json([role]);
  };
  try {
    assert.deepEqual(await fetchRoles(), [role]);
    assert.equal(url, "http://127.0.0.1:8000/v1/roles");
  } finally {
    globalThis.fetch = original;
  }
});

test("platform roles read saved source metadata and reject incomplete provenance", async () => {
  const original = globalThis.fetch;
  const platform = { ...role, source_kind: "platform" as const, source_url: "https://www.nowcoder.com/jobs/detail/123" };
  const discovered = {
    ...platform,
    discovery_provider: "nowcoder", provider_job_id: "123",
    published_at: null, fetched_at: "2026-11-15T12:00:00Z", availability: "listed_at_fetch",
  };
  let payload: unknown = [discovered, platform];
  globalThis.fetch = async () => Response.json(payload);
  try {
    assert.deepEqual(await fetchRoles(), [discovered, platform]);
    for (const bad of [
      { ...discovered, fetched_at: null },
      { ...discovered, source_kind: "user_url" },
      { ...discovered, availability: "inferred" },
    ]) {
      payload = [bad];
      await assert.rejects(fetchRoles());
    }
  } finally { globalThis.fetch = original; }
});

test("archive lists use the persisted archive filter", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async (input) => {
    assert.equal(String(input), "http://127.0.0.1:8000/v1/roles?archived=true");
    return Response.json([{ ...role, archived: true }]);
  };
  try {
    assert.equal((await fetchRoles(true))[0]?.archived, true);
  } finally { globalThis.fetch = original; }
});

test("role URL parser posts the supplied URL and validates the preview", async () => {
  const original = globalThis.fetch;
  let sent: Request | undefined;
  globalThis.fetch = async (input, init) => {
    sent = new Request(input, init);
    return Response.json({ title: "Python 后端", company: "示例公司", location: null, description: "岗位原文" });
  };
  try {
    assert.deepEqual(await parseRoleUrl("https://www.nowcoder.com/jobs/detail/1"), {
      title: "Python 后端", company: "示例公司", location: null, description: "岗位原文",
    });
    assert.equal(new URL(sent!.url).pathname, "/v1/roles/parse");
    assert.deepEqual(await sent?.json(), { url: "https://www.nowcoder.com/jobs/detail/1" });
  } finally { globalThis.fetch = original; }
});

test("role preview rejects malformed fields and preserves safe server error codes", async () => {
  const original = globalThis.fetch;
  try {
    const preview = { title: "后端", company: null, location: null, description: "岗位原文" };
    for (const change of [
      { title: " " }, { description: "" }, { company: "a".repeat(121) },
      { location: 42 }, { description: "a".repeat(12001) },
    ]) {
      globalThis.fetch = async () => Response.json({ ...preview, ...change });
      await assert.rejects(parseRoleUrl("https://www.nowcoder.com/jobs/detail/1"));
    }
    globalThis.fetch = async () => Response.json({ error: { code: "JOB_UNAVAILABLE", message: "private detail" } }, { status: 422 });
    await assert.rejects(parseRoleUrl("https://www.nowcoder.com/jobs/detail/1"), (error: unknown) =>
      error instanceof RoleApiError && error.status === 422 && error.code === "JOB_UNAVAILABLE" && !error.message.includes("private"));
    globalThis.fetch = async () => Response.json({ error: { code: "<script>untrusted</script>" } }, { status: 502 });
    await assert.rejects(parseRoleUrl("https://www.nowcoder.com/jobs/detail/1"), (error: unknown) =>
      error instanceof RoleApiError && error.status === 502 && error.code === null);
  } finally { globalThis.fetch = original; }
});

test("unsafe source URLs and malformed server records are rejected", async () => {
  const original = globalThis.fetch;
  try {
    for (const changes of [
      { source_url: "javascript:alert(1)" },
      { source_url: "https://name:password@example.invalid/job" },
      { id: "invalid" }, { created_at: "yesterday" },
      { revision: 100001 }, { title: " " }, { archived: "false" },
    ]) {
      globalThis.fetch = async () => Response.json([{ ...role, ...changes }]);
      await assert.rejects(fetchRoles());
    }
  } finally { globalThis.fetch = original; }
});

test("role save sends revision and idempotency fields and surfaces conflicts", async () => {
  const original = globalThis.fetch;
  let sent: Request | undefined;
  globalThis.fetch = async (input, init) => {
    sent = new Request(input, init);
    return Response.json(role);
  };
  try {
    const result = await saveRole({
      id: role.id,
      request_id: "00000000-0000-4000-8000-000000000002",
      expected_revision: 1,
      title: role.title,
      company: role.company,
      location: role.location,
      source_kind: role.source_kind,
      source_url: role.source_url,
      description: role.description,
    });
    assert.equal(result.revision, 2);
    assert.equal(sent?.method, "PUT");
    assert.equal(new URL(sent!.url).pathname, `/v1/roles/${role.id}`);
    assert.deepEqual(await sent?.json(), {
      role_id: role.id,
      request_id: "00000000-0000-4000-8000-000000000002",
      expected_revision: 1,
      title: role.title,
      company: role.company,
      location: role.location,
      source_kind: role.source_kind,
      source_url: role.source_url,
      description: role.description,
    });
  } finally {
    globalThis.fetch = original;
  }

  globalThis.fetch = async () => new Response("{}", { status: 409 });
  try {
    await assert.rejects(fetchRoles(), (error: unknown) => error instanceof RoleApiError && error.status === 409);
  } finally {
    globalThis.fetch = original;
  }
});

test("editing or archiving a platform role cannot assert server provenance", async () => {
  const original = globalThis.fetch;
  try {
    for (const sourceUrl of [role.source_url, null]) {
      globalThis.fetch = async (_url, init) => {
        const body = JSON.parse(String(init?.body));
        assert.equal(body.source_kind, sourceUrl ? "user_url" : "manual");
        assert.equal(body.source_url, sourceUrl);
        assert.equal(body.archived, true);
        return Response.json({ ...role, source_url: sourceUrl, source_kind: body.source_kind, archived: true });
      };
      await saveRole({
        ...role, source_kind: "platform", source_url: sourceUrl, archived: true,
        expected_revision: role.revision, request_id: "00000000-0000-4000-8000-000000000003",
      });
    }
  } finally { globalThis.fetch = original; }
});

test("role profile comparison reads the single-role API and validates unknowns", async () => {
  const original = globalThis.fetch;
  const roleId = role.id;
  let url = "";
  globalThis.fetch = async (input) => {
    url = String(input);
    return Response.json({
      schema_version: "role-profile-comparison-v1", role_id: roleId,
      role_revision: 2, role_sha256: "b".repeat(64), profile_revision: 4,
      profile_sha256: "a".repeat(64),
      requirements: [
        { line: 1, text: "Python 开发", status: "related_background", profile_entries: [{ id: "work-1", title: "平台工程师" }] },
        { line: 2, text: "Kubernetes", status: "not_mentioned", profile_entries: [] },
      ],
      summary: { requirement_count: 2, related_background_count: 1, not_mentioned_count: 1 },
      comparison_sha256: "c".repeat(64), interpretation: "not_mentioned_means_unknown",
    });
  };
  try {
    const result = await fetchRoleProfileComparison(roleId);
    assert.equal(url, "http://127.0.0.1:8000/v1/roles/" + roleId + "/profile-comparison");
    assert.equal(result.requirements[1]?.status, "not_mentioned");
    assert.equal(result.interpretation, "not_mentioned_means_unknown");
  } finally { globalThis.fetch = original; }
});

test("role preparation context requires role, profile, and comparison to share revisions", async () => {
  const original = globalThis.fetch;
  const context = {
    schema_version: "role-preparation-context-v1", role,
    profile: { revision: 4, content_sha256: "c".repeat(64) },
    comparison: {
      schema_version: "role-profile-comparison-v1", role_id: role.id, role_revision: role.revision,
      role_sha256: role.content_sha256, profile_revision: 4, profile_sha256: "c".repeat(64),
      requirements: [], summary: { requirement_count: 0, related_background_count: 0, not_mentioned_count: 0 },
      comparison_sha256: "d".repeat(64), interpretation: "not_mentioned_means_unknown",
    },
  };
  globalThis.fetch = async (input) => {
    assert.equal(String(input), `http://127.0.0.1:8000/v1/roles/${role.id}/preparation-context`);
    return Response.json(context);
  };
  try {
    const result = await fetchRolePreparationContext(role.id);
    assert.equal(result.profile.revision, result.comparison.profile_revision);
    assert.equal(result.role.revision, result.comparison.role_revision);
    globalThis.fetch = async () => Response.json(context);
    await assert.rejects(fetchRolePreparationContext("00000000-0000-4000-8000-000000000090"), /版本不一致/);
    globalThis.fetch = async () => Response.json({
      ...context, comparison: { ...context.comparison, profile_revision: 3 },
    });
    await assert.rejects(fetchRolePreparationContext(role.id), /版本不一致/);
  } finally { globalThis.fetch = original; }
});

test("role preparation context accepts legacy rows and validates additive source details", async () => {
  const original = globalThis.fetch;
  const baseContext = {
    schema_version: "role-preparation-context-v1", role,
    profile: { revision: 4, content_sha256: "c".repeat(64) },
    comparison: {
      schema_version: "role-profile-comparison-v1", role_id: role.id, role_revision: role.revision,
      role_sha256: role.content_sha256, profile_revision: 4, profile_sha256: "c".repeat(64),
      requirements: [{
        line: 1, text: "必须熟悉 Python", status: "related_background",
        profile_entries: [{ id: "work-1", title: "平台工程师" }],
      }],
      summary: { requirement_count: 1, related_background_count: 1, not_mentioned_count: 0 },
      comparison_sha256: "d".repeat(64), interpretation: "not_mentioned_means_unknown",
    },
  };
  try {
    globalThis.fetch = async () => Response.json(baseContext);
    assert.deepEqual((await fetchRolePreparationContext(role.id)).comparison.requirements[0]?.profile_entries, [
      { id: "work-1", title: "平台工程师" },
    ]);

    const detailed = {
      ...baseContext,
      comparison: {
        ...baseContext.comparison,
        requirements: [{
          ...baseContext.comparison.requirements[0],
          source_line: 1,
          source_text: "服务端开发",
          priority: "required",
          profile_entries: [{
            id: "work-1", title: "平台工程师",
            excerpt: "使用 Python 维护平台服务。",
          }],
        }],
      },
    };
    const decision = {
      requirement_line: 1, requirement_sha256: "e".repeat(64), revision: 0,
      is_current: false, status: null, detail: null, origin: null,
    };
    globalThis.fetch = async () => Response.json({
      ...detailed, decisions: [decision], decisions_sha256: "f".repeat(64),
    });
    assert.deepEqual((await fetchRolePreparationContext(role.id)).decisions, [decision]);

    globalThis.fetch = async () => Response.json({
      ...detailed, decisions: [{ ...decision, requirement_line: 2 }], decisions_sha256: "f".repeat(64),
    });
    await assert.rejects(fetchRolePreparationContext(role.id), /岗位自述/);

    globalThis.fetch = async () => Response.json(detailed);
    const result = await fetchRolePreparationContext(role.id);
    assert.equal(result.comparison.requirements[0]?.source_line, 1);
    assert.equal(result.comparison.requirements[0]?.source_text, "服务端开发");
    assert.equal(result.comparison.requirements[0]?.priority, "required");
    assert.equal(
      result.comparison.requirements[0]?.profile_entries[0]?.excerpt,
      "使用 Python 维护平台服务。",
    );

    globalThis.fetch = async () => Response.json({
      ...detailed,
      comparison: {
        ...detailed.comparison,
        requirements: [{ ...detailed.comparison.requirements[0], source_line: 0 }],
      },
    });
    await assert.rejects(fetchRolePreparationContext(role.id), /岗位准备上下文/);
  } finally { globalThis.fetch = original; }
});

test("role comparison rejects ambiguous skill coverage flags", async () => {
  const original = globalThis.fetch;
  const comparison = {
    schema_version: "role-profile-comparison-v1", role_id: role.id, role_revision: 1,
    role_sha256: "a".repeat(64), profile_revision: 2, profile_sha256: "b".repeat(64),
    requirements: [{ line: 1, text: "Python", status: "not_mentioned", profile_entries: [] }],
    summary: { requirement_count: 1, related_background_count: 0, not_mentioned_count: 1 },
    comparison_sha256: "c".repeat(64), interpretation: "not_mentioned_means_unknown",
  };
  const requirement = comparison.requirements[0]!;
  const skill = { name: "Python", mentioned: false };
  try {
    globalThis.fetch = async () => Response.json({
      ...comparison, requirements: [{ ...requirement, skill_coverage: [skill] }],
    });
    assert.deepEqual((await fetchRoleProfileComparison(role.id)).requirements[0]?.skill_coverage, [skill]);
    globalThis.fetch = async () => Response.json({
      ...comparison, requirements: [{ ...requirement, skill_coverage: [{ ...skill, mentioned: "false" }] }],
    });
    await assert.rejects(fetchRoleProfileComparison(role.id), /对照数据格式/);
  } finally { globalThis.fetch = original; }
});

test("preparation plan persists only the selected deliverables and duration", async () => {
  const original = globalThis.fetch;
  const input: CreatePreparationPlanInput = {
    request_id: "00000000-0000-4000-8000-000000000009", role_id: role.id,
    role_revision: 2, role_sha256: role.content_sha256, profile_revision: 4,
    profile_sha256: "c".repeat(64), deliverables: ["gap_report", "interview_checklist"],
    time_budget_seconds: 600,
  };
  const snapshot = {
    schema_version: "interview-preparation-plan-v1",
    role: { id: role.id, revision: 2, sha256: role.content_sha256, title: role.title, company: role.company, description: role.description },
    profile: { version_id: "00000000-0000-4000-8000-000000000004", revision: 4, sha256: input.profile_sha256 }, preparation_focus: [],
    deliverables: [...input.deliverables], time_budget_seconds: 600,
    generation: { kind: "deterministic_saved_text_comparison", external_processing: false, interpretation: "not_mentioned_means_unknown" },
  };
  let sent: Request | undefined;
  globalThis.fetch = async (url, init) => {
    sent = new Request(url, init);
    return Response.json({ id: "00000000-0000-4000-8000-000000000005", created_at: "2026-11-16T00:00:00Z", snapshot, digest: "d".repeat(64) }, { status: 201 });
  };
  try {
    const result = await createPreparationPlan(input);
    assert.equal(new URL(sent!.url).pathname, "/v1/interview-preparation-plans");
    assert.equal(sent?.method, "POST");
    assert.deepEqual(await sent?.json(), input);
    assert.equal(result.snapshot.time_budget_seconds, 600);
  } finally { globalThis.fetch = original; }
});

test("preparation plan carries the custom focus and interview date and rejects a receipt that lost them", async () => {
  const original = globalThis.fetch;
  const input: CreatePreparationPlanInput = {
    request_id: "00000000-0000-4000-8000-00000000000a", role_id: role.id,
    role_revision: 2, role_sha256: role.content_sha256, profile_revision: 4,
    profile_sha256: "c".repeat(64), deliverables: ["gap_report"],
    time_budget_seconds: 1200, focus: "重点演练高并发缓存一致性", interview_date: "2026-12-30",
  };
  const snapshot = {
    schema_version: "interview-preparation-plan-v1",
    role: { id: role.id, revision: 2, sha256: role.content_sha256, title: role.title, company: role.company, description: role.description },
    profile: { version_id: "00000000-0000-4000-8000-000000000004", revision: 4, sha256: input.profile_sha256 },
    preparation_focus: [], deliverables: [...input.deliverables], time_budget_seconds: 1200,
    focus: input.focus, interview_date: input.interview_date,
    generation: { kind: "deterministic_saved_text_comparison", external_processing: false, interpretation: "not_mentioned_means_unknown" },
  };
  let sent: Request | undefined;
  globalThis.fetch = async (url, init) => {
    sent = new Request(url, init);
    return Response.json({ id: "00000000-0000-4000-8000-000000000005", created_at: "2026-11-16T00:00:00Z", snapshot, digest: "d".repeat(64) }, { status: 201 });
  };
  try {
    const result = await createPreparationPlan(input);
    assert.deepEqual(await sent?.json(), input);
    assert.equal(result.snapshot.focus, "重点演练高并发缓存一致性");
    assert.equal(result.snapshot.interview_date, "2026-12-30");
    globalThis.fetch = async () => Response.json({
      id: "00000000-0000-4000-8000-000000000005", created_at: "2026-11-16T00:00:00Z",
      snapshot: { ...snapshot, focus: undefined }, digest: "d".repeat(64),
    }, { status: 201 });
    // 服务没把用户填写的准备重点存下来时不能当成保存成功。
    await assert.rejects(createPreparationPlan(input), /没有保存这次填写的准备重点/);
    globalThis.fetch = async () => Response.json({
      id: "00000000-0000-4000-8000-000000000005", created_at: "2026-11-16T00:00:00Z",
      snapshot: { ...snapshot, interview_date: undefined }, digest: "d".repeat(64),
    }, { status: 201 });
    await assert.rejects(createPreparationPlan(input), /没有保存这次填写的面试时间/);
  } finally { globalThis.fetch = original; }
});

test("a legacy receipt whose focus holds the role requirement list stays readable", async () => {
  const original = globalThis.fetch;
  const requirement = { line: 1, role_requirement: "熟悉 Java", status: "not_mentioned", related_background: [] };
  const snapshot = {
    schema_version: "interview-preparation-plan-v1",
    role: { id: role.id, revision: 2, sha256: role.content_sha256, title: role.title, company: role.company, description: role.description },
    profile: { version_id: "00000000-0000-4000-8000-000000000004", revision: 4, sha256: "c".repeat(64) },
    preparation_focus: [requirement], deliverables: ["gap_report"], time_budget_seconds: 1200,
    focus: [requirement], interview_date: "2026-12-30",
    generation: { kind: "deterministic_saved_text_comparison", external_processing: false, interpretation: "not_mentioned_means_unknown" },
  };
  globalThis.fetch = async () => Response.json({
    id: "00000000-0000-4000-8000-000000000005", created_at: "2026-11-16T00:00:00Z",
    snapshot, digest: "d".repeat(64),
  }, { status: 201 });
  try {
    // 521f198a 之前写出的旧草案 focus 里是岗位要求数组：按「没有填写重点」处理，
    // 其余字段照常可用，不能因为这一条旧数据整份草案打不开。
    const fetched = await fetchPreparationPlan("00000000-0000-4000-8000-000000000005");
    assert.equal(fetched.legacy_focus, true);
    assert.equal(fetched.snapshot.focus, undefined);
    assert.equal(fetched.snapshot.interview_date, "2026-12-30");
  } finally { globalThis.fetch = original; }
});

test("preparation draft catalog is a read-only summary request", async () => {
  const original = globalThis.fetch;
  const id = "00000000-0000-4000-8000-000000000007";
  let sent: Request | undefined;
  globalThis.fetch = async (url, init) => {
    sent = new Request(url, init);
    return Response.json([{
      id,
      role_title: "LangGraph 应用工程师",
      created_at: "2026-11-25T08:00:00Z",
      owner_id: "00000000-0000-4000-8000-000000000008",
      snapshot: { profile: { revision: 9 } },
    }]);
  };
  try {
    const result = await fetchPreparationDrafts();
    assert.equal(sent?.method, "GET");
    assert.equal(sent?.body, null);
    assert.equal(sent?.credentials, "include");
    assert.equal(sent?.headers.get("content-type"), null);
    assert.equal(new URL(sent!.url).pathname, "/v1/interview-preparation-plans");
    assert.deepEqual(result, [{
      id,
      role_title: "LangGraph 应用工程师",
      created_at: "2026-11-25T08:00:00Z",
    }]);

    globalThis.fetch = async () => Response.json([{ id, role_title: "", created_at: "invalid" }]);
    await assert.rejects(fetchPreparationDrafts(), /准备草案/);
  } finally { globalThis.fetch = original; }
});

test("draft history keeps the newest draft per role and counts the rest", () => {
  const drafts = [
    { id: "00000000-0000-4000-8000-000000000011", role_title: "Java 后端工程师", created_at: "2026-12-09T22:52:09Z" },
    { id: "00000000-0000-4000-8000-000000000012", role_title: "Java 后端工程师", created_at: "2026-12-09T13:01:30Z" },
    { id: "00000000-0000-4000-8000-000000000013", role_title: "数据工程师", created_at: "2026-12-08T08:00:00Z" },
  ];
  assert.deepEqual(latestDraftsByRole(drafts), [
    { ...drafts[0], count: 2 },
    { ...drafts[2], count: 1 },
  ]);
});


test("saving a self-report transmits the exact comparison binding and rejects a mismatched receipt", async () => {
  const original = globalThis.fetch;
  const requestId = "00000000-0000-4000-8000-000000000010";
  const decision = {
    requirement_line: 2, requirement_sha256: "e".repeat(64), revision: 3,
    is_current: false, status: null, detail: null, origin: null,
  } as const;
  const profile = { revision: 4, content_sha256: "b".repeat(64) };
  const payload = {
    request_id: requestId, expected_revision: 3,
    role_revision: 2, role_sha256: role.content_sha256,
    profile_revision: 4, profile_sha256: profile.content_sha256,
    requirement_sha256: decision.requirement_sha256, status: "has_experience", detail: "调优过查询",
  };
  const receipt = {
    role_id: role.id, role_revision: 2, role_sha256: role.content_sha256,
    profile_revision: 4, profile_sha256: profile.content_sha256,
    requirement_line: 2, requirement_sha256: decision.requirement_sha256, revision: 4,
    status: "has_experience", detail: "调优过查询", origin: "user_self_report",
    created_at: "2026-11-25T12:00:00Z",
  };
  try {
    globalThis.fetch = async (url, init) => {
      assert.match(String(url), new RegExp("/v1/roles/" + role.id + "/requirements/2/decision$"));
      assert.equal(init?.method, "PUT");
      assert.deepEqual(JSON.parse(String(init?.body)), payload);
      return Response.json(receipt);
    };
    await saveRoleRequirementDecision({ role, profile }, decision, requestId, "has_experience", "调优过查询");
    globalThis.fetch = async () => Response.json({ ...receipt, requirement_line: 1 });
    await assert.rejects(
      saveRoleRequirementDecision({ role, profile }, decision, requestId, "has_experience", "调优过查询"),
      /岗位自述/,
    );
  } finally { globalThis.fetch = original; }
});

test("draft history distinguishes the same job title at different employers", async () => {
  const original = globalThis.fetch;
  const drafts = ["甲公司", "乙公司"].map((company, index) => ({
    id: `00000000-0000-4000-8000-00000000001${index}`, role_id: `00000000-0000-4000-8000-00000000002${index}`,
    role_company: company, role_title: "后端工程师", created_at: "2026-12-09T22:52:09Z",
  }));
  try {
    globalThis.fetch = async () => Response.json(drafts);
    assert.deepEqual(latestDraftsByRole(await fetchPreparationDrafts()), drafts.map((draft) => ({ ...draft, count: 1 })));
    globalThis.fetch = async () => Response.json([{ ...drafts[0], role_id: "bad" }]);
    await assert.rejects(fetchPreparationDrafts(), /准备草案/);
  } finally { globalThis.fetch = original; }
});

test("follow-up receipts bind unique answers to actual requirement lines and their questions", async () => {
  const original = globalThis.fetch;
  const id = "00000000-0000-4000-8000-000000000005";
  const answer = { line: 1, answer: "曾做过这个项目" };
  const snapshot = {
    schema_version: "interview-preparation-plan-v1",
    role: { id: role.id, revision: 2, sha256: role.content_sha256, title: role.title, company: role.company, description: role.description },
    profile: { version_id: "00000000-0000-4000-8000-000000000004", revision: 4, sha256: "c".repeat(64) },
    preparation_focus: [{ line: 1, role_requirement: "编程", status: "not_mentioned", related_background: [], self_report_status: "has_experience" }],
    deliverables: ["interview_checklist"], time_budget_seconds: 600,
    followup_task_id: "00000000-0000-4000-8000-000000000003", followup_answers: [answer],
    followup_questions: [{ line: 1, prompt: "举例说明" }],
    generation: { kind: "deterministic_saved_text_comparison", external_processing: false, interpretation: "not_mentioned_means_unknown" },
  };
  const serve = (patch: object) => {
    globalThis.fetch = async () => Response.json({ id, created_at: "2026-11-16T00:00:00Z", snapshot: { ...snapshot, ...patch }, digest: "d".repeat(64) });
  };
  try {
    serve({});
    assert.deepEqual((await fetchPreparationPlan(id)).snapshot.followup_answers, [answer]);
    for (const patch of [
      { followup_task_id: undefined }, { followup_answers: [] }, { followup_answers: [answer, answer], followup_questions: undefined },
      { followup_answers: [{ line: 2, answer: "越界" }] }, { followup_answers: [{ line: 1, answer: "长".repeat(401) }] },
      { followup_questions: [{ line: 2, prompt: "错误要求" }] },
    ]) {
      serve(patch);
      await assert.rejects(fetchPreparationPlan(id), /经历补充/);
    }
  } finally { globalThis.fetch = original; }
});
