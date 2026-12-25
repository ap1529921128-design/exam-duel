'use strict';
// 单文件 HTML（file:// 直开）真实浏览器验收。
// 全程不启动 CMD 服务；AI 的 DNS 与聊天接口用 page.route 本地 mock，不访问真实外网、不花 API 费用。
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { pathToFileURL } = require('node:url');
const { test, before, after } = require('node:test');

function loadChromium() {
  try {
    return require('playwright-core').chromium;
  } catch (e) {
    const fallback = path.join(
      process.env.APPDATA || '',
      'npm',
      'node_modules',
      'openclaw',
      'node_modules',
      'playwright-core'
    );
    return require(fallback).chromium;
  }
}
const chromium = loadChromium();

const source = path.resolve(__dirname, '..');
const singleHtml = process.env.SINGLE_HTML_PATH
  || path.join(source, 'dist', '粉衣少女挑战做题王-单文件版.html');
const shotDir = process.env.SINGLE_HTML_SHOT_DIR || '';
const work = fs.mkdtempSync(path.join(os.tmpdir(), 'exam-single-html-'));

let browser;
let context;
let page;
const pageErrors = [];
const consoleErrors = [];
const httpRequests = [];

async function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

async function pollEval(fn, arg, timeoutMs = 20000, label = 'condition') {
  const deadline = Date.now() + timeoutMs;
  let lastErr = null;
  while (Date.now() < deadline) {
    try {
      const value = await page.evaluate(fn, arg);
      if (value) return value;
    } catch (err) {
      lastErr = err;
    }
    await sleep(120);
  }
  throw new Error('pollEval 超时: ' + label + (lastErr ? ' | ' + lastErr.message : ''));
}

async function bootPage() {
  await page.goto(pathToFileURL(singleHtml).href, { waitUntil: 'load' });
  await pollEval(
    () => Boolean(window.__packBootInfo) || Boolean(document.querySelector('#route-home .form-error')),
    null,
    90000,
    'pack boot'
  );
  const errText = await page.evaluate(() => {
    const el = document.querySelector('#route-home .form-error');
    return el ? el.textContent : '';
  });
  if (errText) throw new Error('页面报告启动失败：' + errText);
  await page.locator('#home-hero-title').waitFor({ state: 'visible', timeout: 30000 });
  await page.locator('.pack-checkbox').first().waitFor({ state: 'attached', timeout: 15000 });
}

async function pyJson(code) {
  return page.evaluate(async (src) => {
    const out = await window.__packDebug.enqueue(() => window.__packDebug.pyodide.runPython(src));
    return JSON.parse(String(out));
  }, code);
}

const ANSWER_PY = [
  'import json, sqlite3',
  'import bank, duel',
  'con = sqlite3.connect("/home/pyodide/data/game.db")',
  'con.row_factory = sqlite3.Row',
  'row = con.execute("SELECT * FROM duel_battles ORDER BY updated_ms DESC, rowid DESC LIMIT 1").fetchone()',
  's = json.loads(row["payload"])',
  'q = s["questions"][s["roundIndex"]]',
  'kind = q["type"]; pts = q["points"]',
  'std = duel.standard_answer(q)',
  'ui_values = []',
  'if kind in ("单选", "多选"):',
  '    letters = set(bank.choice(std, kind))',
  '    for i, _ in enumerate(q["options"]):',
  '        ch = bank.LABELS[i]',
  '        if ch in letters: ui_values.append(ch)',
  'elif kind == "判断":',
  '    for opt in q["options"]:',
  '        sc, _ = bank.grade(q, opt)',
  '        if sc == pts: ui_values.append(opt)',
  'out = json.dumps({"id": row["id"], "type": kind, "text": std, "uiValues": ui_values, "phase": s["phase"], "roundIndex": s["roundIndex"]}, ensure_ascii=False)',
  'con.close()',
  'out',
].join('\n');

async function waitPhaseJs(phase, timeoutMs = 20000) {
  return pollEval(
    (want) => {
      const dbg = window.__packDebug;
      if (!dbg) return false;
      const root = document.querySelector('#route-battle');
      if (!root || root.hidden) return false;
      if (want === 'question') return Boolean(document.querySelector('#question-stem') && document.querySelector('#submit-answer-btn') && !document.querySelector('[data-feedback="true"]'));
      if (want === 'feedback') return Boolean(document.querySelector('[data-feedback="true"]') || document.querySelector('#next-round-btn'));
      if (want === 'finished') return Boolean(document.querySelector('#result-outcome-title'));
      return false;
    },
    phase,
    timeoutMs,
    'phase ' + phase
  );
}

