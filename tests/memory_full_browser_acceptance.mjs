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
    if (result.exceptionDetails) throw new Error(JSON.stringify(result.exceptionDetails));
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

  await command('Page.navigate',{url:'http://127.0.0.1:3000/memory'});
  await waitFor("(() => {const e=document.querySelector('#memory-statement');return !!e && Object.keys(e).some(k=>k.startsWith('__reactProps') && typeof e[k].onChange==='function') && !document.querySelector('fieldset').disabled})()",'memory not ready');
  const fill=async(id,value)=>evaluate("(() => {const e=document.getElementById("+JSON.stringify(id)+");const proto=e.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;Object.getOwnPropertyDescriptor(proto,'value').set.call(e,"+JSON.stringify(value)+");e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));})()");
  const click=async(text)=>evaluate("(() => {const b=[...document.querySelectorAll('button')].find(e=>e.textContent==="+JSON.stringify(text)+");if(!b || b.disabled)throw Error('button unavailable');b.click()})()");
  const statement='合成完整界面持久化验收 '+Date.now();
  await fill('memory-statement',statement);await evaluate("document.querySelector('input[type=checkbox]').click()");await waitFor("!document.querySelector('button[type=submit]').disabled",'confirmation not ready');await click('确认保存事实');
  await waitFor("[...document.querySelectorAll('article')].some(e=>e.innerText.includes("+JSON.stringify(statement)+")) && !document.querySelector('fieldset').disabled",'save missing');
  await command('Page.reload');await waitFor("[...document.querySelectorAll('article')].some(e=>e.innerText.includes("+JSON.stringify(statement)+")) && !document.querySelector('fieldset').disabled",'reload missing');
  await command('Page.navigate',{url:'http://127.0.0.1:3000/research/new'});
  await waitFor("!!document.querySelector('#profile-goal') && Object.keys(document.querySelector('#fact-0')).some(k=>k.startsWith('__reactProps') && typeof document.querySelector('#fact-0')[k].onChange==='function')",'profile not hydrated');
  assert.equal(apiRequests.some(r=>r.url.includes('/memory/facts/selection')),false);
  await fill('profile-goal','LangGraph durable execution');await fill('fact-0','合成手工经历：学习 LangGraph');await fill('job-title','合成岗位');await fill('job-text','研究 LangGraph 持久执行');
  await fill('profile-sources','https://raw.githubusercontent.com/langchain-ai/langgraph/a24fc97778fca67cfac4cd3fc63e508ee1d29f59/README.md');
  await click('加载可选背景资料');await waitFor("document.querySelector('[aria-label=主动选择背景资料]').innerText.includes("+JSON.stringify(statement)+")",'saved memory absent');
  await evaluate("(() => {const label=[...document.querySelectorAll('[aria-label=主动选择背景资料] label')].find(e=>e.innerText.includes("+JSON.stringify(statement)+"));if(!label)throw Error('label missing');label.querySelector('input').click()})()");
  await click('复制所选事实到本次输入');await waitFor("document.querySelectorAll('textarea[id^=fact-]').length===2 && !document.querySelector('.plan-fields').disabled",'copy incomplete');
  assert.equal(await evaluate("document.querySelector('#fact-1').value"),statement);await click('生成并保存待确认计划');
  await waitFor("location.pathname.endsWith('/plan') && !!document.querySelector('#research-questions') && !document.querySelector('#research-questions').disabled",'plan review missing');
  const task=await evaluate("document.querySelector('#plan-task-id').value");assert.ok(task);assert.equal(apiRequests.some(r=>r.url.endsWith('/plan/decision')),false);
  await click('确认此版本并执行');const end=Date.now()+240000;let status;
  while(Date.now()<end){status=await evaluate("fetch('http://127.0.0.1:8000/v1/research-tasks/"+task+"').then(r=>r.json())");if(['succeeded','failed','cancelled','paused'].includes(status.status))break;await new Promise(r=>setTimeout(r,2000));}
  assert.equal(status.status,'succeeded',JSON.stringify(status));await waitFor("location.pathname==='/research/'+"+JSON.stringify(task)+" && !!document.querySelector('#run-title')",'run workspace missing');await waitFor("!!document.querySelector('.run-report-link a')",'report link missing');await evaluate("document.querySelector('.run-report-link a').click()");await waitFor("!!document.querySelector('.report-section')",'browser report missing');
  const report=await evaluate("fetch('http://127.0.0.1:8000/v1/research-tasks/"+task+"/report').then(r=>r.json())");const plan=await evaluate("fetch('http://127.0.0.1:8000/v1/research-tasks/"+task+"/plan').then(r=>r.json())");
  assert.equal(plan.snapshot.request.profile[1].statement,statement);assert.equal(plan.snapshot.plan.status,'confirmed');assert.ok(report.citations.length);
  const view=await evaluate("document.querySelector('.report-section').innerText");assert.ok(view.includes(report.citations[0].quote));assert.ok(view.includes(report.body_json.claims[0].text));
  const result={status:'PASS',scope:'actual browser Memory create/reload/select/Plan/review/Confirm/Run/Report',source:'6ea8463d37d49f91e58207491d346d874a63f211',task,run:status.current_run_id,report:report.id,statement,citations:report.citations.length,requests:apiRequests};writeFileSync(resultPath,JSON.stringify(result,null,2));const screenshot=await command('Page.captureScreenshot',{format:'png'});writeFileSync(resultPath+'.png',Buffer.from(screenshot.data,'base64'));console.log(JSON.stringify(result));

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
