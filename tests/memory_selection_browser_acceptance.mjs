import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { existsSync, writeFileSync } from "node:fs";


// Requires an empty, dedicated real Memory database/API and a running Web build.
// Leaves the isolated browser profile for evidence; never removes caller paths.
const [browserExe, resultPath, profilePath] = process.argv.slice(2);
assert.ok(browserExe && resultPath && profilePath, 'browser, result and fresh profile paths required');
assert.equal(existsSync(profilePath), false, 'browser profile must be new');
try {
  const occupied = await fetch('http://127.0.0.1:9223/json/version', {signal:AbortSignal.timeout(1000)});
  assert.equal(occupied.ok, false, 'DevTools port is already in use');
} catch (error) {
  if (error instanceof assert.AssertionError) throw error;
}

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
  await command('Page.navigate',{url:'http://127.0.0.1:3000/research/new'});
  await waitFor("(() => {const e=document.querySelector('#fact-0'); return !!e && Object.keys(e).some(k=>k.startsWith('__reactProps') && typeof e[k].onChange==='function')})()",'plan form not hydrated');
  assert.equal(apiRequests.filter(r=>r.url.includes('/v1/memory/')).length,0,'Memory must not load automatically');
  const created = await evaluate("(async () => {const ids=[]; for(let i=0;i<6;i++){const id=crypto.randomUUID(); const r=await fetch('http://127.0.0.1:8000/v1/memory/facts',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id,statement:'合成选择验收 '+id,evidence_status:'self_reported',confirmed:true})}); if(r.status!==201)throw Error('seed failed '+r.status);ids.push(id);} return ids})()");
  const click = async (text) => {
    await evaluate("(() => {const b=[...document.querySelectorAll('button')].find(b=>b.textContent==="+JSON.stringify(text)+"); if(!b || b.disabled) throw Error('button unavailable'); b.click()})()");
  };
  const fill = async (value) => {
    await evaluate("(() => {const input=document.querySelector('#fact-0');Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(input,"+JSON.stringify(value)+");input.dispatchEvent(new Event('input',{bubbles:true}));})()");
  };
  await fill('合成手工事实必须保留');
  await click('加载可选背景资料');
  const selector = "document.querySelector('[aria-label=主动选择背景资料]')";
  await waitFor(selector+".querySelectorAll('input[type=checkbox]').length===6",'facts not loaded');
  assert.equal(await evaluate(selector+".querySelectorAll('input:checked').length"),0);
  await evaluate("[..."+selector+".querySelectorAll('input[type=checkbox]')].slice(0,5).forEach(e=>e.click())");
  await waitFor(selector+".querySelectorAll('input:checked').length===5",'selection failed');
  assert.equal(await evaluate(selector+".querySelectorAll('input[type=checkbox]')[5].disabled"),true,'sixth fact must be disabled');
  await click('复制所选事实到本次输入');
  assert.equal(await evaluate("document.querySelector('#profile-goal').closest('fieldset').disabled"),true,'parent form must lock during selection');
  assert.equal(await evaluate("document.querySelector('.plan-lookup button').disabled"),true,'plan restore must lock during selection');
  await evaluate("document.querySelector('#profile-goal').closest('form').dispatchEvent(new Event('submit',{bubbles:true,cancelable:true}))");
  assert.equal(apiRequests.some(r=>r.url.includes('/research-plans')),false,'pending copy must reject submit');
  await waitFor("document.querySelectorAll('textarea[id^=fact-]').length===6",'plain copies not appended');
  assert.equal(await evaluate("document.querySelector('#fact-0').value"),'合成手工事实必须保留');
  assert.equal(apiRequests.some(r=>r.url.includes('/research-plans')),false,'copy must not create a plan');
  await click('加载可选背景资料');
  await waitFor(selector+".querySelectorAll('input[type=checkbox]').length===6 && !"+selector+".disabled",'reload failed');
  await evaluate(selector+".querySelector('input[type=checkbox]').click()");
  const invalidated = await evaluate("(async () => {const r=await fetch('http://127.0.0.1:8000/v1/memory/facts/'+"+JSON.stringify(created[5])+"+'/invalidation',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({expected_revision:1})}); return r.status})()");
  assert.equal(invalidated,200);
  const before = await evaluate("[...document.querySelectorAll('textarea[id^=fact-]')].map(e=>e.value)");
  await click('复制所选事实到本次输入');
  await waitFor(selector+".innerText.includes('手工输入仍然保留')",'stale selection did not report failure');
  assert.deepEqual(await evaluate("[...document.querySelectorAll('textarea[id^=fact-]')].map(e=>e.value)"),before,'failed selection changed manual input');
  const result={status:'PASS',scope:'M2 live browser selection',web_source:process.env.MEMORY_WEB_SOURCE,api_source:process.env.MEMORY_API_SOURCE,no_auto_load:true,max_five:true,manual_preserved:true,pending_copy_blocks_submit:true,stale_rejected:true,requests:apiRequests};
  writeFileSync(resultPath,JSON.stringify(result,null,2));console.log(JSON.stringify(result));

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
}