async function selectInfo(info) {
  if (info.type === '填空' || info.type === '简答') {
    await page.locator('#battle-answer-input').fill(info.text);
    return;
  }
  assert.ok(info.uiValues.length, '没有可点选项：' + JSON.stringify(info));
  for (const val of info.uiValues) {
    await page.locator('.option-btn[data-value=' + JSON.stringify(String(val)) + ']').click();
  }
}

before(async () => {
  assert.ok(fs.existsSync(singleHtml), '单文件不存在，请先运行 tools/build_single_html.py：' + singleHtml);
  // 生成一份小 docx 供浏览器内 File 上传测试。
  const py = process.env.SPRINT_PYTHON || path.join(process.env.LOCALAPPDATA, 'ExamSprint', 'venv', 'Scripts', 'python.exe');
  const docxB64 = execFileSync(py, ['-B', '-X', 'utf8', '-c',
    'import sys, base64; from io import BytesIO; from zipfile import ZipFile; ' +
    'b = BytesIO(); z = ZipFile(b, "w"); ' +
    'xml = "<w:document xmlns:w=\\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\\"><w:body>" + ' +
    '"".join("<w:p><w:r><w:t>" + t + "</w:t></w:r></w:p>" for t in ["Word导入自测卷", "一、单项选择题（每题1分，共1分）", "1．资产等于（　Ａ　）。", "A．负债加所有者权益", "B．负债减所有者权益", "参考答案", "1.A"]) + ' +
    '"</w:body></w:document>"; z.writestr("word/document.xml", xml); z.close(); ' +
    'sys.stdout.write(base64.b64encode(b.getvalue()).decode())'],
    { encoding: 'utf8' });
  fs.writeFileSync(path.join(work, 'import-test.docx'), Buffer.from(docxB64.trim(), 'base64'));

  browser = await chromium.launch({
    executablePath: process.env.SPRINT_CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
    headless: true,
  });
  context = await browser.newContext({ viewport: { width: 1440, height: 960 } });
  page = await context.newPage();
  page.on('pageerror', (err) => pageErrors.push(String((err && err.stack) || err)));
  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(msg.text());
  });
  page.on('request', (req) => {
    const url = req.url();
    if (/^https?:/i.test(url)) httpRequests.push(url);
  });
});

after(async () => {
  if (browser) await browser.close();
  fs.rmSync(work, { recursive: true, force: true, maxRetries: 3 });
});

test('single 1: file:// 直接启动，5 包 136 题、无私有/上级 Wiki 泄露、零外网请求', async () => {
  await bootPage();
  const info = await page.evaluate(() => window.__packBootInfo);
  assert.equal(info.ok, true);
  assert.equal(info.packs, 5);
  assert.equal(info.chapters, 5);
  assert.equal(info.legacyAvailable, false);
  assert.equal(info.libraries, 0);

  await page.locator('.pack-checkbox').nth(4).waitFor({ state: 'attached' });
  const checkboxes = await page.locator('.pack-checkbox').evaluateAll((els) => els.map((e) => e.value));
  assert.equal(checkboxes.length, 5);
  assert.ok(!checkboxes.includes('flow_drill'));
  assert.ok(!checkboxes.includes('unit_classic'));
  assert.ok(checkboxes.includes('accounting_finance'));

  // 图片与背景资源必须是内嵌 data URI，且已真实解码。
  const imgs = await page.locator('main img').evaluateAll((els) =>
    els.map((img) => ({ src: img.src.slice(0, 22), ok: img.complete && img.naturalWidth > 0 }))
  );
  assert.ok(imgs.length > 0);
  for (const img of imgs) {
    assert.ok(img.src.startsWith('data:image/'), '非内嵌图片: ' + img.src);
    assert.ok(img.ok, '图片未解码成功');
  }

  const homeText = await page.locator('body').innerText();
  for (const banned of ['校园财务演练', '原项目演练卷', '只读同步原', '工作区 Wiki', '启动游戏.cmd', 'AgentKnowledgeBase']) {
    assert.ok(!homeText.includes(banned), '页面不应出现：' + banned);
  }

  // 设置页也不再有只读同步原助手入口。
  await page.evaluate(() => { window.location.hash = '#settings'; });
  await page.locator('h2', { hasText: '知识库与试卷导入' }).waitFor({ state: 'visible', timeout: 10000 });
  const legacyBtns = await page.locator('[data-action="legacy-import"]').count();
  assert.equal(legacyBtns, 0);
  await page.evaluate(() => { window.location.hash = '#home'; });
  await page.locator('#home-hero-title').waitFor({ state: 'visible' });

  assert.equal(httpRequests.length, 0, '单文件启动不应发任何 http(s) 请求：' + httpRequests.join(', '));
  if (shotDir) {
    fs.mkdirSync(shotDir, { recursive: true });
    await page.screenshot({ path: path.join(shotDir, 'single-01-home.png'), fullPage: false });
  }
});

