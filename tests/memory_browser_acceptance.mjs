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
  await command('Page.navigate', {url:'http://127.0.0.1:3000/memory'});
  await waitFor("(() => {const e=document.querySelector('#memory-statement'); return !!e && Object.keys(e).some(k=>k.startsWith('__reactProps') && typeof e[k].onChange==='function') && !document.querySelector('fieldset').disabled})()", 'page not hydrated');
  const fill = async (value) => {
    await evaluate("(() => {const input=document.querySelector('#memory-statement'); Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(input,"+JSON.stringify(value)+"); input.dispatchEvent(new Event('input',{bubbles:true})); input.dispatchEvent(new Event('change',{bubbles:true}));})()");
  };
  const click = async (text) => {
    await evaluate("(() => {const b=[...document.querySelectorAll('button')].find(b=>b.textContent==="+JSON.stringify(text)+"); if(!b || b.disabled) throw Error('button unavailable'); b.click()})()");
  };
  const statement = '合成浏览器背景事实 ' + Date.now();
  await fill(statement);
  assert.equal(await evaluate("document.querySelector('button[type=submit]').disabled"),true);
  assert.equal(apiRequests.filter(r=>r.method==='POST').length,0);
  await evaluate("document.querySelector('input[type=checkbox]').click()");
  await waitFor("!document.querySelector('button[type=submit]').disabled",'confirmation not applied');
  await click('确认保存事实');
  await waitFor("document.querySelectorAll('article').length===1 && !document.querySelector('fieldset').disabled",'create failed');
  assert.ok(await evaluate("document.querySelector('article').innerText.includes('用户输入并显式确认')"));
  await command('Page.reload');
  await waitFor("document.querySelectorAll('article').length===1 && !document.querySelector('fieldset').disabled",'persisted fact not read');
  await click('纠正事实');
  await fill(statement+' 已纠正');
  assert.equal(await evaluate("document.querySelector('button[type=submit]').disabled"),true);
  await evaluate("document.querySelector('input[type=checkbox]').click()");
  await waitFor("!document.querySelector('button[type=submit]').disabled",'correction confirmation not applied');
  await click('确认纠正并保存');
  await waitFor("document.querySelector('article').innerText.includes('版本 2') && !document.querySelector('fieldset').disabled",'correction failed');
  await click('使其失效'); await click('确认失效');
  await waitFor("document.querySelector('article').innerText.includes('已失效') && !document.querySelector('fieldset').disabled",'invalidation failed');
  await click('删除正文');
  assert.ok(await evaluate("document.querySelector('[aria-label=确认资料变更]').innerText.includes('备份不会被追溯删除')"));
  await click('确认删除正文');
  await waitFor("document.querySelectorAll('article').length===0 && !document.querySelector('fieldset').disabled",'deletion failed');
  await command('Page.reload');
  await waitFor("!!document.querySelector('#memory-statement') && !document.querySelector('fieldset').disabled",'reload failed');
  assert.equal(await evaluate("document.querySelectorAll('article').length"),0);
  const image = await command('Page.captureScreenshot',{format:'png'});
  writeFileSync(resultPath+'.png',Buffer.from(image.data,'base64'));
  const result={status:'PASS',scope:'M1 live PG/API browser only',confirmation_required:true,corrected:true,invalidated:true,deleted_after_reload:true,requests:apiRequests};
  writeFileSync(resultPath,JSON.stringify(result,null,2));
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
}
