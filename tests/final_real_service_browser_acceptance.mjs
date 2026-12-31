import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { readFileSync, rmSync, writeFileSync } from "node:fs";
import { hydrationProbeExpression } from "./browser_hydration_probe.mjs";

const [browserExe, fixturePath, resultPath, profilePath] = process.argv.slice(2);
const fixture = JSON.parse(readFileSync(fixturePath, "utf8"));
const browserPort = 9223;
const browser = spawn(browserExe, [
  "--headless=new",
  "--no-first-run",
  "--no-default-browser-check",
  "--disable-background-networking",
  "--disable-component-update",
  "--disable-extensions",
  "--disable-sync",
  "--disable-translate",
  "--metrics-recording-only",
  "--remote-debugging-address=127.0.0.1",
  `--remote-debugging-port=${browserPort}`,
  "--remote-allow-origins=*",
  `--user-data-dir=${profilePath}`,
  "about:blank",
], { stdio: "ignore", windowsHide: true });

let socket;
try {
  const deadline = Date.now() + 20000;
  let version;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`http://127.0.0.1:${browserPort}/json/version`);
      if (response.ok) {
        version = await response.json();
        break;
      }
    } catch {}
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  assert.ok(version, "isolated browser DevTools endpoint did not start");
  const targetResponse = await fetch(
    `http://127.0.0.1:${browserPort}/json/new?about:blank`,
    { method: "PUT" },
  );
  const target = await targetResponse.json();
  socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    socket.addEventListener("open", resolve, { once: true });
    socket.addEventListener("error", reject, { once: true });
  });

  let sequence = 0;
  const pending = new Map();
  const apiRequests = [];
  socket.addEventListener("message", (event) => {
    const message = JSON.parse(event.data);
    if (message.id) {
      const item = pending.get(message.id);
      if (!item) return;
      pending.delete(message.id);
      if (message.error) item.reject(new Error(message.error.message));
      else item.resolve(message.result);
      return;
    }
    if (
      message.method === "Network.requestWillBeSent" &&
      message.params.request.url.startsWith("http://127.0.0.1:8000")
    ) {
      apiRequests.push({
        url: message.params.request.url,
        method: message.params.request.method,
        body: message.params.request.postData ?? null,
      });
    }
  });
  const command = (method, params = {}) => {
    const id = ++sequence;
    return new Promise((resolve, reject) => {
      pending.set(id, { resolve, reject });
      socket.send(JSON.stringify({ id, method, params }));
      setTimeout(() => {
        if (pending.delete(id)) reject(new Error(`CDP timeout: ${method}`));
      }, 15000).unref?.();
    });
  };
  const evaluate = async (expression) => {
    const result = await command("Runtime.evaluate", {
      expression,
      returnByValue: true,
      awaitPromise: true,
      userGesture: true,
    });
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.text);
    return result.result?.value;
  };
  const waitFor = async (expression, message, timeout = 30000) => {
    const end = Date.now() + timeout;
    while (Date.now() < end) {
      if (await evaluate(expression)) return;
      await new Promise((resolve) => setTimeout(resolve, 150));
    }
    throw new Error(message);
  };

  await command("Page.enable");
  await command("Runtime.enable");
  await command("Network.enable");
  await command("Page.navigate", { url: "http://127.0.0.1:3000/research/new" });
  await waitFor(
    hydrationProbeExpression(),
    "home page did not hydrate",
  );
  await evaluate(`(() => {
    const input = document.querySelector('#recovery-task-id');
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    setter.call(input, ${JSON.stringify(fixture.task_id)});
    input.dispatchEvent(new InputEvent('input', { bubbles: true }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
  })()`);
  await waitFor(
    `!document.querySelector('[aria-label="恢复已有任务"] button[type="submit"]').disabled`,
    "recovery form did not become ready",
  );
  await evaluate(`(() => {
    const form = document.querySelector('[aria-label="恢复已有任务"]');
    form.requestSubmit(form.querySelector('button[type="submit"]'));
  })()`);
  await waitFor(
    `location.pathname === '/research/${fixture.task_id}'`,
    "run workspace did not open",
  );
  await waitFor("!!document.querySelector('#run-title')", "run workspace did not render");
  await waitFor("!!document.querySelector('.run-report-link a')", "report link did not appear");
  await evaluate("document.querySelector('.run-report-link a').click()");
  await waitFor("!!document.querySelector('.report-section')", "report did not render");
  const view = await evaluate(`(() => {
    const report = document.querySelector('.report-section');
    return { text: report.innerText, visible: !!(report.getBoundingClientRect().width && report.getBoundingClientRect().height) };
  })()`);
  assert.equal(view.visible, true);
  const expected = [
    fixture.goal,
    fixture.body_json.claims[0].text,
    fixture.citations[0].quote,
    fixture.publication.operation_id,
    fixture.publication.result_sha256,
    fixture.publication.readback_sha256,
    fixture.citations[0].locator_json.source.path,
    fixture.citations[0].locator_json.source.commit_sha,
  ];
  for (const value of expected) {
    assert.ok(view.text.includes(value), `browser report missing: ${value}`);
  }
  assert.ok(apiRequests.some((request) =>
    request.url.endsWith(`/v1/research-tasks/${fixture.task_id}/report`)));
  assert.ok(apiRequests.every((request) => request.method === "GET"));
  assert.ok(apiRequests.every((request) => request.body === null));

  const result = {
    status: "PASS",
    task_id: fixture.task_id,
    run_id: fixture.run_id,
    api_get_count: apiRequests.length,
    report_section_visible: true,
    report_chars: view.text.length,
  };
  writeFileSync(resultPath, JSON.stringify(result, null, 2), "utf8");
  console.log(JSON.stringify(result));
} finally {
  try {
    socket?.close();
  } catch {}
  try {
    spawnSync(
      "taskkill.exe",
      ["/PID", String(browser.pid), "/T", "/F"],
      { stdio: "ignore", windowsHide: true },
    );
  } catch {}
  if (browser.exitCode === null) browser.kill();
  try {
    rmSync(profilePath, { recursive: true, force: true });
  } catch {}
}