test('single 2: 自由对战满分获胜并写入 IndexedDB，刷新后存档仍在', async () => {
  await page.evaluate(() => { window.location.hash = '#home'; });
  await page.locator('.pack-checkbox').first().waitFor({ state: 'attached' });
  await page.locator('[data-action="clear-packs"]').click();
  await page.locator('.pack-checkbox[value="accounting_finance"]').check();
  await page.locator('#free-count').selectOption('5');
  await page.locator('#free-start-btn').click();
  await pollEval(() => location.hash === '#battle', null, 15000, 'hash battle');
  await waitPhaseJs('question');

  for (let i = 0; i < 10; i += 1) {
    const done = await page.locator('#result-outcome-title').count();
    if (done) break;
    await waitPhaseJs('question');
    const info = await pyJson(ANSWER_PY);
    await selectInfo(info);
    await page.locator('#submit-answer-btn').click();
    await pollEval(
      () => Boolean(document.querySelector('[data-feedback="true"]') || document.querySelector('#result-outcome-title')),
      null,
      15000,
      'feedback or result'
    );
    const fin = await page.locator('#result-outcome-title').count();
    if (!fin) {
      await page.locator('#next-round-btn').click();
      await sleep(200);
    }
  }
  await waitPhaseJs('finished');
  const outcome = await pyJson(
    'import json, sqlite3\n' +
    'con = sqlite3.connect("/home/pyodide/data/game.db")\n' +
    'row = con.execute("SELECT payload FROM duel_battles WHERE phase=\'finished\' ORDER BY updated_ms DESC LIMIT 1").fetchone()\n' +
    'con.close()\n' +
    'json.dumps({"outcome": json.loads(row[0]).get("outcome")} if row else {"outcome": null})'
  );
  assert.equal(outcome.outcome, 'win');

  // 强制刷盘后重载页面验证 IndexedDB 持久化。
  await page.evaluate(async () => { await window.__packDebug.syncPersist(); });
  if (shotDir) await page.screenshot({ path: path.join(shotDir, 'single-02-result.png'), fullPage: false });
  await bootPage();
  const persisted = await pyJson(
    'import json, sqlite3\n' +
    'con = sqlite3.connect("/home/pyodide/data/game.db")\n' +
    'n = con.execute("SELECT COUNT(*) FROM duel_battles WHERE phase=\'finished\'").fetchone()[0]\n' +
    'con.close()\n' +
    'json.dumps({"finished": n})'
  );
  assert.ok(persisted.finished >= 1, '刷新后已结束对局应从 IndexedDB 恢复');
});

