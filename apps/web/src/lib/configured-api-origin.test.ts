import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { test } from "node:test";

test("browser clients use the configured HTTPS API and always send credentials", () => {
  const script = `
    import assert from "node:assert/strict";
    import { fetchProfile } from "./profile-api.ts";
    import { fetchRoles } from "./roles-api.ts";
    import { fetchOperationsAccess } from "./operations-api.ts";
    const urls = [];
    globalThis.fetch = async (input, init) => {
      assert.equal(init.credentials, "include");
      urls.push(String(input));
      return new Response(null, { status: 401 });
    };
    for (const request of [fetchProfile, fetchRoles, fetchOperationsAccess]) {
      await assert.rejects(() => request());
    }
    assert.deepEqual(urls, [
      "https://api.example.test/v1/profile",
      "https://api.example.test/v1/roles",
      "https://api.example.test/v1/admin/access",
    ]);
  `;
  assert.doesNotThrow(() => execFileSync(process.execPath, ["--input-type=module", "-e", script], {
    cwd: fileURLToPath(new URL(".", import.meta.url)),
    env: { ...process.env, next_public_api_origin: "https://api.example.test/" },
  }));
});

test("session credentials are always included and loopback HTTP is accepted", () => {
  const load = `
    import { API_ORIGIN, API_CREDENTIALS } from "./api-credentials.ts";
    console.log(JSON.stringify({ origin: API_ORIGIN, credentials: API_CREDENTIALS }));
  `;
  const output = execFileSync(process.execPath, ["--input-type=module", "-e", load], {
    cwd: fileURLToPath(new URL(".", import.meta.url)),
    env: { ...process.env, next_public_api_origin: "http://127.0.0.1:8000" },
    encoding: "utf8",
  });
  assert.deepEqual(JSON.parse(output), {
    origin: "http://127.0.0.1:8000",
    credentials: "include",
  });
});

test("non-loopback plain HTTP API origins are rejected", () => {
  const load = `
    import { API_ORIGIN } from "./api-credentials.ts";
    console.log(API_ORIGIN);
  `;
  assert.throws(() => execFileSync(process.execPath, ["--input-type=module", "-e", load], {
    cwd: fileURLToPath(new URL(".", import.meta.url)),
    env: { ...process.env, next_public_api_origin: "http://api.example.test/" },
    stdio: "pipe",
  }));
});