test('single 3: 自习 iframe 文本/Word 导入、知识库空态、返回与重挂载', async () => {
  await page.evaluate(() => { window.location.hash = '#study'; });
  await pollEval(() => {
    const f = document.querySelector('#study-frame');
    const w = f && f.contentWindow;
    return Boolean(w && w.document && w.document.querySelector('#nav') && w.document.querySelector('#nav').children.length > 0 && typeof w.load === 'function');
  }, null, 20000, 'study iframe ready');

  const frame = page.frameLocator('#study-frame');
  await frame.locator('a[href="#create"]').first().click();
  await frame.locator('#paper-text').waitFor({ state: 'visible', timeout: 10000 });
  assert.equal(await frame.locator('#wiki-new').isHidden(), true);

  const lines = [
    '单选 | 会计基础 | 2 | 单文件自定义题A1：资产等于什么？ | 负债加所有者权益/收入减费用/现金加利润 | A | 会计恒等式 | 20 | 自定义来源',
    '判断 | 会计基础 | 2 | 单文件自定义题A2：有借必有贷。 | | 对 | 借贷记账规则 | 15 | 自定义来源',
    '判断 | 会计基础 | 2 | 单文件自定义题A3：现金属于负债。 | | 错 | 现金是资产 | 15 | 自定义来源',
  ].join('\n');
  await frame.locator('#paper-text').fill(lines);
  await frame.locator('button[data-action="preview"]').click();
  await frame.locator('#create-form').waitFor({ state: 'visible', timeout: 10000 });
  await frame.locator('#create-form [name="name"]').fill('单文件自建试卷');
  await frame.locator('#create-form button.action').click();

  await pollEval(async () => {
    const res = await fetch('/api', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'list' }),
    });
    const data = await res.json();
    return Array.isArray(data.projects) && data.projects.some((p) => p.name === '单文件自建试卷');
  }, null, 15000, 'study list contains imported paper');

  // 文本导入后再测一次真实 .docx 文件上传（经 bridge -> Python read_docx）。
  await frame.locator('a[href="#create"]').first().click();
  await frame.locator('#upload').waitFor({ state: 'attached', timeout: 10000 });
  await frame.locator('#upload').setInputFiles(path.join(work, 'import-test.docx'));
  try {
    await frame.locator('#create-form').waitFor({ state: 'visible', timeout: 15000 });
  } catch (e) {
    const noticeText = await frame.locator('#notice').innerText().catch(() => '');
    throw new Error('docx 预览超时，#notice=' + noticeText + ' | ' + e.message);
  }
  const previewText = await frame.locator('#preview').innerText();
  assert.ok(previewText.includes('Word导入自测卷') || previewText.includes('1 题'), previewText.slice(0, 120));

  // 知识库空态界面不报错，并给出清晰说明。
  await page.evaluate(() => {
    const w = document.querySelector('#study-frame').contentWindow;
    w.location.hash = '#wiki';
  });
  await frame.locator('#wiki-panel').waitFor({ state: 'visible', timeout: 10000 });
  await page.evaluate(() => new Promise((r) => setTimeout(r, 400)));
  const wikiResultText = await frame.locator('#wiki-result').innerText();
  assert.ok(wikiResultText.includes('单文件版未内置知识库'), wikiResultText);

  // 连续两次强制重挂载：验证 document.open 复用 Window 导致的 const 重复声明已用新 iframe 规避。
  const remount = await page.evaluate(async () => {
    window.__packMountStudy(null, true);
    await new Promise((r) => setTimeout(r, 200));
    const f1 = document.querySelector('#study-frame');
    window.__packMountStudy(f1, true);
    await new Promise((r) => setTimeout(r, 200));
    const f2 = document.querySelector('#study-frame');
    return Boolean(f2 && f2.contentWindow && typeof f2.contentWindow.load === 'function' && typeof f2.contentWindow.render === 'function');
  });
  assert.equal(remount, true);

  // 自习页内“返回对战大厅”按钮切回大厅。
  await page.evaluate(() => { window.location.hash = '#study'; });
  await sleep(200);
  await frame.locator('[data-pack-back]').click();
  await pollEval(() => location.hash === '#home' && !document.querySelector('#route-home').hidden, null, 5000, 'back to home').catch(() => {});
  assert.equal(await page.evaluate(() => location.hash), '#home');
  // 导入的自建试卷同步进入大厅自由挑战的「我的自习试卷」下拉范围。
  await page.evaluate(async () => {
    // 触发一次大厅刷新，确保 bootstrap 里的自习试卷列表最新。
    window.dispatchEvent(new HashChangeEvent('hashchange'));
  });
  await pollEval(() => {
    const sel = document.querySelector('#free-project');
    return sel && Array.from(sel.options).some((o) => o.textContent.includes('单文件自建试卷'));
  }, null, 15000, 'imported study paper available in duel scope');

  if (shotDir) {
    await page.evaluate(() => { window.location.hash = '#study'; });
    await sleep(600);
    await page.screenshot({ path: path.join(shotDir, 'single-03-study.png'), fullPage: false });
    await page.evaluate(() => { window.location.hash = '#home'; });
  }
});

test('single 4: 两段式 AI 开局（DoH resolve + chat 全走浏览器桥，mock 不联网）', async () => {
  let dnsCalls = 0;
  let chatCalls = 0;
  const corsHeaders = {
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
    'Access-Control-Allow-Headers': 'Content-Type, Authorization, Accept',
  };

  await page.route('https://dns.google/resolve**', async (route) => {
    dnsCalls += 1;
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      headers: corsHeaders,
      body: JSON.stringify({ Status: 0, Answer: [{ name: 'ai-mock.example.com.', type: 1, TTL: 60, data: '93.184.216.34' }] }),
    });
  });

  await page.route('https://ai-mock.example.com/**', async (route) => {
    const req = route.request();
    if (req.method() === 'OPTIONS') {
      await route.fulfill({ status: 204, headers: corsHeaders, body: '' });
      return;
    }
    chatCalls += 1;
    const body = JSON.parse(req.postData() || '{}');
    const rawUser = String((body.messages && body.messages[1] && body.messages[1].content) || '');
    let content = '{"ok":true}';
    try {
      const user = JSON.parse(rawUser);
      if (user && Array.isArray(user.questions)) {
        const answers = user.questions.map((item) => ({
          key: item.key,
          answer: item.type === '判断' ? '对' : item.type === '填空' ? '测试' : 'A',
          seconds: 5,
        }));
        content = JSON.stringify({ answers });
      }
    } catch (e) {
      // ai_test 的 user 消息是纯文本 "ping"，走默认 {"ok":true} 即可。
    }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      headers: corsHeaders,
      body: JSON.stringify({ choices: [{ message: { role: 'assistant', content } }] }),
    });
  });

  try {
    const aiConfig = {
      baseUrl: 'https://ai-mock.example.com/v1',
      apiKey: 'sk-single-mock-key',
      model: 'mock-model',
      timeoutSec: 15,
      allowLocal: false,
    };
    const testRes = await page.evaluate(async (cfg) => {
      const r = await fetch('/api', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'ai_test', aiConfig: cfg }),
      });
      return { status: r.status, body: await r.json() };
    }, aiConfig);
    assert.equal(testRes.status, 200, JSON.stringify(testRes));
    assert.equal(testRes.body.ok, true);
    assert.ok(dnsCalls >= 2, 'DoH A/AAAA 应被查询: ' + dnsCalls);
    assert.equal(chatCalls, 1);

    // 通过大厅 UI 选 AI 对手 + 输入配置开局，验证 duel_start 两段重放与 AI 计划落库。
    await page.evaluate(() => { window.location.hash = '#home'; });
    await page.locator('#home-hero-title').waitFor({ state: 'visible' });
    await page.evaluate(async (cfg) => {
      const r = await fetch('/api', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          action: 'duel_start',
          mode: 'free',
          packIds: ['accounting_finance'],
          count: 5,
          opponentMode: 'ai',
          aiConfig: cfg,
          key: 'single-file-ai-start-key-01',
        }),
      });
      const data = await r.json();
      if (!r.ok) throw new Error(data.error || ('HTTP ' + r.status));
      window.__aiTestResult = data;
    }, aiConfig);

    const aiCheck = await page.evaluate(() => ({
      fallback: window.__aiTestResult.aiMeta.fallback,
      answered: window.__aiTestResult.aiMeta.answered,
      opponentMode: window.__aiTestResult.battle.opponentMode,
    }));
    assert.equal(aiCheck.opponentMode, 'ai');
    assert.equal(aiCheck.fallback, 0, JSON.stringify(aiCheck));
    assert.equal(aiCheck.answered, 5);

    const afterCounts = { dns: dnsCalls, chat: chatCalls };
    assert.ok(afterCounts.chat >= 2, 'AI 开局也应触发 chat mock');

    // 收尾认输，避免残留进行中对局影响后续使用；同时验证 SSRF 私网拦截不触发 chat。
    await page.evaluate(async () => {
      await fetch('/api', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'duel_concede' }),
      });
    });
    const chatBeforeSsrf = chatCalls;
    const ssrf = await page.evaluate(async () => {
      const r = await fetch('/api', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          action: 'ai_test',
          aiConfig: { baseUrl: 'https://169.254.169.254/latest', model: 'm', timeoutSec: 5, allowLocal: false },
        }),
      });
      return { status: r.status, body: await r.json() };
    });
    assert.equal(ssrf.status, 400);
    assert.equal(chatCalls, chatBeforeSsrf, '元数据 IP 不应触发任何 chat 请求');

    // 单文件守卫：即使脚本主动 fetch 本机服务端口也直接短路，不发真实请求。
    const localGuard = await page.evaluate(async () => {
      const r = await fetch('http://127.0.0.1:18768/health');
      return r.status;
    });
    assert.equal(localGuard, 503);
  } finally {
    await page.unroute('https://dns.google/resolve**');
    await page.unroute('https://ai-mock.example.com/**');
  }
});

test('single 5: 全程无未捕获异常、无连接本机 18766/18768 端口的真实请求', () => {
  const forbidden = httpRequests.filter((u) =>
    /https?:\/\/(127\.0\.0\.1|localhost):(18766|18768)\b/.test(u)
  );
  assert.deepEqual(forbidden, []);
  // 排除因未启动原服务而由浏览器打印的 net::ERR 之外的真实 JS 异常（本测试应零外网失败）。
  assert.deepEqual(pageErrors, [], 'pageerror: ' + pageErrors.join('\n'));
  const realConsoleErrors = consoleErrors.filter((line) => !line.includes('net::ERR_'));
  assert.deepEqual(realConsoleErrors, [], 'console.error: ' + realConsoleErrors.join('\n'));
});