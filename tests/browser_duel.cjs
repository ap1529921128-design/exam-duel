'use strict';
// 《粉衣少女挑战做题王》真实 Chrome 端到端测试（SDD §10.2 共 15 组）。
// 每组使用独立临时 DB 与独立服务进程，绝不触碰原助手 18766 或默认 18768 数据库。
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const http = require('node:http');
const crypto = require('node:crypto');
const { pathToFileURL } = require('node:url');
const { execFileSync, spawn } = require('node:child_process');
const { once } = require('node:events');
const { test, before, after } = require('node:test');
const { chromium } = require('playwright-core');

const source = path.resolve(__dirname, '..');
const work = fs.mkdtempSync(path.join(os.tmpdir(), 'exam-duel-e2e-'));
const review = path.join(work, 'app');
const duelJsSource = fs.readFileSync(path.join(source, 'web', 'duel.js'), 'utf8');
const duelCssSource = fs.readFileSync(path.join(source, 'web', 'duel.css'), 'utf8');
const EXPECTED_CSP =
  "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; media-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'";

function extractConst(name) {
  const re = new RegExp('const ' + name + " = (['\"`])([^'\"`]+)\\1");
  const m = duelJsSource.match(re);
  assert.ok(m, '从 duel.js 提取常量 ' + name);
  return m[2];
}
const PREFS_KEY = extractConst('PREFS_STORAGE_KEY');
const AI_KEY = extractConst('AI_STORAGE_KEY');
const SESSION_KEY = extractConst('SESSION_KEY_STORAGE');

let pythonExe = process.env.SPRINT_PYTHON || '';
let browser;
let seq = 0;
const liveChildren = new Set();
const liveHttpServers = new Set();
const scenarioStats = [];

function copyTree(from, to) {
  fs.mkdirSync(to, { recursive: true });
  for (const entry of fs.readdirSync(from, { withFileTypes: true })) {
    const src = path.join(from, entry.name);
    const dst = path.join(to, entry.name);
    if (entry.isDirectory()) copyTree(src, dst);
    else if (entry.isFile()) fs.copyFileSync(src, dst);
  }
}

function sha256File(file) {
  return crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function stopChild(child) {
  if (!child) return;
  liveChildren.delete(child);
  if (child.exitCode !== null || child.signalCode !== null) return;
  const closed = once(child, 'close').catch(() => {});
  try { child.kill(); } catch {}
  await Promise.race([closed, sleep(4000)]);
  if (child.exitCode === null && child.signalCode === null) {
    try {
      const killer = spawn('taskkill', ['/PID', String(child.pid), '/T', '/F'], {
        stdio: 'ignore',
        windowsHide: true,
      });
      await Promise.race([once(killer, 'close').catch(() => {}), sleep(3000)]);
    } catch {}
  }
}

const DB_HELPER_PY = [
  'import json, sqlite3, sys',
  'from pathlib import Path',
  'sys.path.insert(0, sys.argv[1])',
  'import bank, duel',
  'con = sqlite3.connect(Path(sys.argv[2]).resolve().as_uri() + "?mode=ro", uri=True, timeout=10)',
  'con.row_factory = sqlite3.Row',
  'op = sys.argv[3]',
  'arg = sys.argv[4] if len(sys.argv) > 4 else ""',
  'out = {}',
  'if op == "answer":',
  '    if arg:',
  '        row = con.execute("SELECT * FROM duel_battles WHERE id=?", (arg,)).fetchone()',
  '    else:',
  '        row = con.execute("SELECT * FROM duel_battles ORDER BY updated_ms DESC, rowid DESC LIMIT 1").fetchone()',
  '    assert row is not None, "no battle row"',
  '    s = json.loads(row["payload"])',
  '    q = s["questions"][s["roundIndex"]]',
  '    r = s["round"]',
  '    plan = s["plans"][s["roundIndex"]]',
  '    kind = q["type"]',
  '    pts = q["points"]',
  '    std = duel.standard_answer(q)',
  '    ui_values, wrong_ui = [], []',
  '    if kind in ("单选", "多选"):',
  '        letters = set(bank.choice(std, kind))',
  '        for i, _ in enumerate(q["options"]):',
  '            ch = bank.LABELS[i]',
  '            (ui_values if ch in letters else wrong_ui).append(ch)',
  '    elif kind == "判断":',
  '        for opt in q["options"]:',
  '            sc, _ = bank.grade(q, opt)',
  '            (ui_values if sc == pts else wrong_ui).append(opt)',
  '    out = {',
  '        "id": row["id"],',
  '        "uid": duel.question_uid(q), "type": kind, "stem": q["stem"], "options": q["options"],',
  '        "points": pts, "std": std, "text": std, "uiValues": ui_values, "wrongUiValues": wrong_ui,',
  '        "roundIndex": s["roundIndex"], "phase": s["phase"], "focus": s["focus"],',
  '        "paused": s.get("pausedAtMs") is not None, "pausedAtMs": s.get("pausedAtMs"),',
  '        "playerHp": s["playerHp"], "bossHp": s["bossHp"], "openedMs": r["openedMs"],',
  '        "limitMs": r["limitMs"], "hidden": list(r["hidden"]), "assisted": bool(r["assisted"]),',
  '        "flowActive": bool(r["flowActive"]), "hintUsed": bool(r["hintUsed"]), "rewindUsed": bool(r["rewindUsed"]),',
  '        "draft": r["draft"], "bossSeconds": duel.effective_boss_seconds(s),',
  '        "bossPlanSeconds": plan["seconds"], "bossSource": plan["source"],',
  '        "bossAnswer": plan["answer"], "aiFallback": bool(plan["aiFallback"]),',
  '        "revision": int(row["revision"]), "historyLen": len(s["history"]),',
  '        "totalRounds": len(s["questions"]), "outcome": s.get("outcome"),',
  '        "result": s.get("result"), "aiMeta": s.get("aiMeta") or {},',
  '        "plans": [{"source": p["source"], "aiFallback": p["aiFallback"], "answer": p["answer"], "seconds": p["seconds"]} for p in s["plans"]],',
  '        "questionUids": [duel.question_uid(x) for x in s["questions"]],',
  '        "questionAnswerFieldPresent": ("answer" in duel.view(s, int(__import__("time").time()*1000))["question"]),',
  '    }',
  'elif op == "profile":',
  '    row = con.execute("SELECT payload FROM duel_profile WHERE id=1").fetchone()',
  '    out = json.loads(row["payload"]) if row else {}',
  'elif op == "projects":',
  '    out = [dict(r) for r in con.execute("SELECT id, name, payload FROM projects ORDER BY rowid").fetchall()]',
  'else:',
  '    raise SystemExit("unknown op " + op)',
  'print(json.dumps(out, ensure_ascii=False))',
].join('\n');

function dbQuery(dbPath, op, arg = '') {
  const text = execFileSync(
    pythonExe,
    ['-B', '-X', 'utf8', '-c', DB_HELPER_PY, review, dbPath, op, String(arg)],
    { encoding: 'utf8', cwd: review, timeout: 20000, env: { ...process.env, PYTHONIOENCODING: 'utf-8' } },
  );
  return JSON.parse(text);
}

async function post(base, action, fields = {}) {
  const res = await fetch(base + 'api', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action, ...fields }),
  });
  const body = await res.json().catch(() => ({}));
  return { status: res.status, body };
}

async function startServer({ port = 0, env = {}, appDir = review, dbPath } = {}) {
  seq += 1;
  const db = dbPath || path.join(work, `game-${seq}.db`);
  const fullEnv = {
    ...process.env,
    PYTHONDONTWRITEBYTECODE: '1',
    PYTHONIOENCODING: 'utf-8',
    EXAM_DUEL_LEGACY_DB: path.join(work, `no-legacy-${seq}.db`),
    ...env,
  };
  const child = spawn(
    pythonExe,
    ['-B', '-X', 'utf8', 'server.py', '--port', String(port), '--db', db],
    { cwd: appDir, env: fullEnv, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] },
  );
  liveChildren.add(child);
  let outBuf = '';
  let errBuf = '';
  child.stdout.on('data', (d) => { outBuf += d.toString('utf8'); });
  child.stderr.on('data', (d) => { errBuf += d.toString('utf8'); });
  const closed = once(child, 'close');
  let url = null;
  const deadline = Date.now() + 15000;
  while (Date.now() < deadline) {
    const m = outBuf.match(/http:\/\/127\.0\.0\.1:(\d+)\//);
    if (m) { url = m[0]; break; }
    const early = await Promise.race([closed.then(([code]) => code), sleep(80).then(() => null)]);
    if (early !== null) {
      throw new Error(`服务提前退出 code=${early}\nstdout=${outBuf}\nstderr=${errBuf}`);
    }
  }
  assert.ok(url, '服务在限定时间内输出地址\n' + outBuf + '\n' + errBuf);
  const base = new URL(url).origin + '/';
  for (let i = 0; i < 60; i += 1) {
    try {
      const r = await fetch(base + 'health');
      if (r.ok) break;
    } catch {}
    await sleep(50);
  }
  const server = {
    child,
    base,
    port: Number(new URL(base).port),
    dbPath: db,
    stdout: () => outBuf,
    stderr: () => errBuf,
    stop: () => stopChild(child),
  };
  return server;
}

async function startMockAi(state) {
  const requests = [];
  const server = http.createServer((req, res) => {
    let raw = '';
    req.on('data', (chunk) => {
      raw += chunk.toString('utf8');
      if (raw.length > 5_000_000) req.destroy();
    });
    req.on('error', () => {});
    req.on('end', async () => {
      let body = {};
      try { body = JSON.parse(raw); } catch {}
      requests.push({ url: req.url, auth: req.headers.authorization || '', body, raw });
      const sendJson = (status, obj) => {
        try {
          if (res.writableEnded || res.destroyed) return;
          const text = JSON.stringify(obj);
          res.writeHead(status, {
            'Content-Type': 'application/json',
            'Content-Length': Buffer.byteLength(text),
          });
          res.end(text);
        } catch {}
      };
      try {
        if (req.url !== '/v1/chat/completions') { sendJson(404, { error: 'not found' }); return; }
        if (state.mode === 'fail500') {
          sendJson(500, { error: { message: 'mock upstream failure key=' + state.secretKey } });
          return;
        }
        if (state.mode === 'slow') {
          await sleep(4200);
          sendJson(200, { choices: [{ message: { content: '{"answers":[]}' } }] });
          return;
        }
        const msgs = Array.isArray(body.messages) ? body.messages : [];
        const userContent = String(msgs.length ? msgs[msgs.length - 1].content : '');
        state.userContents.push(userContent);
        if (userContent === 'ping') {
          sendJson(200, { choices: [{ message: { content: '{"ok":true}' } }] });
          return;
        }
        if (userContent.includes('"题库参考答案"')) {
          sendJson(200, { choices: [{ message: { content: state.explainText } }] });
          return;
        }
        const parsed = JSON.parse(userContent);
        const items = Array.isArray(parsed.questions) ? parsed.questions : [];
        const answers = [];
        items.forEach((item, idx) => {
          if (state.mode === 'partial' && idx === items.length - 1) return;
          let answer = 'B';
          if (item.type === '单选') answer = state.moveAnswer || 'B';
          else if (item.type === '多选') answer = Array.isArray(item.options) && item.options.length >= 3 ? 'AC' : 'A';
          else if (item.type === '判断') answer = '对';
          else answer = 'AI模拟填空';
          answers.push({ key: item.key, answer, seconds: 4.5 });
        });
        const payload = JSON.stringify({ answers });
        sendJson(200, { choices: [{ message: { content: '```json\n' + payload + '\n```' } }] });
      } catch (error) {
        sendJson(500, { error: { message: String(error && error.message || error) } });
      }
    });
  });
  server.on('clientError', (_err, socket) => { try { socket.destroy(); } catch {} });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  liveHttpServers.add(server);
  const port = server.address().port;
  return {
    port,
    baseUrl: `http://127.0.0.1:${port}/v1`,
    requests,
    close: async () => {
      liveHttpServers.delete(server);
      if (server.closeAllConnections) server.closeAllConnections();
      await new Promise((resolve) => server.close(() => resolve()));
    },
  };
}

function rawHttp(port, method, reqPath, { headers = {}, body = null } = {}) {
  return new Promise((resolve, reject) => {
    const req = http.request({ hostname: '127.0.0.1', port, method, path: reqPath, headers }, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => {
        const buf = Buffer.concat(chunks);
        resolve({ status: res.statusCode, headers: res.headers, text: buf.toString('utf8'), buf });
      });
    });
    req.on('error', reject);
    if (body !== null) req.write(body);
    req.end();
  });
}

function wireGuard(context, { allowedOrigins, errors, label }) {
  const attached = new WeakSet();
  const attachPage = (page) => {
    if (attached.has(page)) return;
    attached.add(page);
    page.on('pageerror', (err) => errors.push(`[${label}] pageerror: ${err.message}`));
    page.on('console', (msg) => {
      if (msg.type() !== 'error') return;
      const text = msg.text();
      if (/Failed to load resource/i.test(text)) return;
      errors.push(`[${label}] console.error: ${text}`);
    });
    page.on('response', (res) => {
      if (res.status() >= 500) errors.push(`[${label}] HTTP ${res.status()} ${res.url()}`);
      const rt = res.request().resourceType();
      if (res.status() === 404 && ['document', 'script', 'stylesheet', 'image'].includes(rt)) {
        errors.push(`[${label}] 静态资源 404: ${res.url()}`);
      }
    });
  };
  for (const p of context.pages()) attachPage(p);
  context.on('page', attachPage);
  context.on('request', (req) => {
    const url = req.url();
    if (/^https?:/i.test(url)) {
      let origin = '';
      try { origin = new URL(url).origin; } catch {}
      if (/127\.0\.0\.1:18766|localhost:18766/.test(url)) {
        errors.push(`[${label}] 禁止访问原助手端口 18766: ${url}`);
      } else if (!allowedOrigins.has(origin)) {
        errors.push(`[${label}] 非预期外部请求: ${url}`);
      }
    } else if (!/^(file|blob|data|about|chrome-extension):/i.test(url)) {
      errors.push(`[${label}] 异常协议请求: ${url}`);
    }
  });
}

async function runInstance(options, scenario) {
  const label = options.label || 'case';
  const server = await startServer(options.server || {});
  const allowedOrigins = new Set([new URL(server.base).origin, ...(options.allowedOrigins || [])]);
  const errors = [];
  const context = await browser.newContext({
    viewport: { width: 1400, height: 930 },
    acceptDownloads: true,
    ...(options.contextOpts || {}),
  });
  await context.addInitScript(() => {
    window.__cspViolations = [];
    window.__unhandledRejections = [];
    window.addEventListener('securitypolicyviolation', (e) => {
      window.__cspViolations.push(`${e.violatedDirective}: ${e.blockedURI}`);
    });
    window.addEventListener('unhandledrejection', (e) => {
      window.__unhandledRejections.push(String((e.reason && e.reason.message) || e.reason));
    });
  });
  if (options.initScript) await context.addInitScript(options.initScript, options.initArg);
  wireGuard(context, { allowedOrigins, errors, label });
  const page = await context.newPage();
  page.setDefaultTimeout(12000);
  const ctx = {
    page,
    context,
    server,
    base: server.base,
    dbPath: server.dbPath,
    allowedOrigins,
    label,
    post: (action, fields) => post(server.base, action, fields),
    info: (bid) => dbQuery(server.dbPath, 'answer', bid || ''),
    profileRaw: () => dbQuery(server.dbPath, 'profile'),
    stats: scenarioStats,
  };
  let failure = null;
  try {
    await scenario(ctx);
  } catch (error) {
    failure = error;
  }
  try {
    const csp = [];
    const unhandled = [];
    for (const p of context.pages()) {
      for (const frame of p.frames()) {
        try {
          const vals = await frame.evaluate(() => ({
            csp: window.__cspViolations || [],
            unhandled: window.__unhandledRejections || [],
          }));
          for (const v of vals.csp) csp.push(v);
          for (const v of vals.unhandled) unhandled.push(v);
        } catch {}
      }
    }
    if (csp.length) errors.push(...csp.map((v) => `[${label}] CSP 违规: ${v}`));
    if (unhandled.length) errors.push(...unhandled.map((v) => `[${label}] 未处理 Promise: ${v}`));
    assert.deepEqual(errors, [], `场景 ${label} 浏览器错误护栏未通过`);
  } catch (guardError) {
    if (!failure) failure = guardError;
    else console.error('附带护栏错误:', guardError.message);
  } finally {
    await context.close().catch(() => {});
    await server.stop();
    if (options.cleanup) await options.cleanup().catch(() => {});
  }
  if (failure) throw failure;
}

async function waitPhase(page, phase, timeout = 15000) {
  const checks = {
    question: () => {
      const s = document.querySelector('#question-stem');
      const fb = document.querySelector('[data-feedback="true"]');
      const res = document.querySelector('#result-outcome-title');
      const route = document.querySelector('#route-battle');
      return Boolean(s && !fb && !res && route && !route.hidden);
    },
    feedback: () => {
      const fb = document.querySelector('[data-feedback="true"]');
      const res = document.querySelector('#result-outcome-title');
      const route = document.querySelector('#route-battle');
      return Boolean(fb && !res && route && !route.hidden);
    },
    finished: () => {
      const res = document.querySelector('#result-outcome-title');
      const route = document.querySelector('#route-battle');
      return Boolean(res && route && !route.hidden);
    },
  };
  assert.ok(checks[phase], '未知 phase ' + phase);
  await page.waitForFunction(checks[phase], null, { timeout });
}

async function selectAnswer(page, info, mode = 'correct') {
  if (info.type === '填空' || info.type === '简答') {
    const value = mode === 'correct' ? info.text : '故意答错关键词甲乙丙';
    await page.locator('#battle-answer-input').fill(value);
    return;
  }
  const values = mode === 'correct'
    ? info.uiValues
    : info.wrongUiValues.slice(0, 1);
  assert.ok(values.length, '没有可点击的选项值: ' + JSON.stringify(info));
  for (const val of values) {
    await page.locator(`.option-btn[data-value=${JSON.stringify(String(val))}]`).click();
  }
}

async function answerAndSubmit(page, dbPath, mode = 'correct', battleId = '') {
  await waitPhase(page, 'question');
  const info = dbQuery(dbPath, 'answer', battleId);
  await selectAnswer(page, info, mode);
  await page.locator('#submit-answer-btn').click();
  await waitPhase(page, 'feedback');
  return info;
}

async function nextUi(page) {
  await page.locator('#next-round-btn').waitFor({ state: 'visible' });
  await page.locator('#next-round-btn').click();
  await page.waitForFunction(() => {
    const fb = document.querySelector('[data-feedback="true"]');
    const s = document.querySelector('#question-stem');
    const res = document.querySelector('#result-outcome-title');
    return Boolean((!fb && s) || res);
  }, null, { timeout: 15000 });
}

async function playToFinish(page, dbPath, mode = 'correct') {
  for (let step = 0; step < 30; step += 1) {
    const done = await page.locator('#result-outcome-title').count();
    if (done) break;
    await answerAndSubmit(page, dbPath, mode);
    await nextUi(page);
  }
  await waitPhase(page, 'finished');
}

async function startFreeViaUi(page, base, opts = {}) {
  await page.goto(base + '#' + (opts.fromHash || 'home'));
  await page.locator('#home-hero-title').waitFor({ state: 'visible' });
  await page.locator('.pack-checkbox').first().waitFor({ state: 'attached' });
  if (opts.projectId !== undefined) {
    await page.locator('#free-project').selectOption(opts.projectId);
  } else if (opts.packIds) {
    await page.locator('[data-action="clear-packs"]').click();
    for (const pid of opts.packIds) {
      await page.locator(`.pack-checkbox[value=${JSON.stringify(pid)}]`).check();
    }
  }
  if (opts.count) await page.locator('#free-count').selectOption(String(opts.count));
  if (opts.opponentMode) await page.locator('#free-opponent').selectOption(opts.opponentMode);
  if (opts.assist) await page.locator('#free-assist').selectOption(opts.assist);
  if (opts.difficulty) await page.locator('#free-difficulty').selectOption(opts.difficulty);
  if (opts.category) await page.locator('#free-category').selectOption(opts.category);
  await page.locator('#free-start-btn').click();
  await page.waitForURL(/#battle$/, { timeout: 20000 });
  await waitPhase(page, 'question', 20000);
}

async function assertGameMarkupClean(page) {
  const bad = await page.evaluate(() => {
    let styleAttrs = 0;
    let onAttrs = 0;
    for (const el of document.querySelectorAll('main, #modal-root')) {
      if (el.closest('#route-study')) continue;
      for (const node of [el, ...el.querySelectorAll('*')]) {
        if (node.hasAttribute('style')) styleAttrs += 1;
        for (const attr of node.attributes || []) {
          if (/^on/i.test(attr.name)) onAttrs += 1;
        }
      }
    }
    return {
      inlineScripts: document.querySelectorAll('script:not([src])').length,
      styleAttrs,
      onAttrs,
    };
  });
  assert.deepEqual(bad, { inlineScripts: 0, styleAttrs: 0, onAttrs: 0 });
}

before(async () => {
  fs.mkdirSync(review, { recursive: true });
  for (const file of fs.readdirSync(source).filter((name) => name.endsWith('.py'))) {
    fs.copyFileSync(path.join(source, file), path.join(review, file));
  }
  copyTree(path.join(source, 'web'), path.join(review, 'web'));
  if (!pythonExe) {
    pythonExe = execFileSync('py', ['-3.12', '-c', 'import sys;print(sys.executable)'], { encoding: 'utf8' }).trim();
  }
  browser = await chromium.launch({
    executablePath: process.env.SPRINT_CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
    headless: true,
  });
});

after(async () => {
  if (browser) await browser.close();
  for (const child of Array.from(liveChildren)) await stopChild(child);
  for (const server of Array.from(liveHttpServers)) {
    try { server.closeAllConnections?.(); server.close(); } catch {}
  }
  if (process.env.KEEP_E2E_WORK === '1') {
    console.log('保留 E2E 临时目录：' + work);
    return;
  }
  if (
    path.dirname(work) === path.resolve(os.tmpdir()) &&
    path.basename(work).startsWith('exam-duel-e2e-')
  ) {
    try { fs.rmSync(work, { recursive: true, force: true, maxRetries: 5 }); } catch {}
  }
});

function checkGroup(num, title, timeoutMs, fn) {
  test(`${num} ${title}`, { timeout: timeoutMs }, fn);
}

checkGroup('01', '大厅三对手/五章/资产尺寸/素材说明/安全头与静态白名单', 90000, async () => {
  await runInstance({ label: 's01-hall' }, async ({ page, base, server }) => {
    await page.goto(base + '#home');
    await page.locator('#home-hero-title').waitFor({ state: 'visible' });
    await page.locator('.pack-checkbox').first().waitFor({ state: 'attached' });
    assert.ok((await page.title()).includes('粉衣少女挑战做题王'));
    const navTexts = await page.locator('#main-nav a[data-nav]').allTextContents();
    assert.deepEqual(navTexts.map((t) => t.trim()), ['对战大厅', '自习教室', '战绩图鉴', '设置']);
    assert.equal(await page.locator('[data-action="select-opponent"]').count(), 3);
    const cardsText = await page.locator('.mode-card').allTextContents();
    assert.ok(cardsText.some((t) => t.includes('标准答案')));
    assert.ok(cardsText.some((t) => t.includes('AI')));
    assert.ok(cardsText.some((t) => t.includes('过去的我')));
    assert.equal(await page.locator('.chapter-card').count(), 5);
    for (let i = 1; i <= 5; i += 1) {
      assert.equal(await page.locator(`[data-chapter-card="ch${i}"]`).count(), 1);
    }
    assert.equal(await page.locator('[data-action="start-story"][data-chapter-id="ch1"]').isEnabled(), true);
    assert.equal(await page.locator('[data-action="start-story"][data-chapter-id="ch2"]').isDisabled(), true);
    assert.equal(await page.locator('.pack-checkbox').count(), 5);
    const ctaBox = await page.locator('#hero-start-btn').boundingBox();
    assert.ok(ctaBox && ctaBox.height >= 44, '首屏主 CTA 高度 >=44: ' + JSON.stringify(ctaBox));

    const imgs = await page.locator('img:visible').evaluateAll((list) =>
      list.map((img) => ({ src: img.getAttribute('src'), complete: img.complete, w: img.naturalWidth, h: img.naturalHeight })),
    );
    assert.ok(imgs.length >= 3, '首屏立绘存在');
    for (const im of imgs) assert.ok(im.complete && im.w > 0 && im.h > 0, JSON.stringify(im));

    const assetDir = path.join(review, 'web', 'assets');
    const assetFiles = [];
    const walk = (dir) => {
      for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        const p = path.join(dir, entry.name);
        if (entry.isDirectory()) walk(p);
        else if (/\.(webp|svg)$/i.test(entry.name)) assetFiles.push(path.relative(assetDir, p).split(path.sep).join('/'));
      }
    };
    walk(assetDir);
    assert.ok(assetFiles.filter((f) => f.endsWith('.webp')).length >= 8);
    assert.equal(assetFiles.filter((f) => f.startsWith('flags/')).length, 24);
    for (const rel of assetFiles) {
      const r = await rawHttp(server.port, 'GET', '/assets/' + rel);
      assert.equal(r.status, 200, '资产 200: ' + rel);
      const expectedMime = rel.endsWith('.svg') ? 'image/svg+xml' : 'image/webp';
      assert.equal(r.headers['content-type'], expectedMime, 'MIME 精确: ' + rel);
      assert.ok(r.buf.length > 0);
    }

    const assetsBtn = page.locator('#route-home [data-action="open-assets"]').first();
    await assetsBtn.click();
    await page.locator('#assets-dialog').waitFor({ state: 'visible' });
    const notice = await page.locator('#assets-modal-text').textContent();
    for (const needle of ['BV1rpUVzyENc', 'Xin8a', '纯矩形裁切', '未抹除', '授权', 'Smartest Country']) {
      assert.ok(notice.includes(needle), '素材说明包含 ' + needle);
    }
    await page.keyboard.press('Escape');
    await page.locator('.modal-card').waitFor({ state: 'detached' });
    await sleep(60);
    assert.equal(await assetsBtn.evaluate((el) => document.activeElement === el), true, '关闭素材弹窗焦点归还');

    const rulesBtn = page.locator('#route-home [data-action="open-rules"]').first();
    await rulesBtn.click();
    await page.locator('.modal-card[role="dialog"][aria-modal="true"]').waitFor({ state: 'visible' });
    await page.locator('.modal-card [data-modal-close]').last().click();
    await page.locator('.modal-card').waitFor({ state: 'detached' });
    await sleep(60);
    assert.equal(await rulesBtn.evaluate((el) => document.activeElement === el), true, '关闭规则弹窗焦点归还');

    await page.locator('[data-action="select-opponent"][data-opponent="ghost"]').click();
    assert.equal(await page.locator('#free-opponent').inputValue(), 'ghost');
    assert.equal(await page.locator('#summary-opponent').textContent(), '过去的我 · 历史影子');
    await page.locator('[data-action="select-opponent"][data-opponent="standard"]').click();
    assert.equal(await page.locator('#free-opponent').inputValue(), 'standard');

    await page.locator('[data-action="chapter-to-free"][data-chapter-id="ch1"]').click();
    const checkedPacks = await page.locator('.pack-checkbox:checked').evaluateAll((els) => els.map((e) => e.value));
    assert.ok(checkedPacks.includes('speed_logic'));

    assertGameMarkupClean(page);
    const fit = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);
    assert.equal(fit, true);

    const homeRes = await rawHttp(server.port, 'GET', '/');
    assert.equal(homeRes.status, 200);
    assert.equal(homeRes.headers['content-security-policy'], EXPECTED_CSP);
    assert.equal(homeRes.headers['x-frame-options'], 'SAMEORIGIN');
    assert.equal(homeRes.headers['x-content-type-options'], 'nosniff');
    const studyRes = await rawHttp(server.port, 'GET', '/study.html');
    assert.equal(studyRes.status, 200);
    assert.equal(studyRes.headers['content-security-policy'], EXPECTED_CSP);
    assert.ok(studyRes.text.includes('自习教室 · 粉衣少女挑战做题王'));
    assert.ok(studyRes.text.includes('← 返回对战大厅'));

    const health = await rawHttp(server.port, 'GET', '/health');
    assert.equal(health.status, 200);
    assert.equal(JSON.parse(health.text).service, 'ExamDuel');
    assert.ok(health.headers['x-examduel-instance']);
    const healthNull = await rawHttp(server.port, 'GET', '/health', { headers: { Origin: 'null' } });
    assert.equal(healthNull.status, 200);
    assert.equal(healthNull.headers['access-control-allow-origin'], 'null');

    const evilPost = await rawHttp(server.port, 'POST', '/api', {
      headers: { Origin: 'https://evil.example', 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'duel_bootstrap' }),
    });
    assert.equal(evilPost.status, 403);
    const evilGet = await rawHttp(server.port, 'GET', '/', { headers: { Origin: 'https://evil.example' } });
    assert.equal(evilGet.status, 404);

    const badPaths = [
      '/assets/%2e%2e/server.py',
      '/assets/%5c..%5cserver.py',
      '/assets/%252e%252e/server.py',
      '/assets/C:/Windows/win.ini',
      '/assets/./icon.svg',
      '/assets/icon.svg.txt',
      '/assets/nonexistent.webp',
    ];
    for (const p of badPaths) {
      const r = await rawHttp(server.port, 'GET', p);
      assert.equal(r.status, 404, p + ' 应返回 404，实际 ' + r.status);
      assert.ok(!r.text.includes('DuelMixin'), '不得泄露后端源码: ' + p);
    }
  });
});

checkGroup('02', '剧情对白推进/跳过、标准答案满分胜利解锁 ch2 与徽章 Elo、盲答落败入错题本', 120000, async () => {
  await runInstance({ label: 's02-win' }, async ({ page, base, dbPath, post: api }) => {
    await page.goto(base + '#home');
    await page.locator('#home-hero-title').waitFor({ state: 'visible' });
    await page.locator('[data-action="start-story"][data-chapter-id="ch1"]').click();
    await page.locator('#story-next-btn').waitFor({ state: 'visible' });
    const parseCounter = async () => {
      const text = await page.locator('#story-line-counter').textContent();
      const m = text.match(/第\s*(\d+)\s*\/\s*(\d+)\s*句/);
      assert.ok(m, '对白计数格式: ' + text);
      return { cur: Number(m[1]), total: Number(m[2]) };
    };
    const c1 = await parseCounter();
    assert.equal(c1.cur, 1);
    assert.ok(c1.total >= 2);
    const line1 = await page.locator('#story-line-text').textContent();
    assert.ok(line1.trim().length > 0);
    await page.locator('#story-next-btn').click();
    assert.equal((await parseCounter()).cur, 2);
    await page.locator('#story-prev-btn').click();
    assert.equal((await parseCounter()).cur, 1);
    await page.keyboard.press('Escape');
    await page.locator('.modal-card').waitFor({ state: 'detached' });
    assert.match(page.url(), /#home$/);
    assert.equal((await api('duel_bootstrap')).body.activeBattle, null, 'Esc 关闭对白不开局');

    await page.locator('[data-action="start-story"][data-chapter-id="ch1"]').click();
    await page.locator('#story-next-btn').waitFor({ state: 'visible' });
    for (let guard = 0; guard < 30; guard += 1) {
      const c = await parseCounter();
      if (c.cur === c.total) break;
      await page.locator('#story-next-btn').click();
    }
    assert.equal(await page.locator('#story-next-btn').textContent(), '展开战书 · 开始挑战');
    await page.locator('#story-next-btn').click();
    await page.waitForURL(/#battle$/);
    await waitPhase(page, 'question');

    const boot = (await api('duel_bootstrap')).body;
    assert.equal(boot.activeBattle.rated, true, 'ch1 标准限时 5 题为排位');
    assert.equal(boot.activeBattle.chapterId, 'ch1');
    for (const key of ['answer', 'note', 'rubric']) {
      assert.equal(key in boot.activeBattle.question, false, '未公开前题目视图不泄露 ' + key);
    }

    let rounds = 0;
    for (let step = 0; step < 6; step += 1) {
      const info = dbQuery(dbPath, 'answer');
      if (info.phase === 'finished') break;
      assert.equal(await page.locator('#question-stem').textContent(), info.stem);
      await selectAnswer(page, info, 'correct');
      await page.locator('#submit-answer-btn').click();
      await waitPhase(page, 'feedback');
      rounds += 1;
      const kind = await page.locator('[data-feedback="true"]').getAttribute('data-outcome-kind');
      assert.ok(['fast_win', 'slow_win'].includes(kind), '标准答案快速满分应为 fast_win/slow_win，实际 ' + kind);
      for (const card of ['player', 'boss', 'reference']) {
        const txt = await page.locator(`[data-card="${card}"]`).textContent();
        assert.ok(txt && txt.trim().length > 0);
      }
      assert.ok((await page.locator('[data-card="boss"]').textContent()).includes(`本地判分：${info.points}`));
      const after = dbQuery(dbPath, 'answer');
      assert.equal(Number(await page.locator('#player-hp-bar').evaluate((el) => el.value)), after.playerHp);
      assert.equal(Number(await page.locator('#boss-hp-bar').evaluate((el) => el.value)), after.bossHp);
      await nextUi(page);
      if (await page.locator('#result-outcome-title').count()) break;
    }
    await waitPhase(page, 'finished');
    assert.ok(rounds >= 1 && rounds <= 5);
    const finalInfo = dbQuery(dbPath, 'answer');
    assert.equal(finalInfo.outcome, 'win');
    assert.equal(finalInfo.result.ratingDelta > 0, true, '排位胜利 Elo 增加');
    assert.equal(await page.locator('[data-result]').getAttribute('data-outcome'), 'win');
    assert.equal(await page.locator('#share-text').inputValue(), finalInfo.result.shareText);
    const resultText = await page.locator('[data-result]').textContent();
    assert.ok(resultText.includes(`积分明细：${finalInfo.result.ratingBefore} → ${finalInfo.result.ratingAfter}`));

    const profBoot = (await api('duel_bootstrap')).body.profile;
    assert.ok(profBoot.badges.first_win, '首胜徽章点亮');
    assert.equal(profBoot.story.cleared.ch1, true);
    assert.ok(profBoot.story.unlockedChapter >= 2);
    assert.equal(profBoot.rating, finalInfo.result.ratingAfter);
    assert.ok(profBoot.ratingHistory.length >= 2);

    await page.locator('#route-battle a[href="#home"]').first().click();
    await page.locator('#chapter-card-ch2').waitFor({ state: 'visible' });
    assert.equal(await page.locator('#chapter-card-ch2').evaluate((el) => el.classList.contains('is-locked')), false);
    assert.equal(await page.locator('[data-action="start-story"][data-chapter-id="ch2"]').isEnabled(), true);
    assert.ok((await page.locator('#chapter-card-ch1').textContent()).includes('已通关'));
    await page.locator('a[data-nav="records"]').click();
    await page.locator('#route-records svg').first().waitFor({ state: 'visible' });
    assert.ok((await page.locator('#route-records').textContent()).includes(String(profBoot.rating)));
  });

  await runInstance({ label: 's02-lose' }, async ({ page, base, dbPath, post: api }) => {
    await page.goto(base + '#home');
    await page.locator('[data-action="start-story"][data-chapter-id="ch1"]').waitFor({ state: 'visible' });
    await page.locator('[data-action="start-story"][data-chapter-id="ch1"]').click();
    await page.locator('#story-skip-btn').waitFor({ state: 'visible' });
    await page.locator('#story-skip-btn').click();
    await page.waitForURL(/#battle$/);
    await waitPhase(page, 'question');

    const first = await answerAndSubmit(page, dbPath, 'wrong');
    const kind = await page.locator('[data-feedback="true"]').getAttribute('data-outcome-kind');
    assert.ok(['wrong', 'both_wrong'].includes(kind), '盲答错误 kind: ' + kind);
    assert.ok((await page.locator('[data-card="boss"]').textContent()).includes(`本地判分：${first.points}`));
    await nextUi(page);

    for (let i = 0; i < 10; i += 1) {
      if (await page.locator('#result-outcome-title').count()) break;
      await waitPhase(page, 'question');
      await page.locator('#blank-answer-btn').click();
      await waitPhase(page, 'feedback');
      await nextUi(page);
    }
    await waitPhase(page, 'finished');
    const finalInfo = dbQuery(dbPath, 'answer');
    assert.equal(finalInfo.outcome, 'lose');
    assert.equal(finalInfo.result.rated, true);
    assert.ok(finalInfo.result.ratingDelta < 0, '排位失败扣分');
    assert.equal(await page.locator('#share-text').inputValue(), finalInfo.result.shareText);
    assert.ok((await page.locator('#result-outcome-title').textContent()).length > 0);

    const boot = (await api('duel_bootstrap')).body;
    assert.equal(boot.profile.story.unlockedChapter, 1, '败北不解锁下一章');
    assert.ok(!boot.profile.story.cleared.ch1);
    assert.ok(!boot.profile.badges.first_win);
    assert.ok(boot.profile.unmasteredCount >= 1, '错题进入错题本');

    await page.locator('a[data-nav="records"]').click();
    await page.locator('#wrongbook-panel .wrong-card').first().waitFor({ state: 'visible' });
    assert.ok((await page.locator('#wrongbook-panel .wrong-card').count()) >= 1);
  });
});

checkGroup('03', '防连点竞态、双击与 Enter、刷新草稿与自动暂停恢复精度、迟到请求与跨页暂停', 120000, async () => {
  await runInstance({ label: 's03-race' }, async ({ page, base, dbPath, post: api }) => {
    const apiCalls = [];
    page.on('request', (req) => {
      if (req.url().endsWith('/api')) {
        try { apiCalls.push(JSON.parse(req.postData() || '{}')); } catch {}
      }
    });
    await startFreeViaUi(page, base, { packIds: ['world_flag'], count: 5, assist: 'standard', difficulty: 'normal', opponentMode: 'standard' });
    let info = dbQuery(dbPath, 'answer');
    const bid = info.id;

    const draftWait = page.waitForResponse(
      (r) => r.url().endsWith('/api') && String(r.request().postData() || '').includes('duel_draft'),
      { timeout: 8000 },
    );
    await selectAnswer(page, info, 'correct');
    await draftWait;
    const beforeReload = dbQuery(dbPath, 'answer', bid);
    assert.ok(String(beforeReload.draft || '').length > 0, '草稿已落库');

    await page.reload();
    await page.locator('#question-stem').waitFor({ state: 'attached' });
    await page.locator('#paused-banner').waitFor({ state: 'visible' });
    const afterReload = dbQuery(dbPath, 'answer', bid);
    assert.equal(afterReload.roundIndex, beforeReload.roundIndex);
    assert.equal(afterReload.playerHp, beforeReload.playerHp);
    assert.equal(afterReload.bossHp, beforeReload.bossHp);
    assert.equal(afterReload.draft, beforeReload.draft);
    assert.equal(afterReload.paused, true);
    for (const v of info.uiValues) {
      assert.equal(await page.locator(`.option-btn[data-value=${JSON.stringify(v)}]`).getAttribute('aria-pressed'), 'true');
    }

    const p1 = (await api('duel_load', { id: bid })).body.battle;
    await sleep(700);
    const p2 = (await api('duel_load', { id: bid })).body.battle;
    assert.equal(p2.roundState.elapsedMs, p1.roundState.elapsedMs, '暂停期间计时完全冻结');
    const openedBefore = p2.roundState.openedMs;
    await page.locator('#resume-battle-btn').click();
    await page.locator('#paused-banner').waitFor({ state: 'detached' });
    const p3 = (await api('duel_load', { id: bid })).body.battle;
    assert.equal(p3.paused, false);
    const openedShift = p3.roundState.openedMs - openedBefore;
    const expectedShift = p3.serverNowMs - p2.pausedAtMs;
    assert.ok(Math.abs(openedShift - expectedShift) < 250, `openedMs 平移精确: shift=${openedShift} expected~${expectedShift}`);
    assert.ok(Math.abs(p3.roundState.elapsedMs - p1.roundState.elapsedMs) < 800, '恢复后未丢失暂停时长');

    apiCalls.length = 0;
    const histBefore = dbQuery(dbPath, 'answer', bid).historyLen;
    const optSel = `.option-btn[data-value=${JSON.stringify(info.uiValues[0])}]`;
    await page.locator(optSel).click();
    await page.locator(optSel).evaluate((el) => {
      el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    });
    assert.equal(await page.locator(optSel).getAttribute('aria-pressed'), 'true', '单选重复点击保持选中');
    await page.evaluate(() => {
      const b = document.querySelector('#submit-answer-btn');
      b.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      b.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      for (let i = 0; i < 3; i += 1) document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    });
    await page.keyboard.press('Enter');
    await waitPhase(page, 'feedback');
    await sleep(250);
    const submits = apiCalls.filter((c) => c.action === 'duel_submit');
    assert.equal(submits.length, 1, '双击+连按 Enter 只发一次有效提交: ' + JSON.stringify(submits));
    assert.equal(dbQuery(dbPath, 'answer', bid).historyLen, histBefore + 1, 'history 只结算一次');

    await sleep(80);
    apiCalls.length = 0;
    const roundBeforeNext = dbQuery(dbPath, 'answer', bid).roundIndex;
    await page.evaluate(() => {
      const b = document.querySelector('#next-round-btn');
      b.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      b.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    });
    await page.keyboard.press('Enter');
    await page.waitForFunction((rb) => {
      if (document.querySelector('#result-outcome-title')) return true;
      const counter = document.querySelector('.round-counter');
      return Boolean(counter && counter.textContent.includes(`第 ${rb + 2} /`));
    }, roundBeforeNext, { timeout: 15000 });
    await sleep(200);
    const nexts = apiCalls.filter((c) => c.action === 'duel_next' && c.round === roundBeforeNext);
    assert.equal(nexts.length, 1, '双击下一题只发一次 next: ' + JSON.stringify(apiCalls));
    const curInfo = dbQuery(dbPath, 'answer', bid);
    if (curInfo.phase !== 'finished') assert.equal(curInfo.roundIndex, roundBeforeNext + 1, '不跳题');

    if (curInfo.phase === 'question') {
      const staleRound = await api('duel_submit', {
        id: bid, rev: curInfo.revision, key: crypto.randomUUID(), answer: 'A', round: roundBeforeNext,
      });
      assert.equal(staleRound.status, 200, '旧 round 提交幂等不报错: ' + JSON.stringify(staleRound.body));
      assert.equal(staleRound.body.battle.roundIndex, curInfo.roundIndex);
      assert.equal(staleRound.body.battle.phase, 'question');
      assert.equal(staleRound.body.battle.playerHp, curInfo.playerHp);

      const staleRev = await api('duel_submit', {
        id: bid, rev: 1, key: crypto.randomUUID(), answer: 'A', round: curInfo.roundIndex,
      });
      assert.equal(staleRev.status, 409);
      assert.equal(staleRev.body.battleId, bid);
      await waitPhase(page, 'question');
    }

    await page.locator('a[data-nav="home"]').click();
    await page.waitForURL(/#home$/);
    await page.locator('#home-hero-title').waitFor({ state: 'visible' });
    const leftState = (await api('duel_load', { id: bid })).body.battle;
    assert.equal(leftState.paused, true, '离开对战页自动暂停');
    await page.locator('#active-battle-pill').waitFor({ state: 'visible' });
    await page.locator('#active-battle-pill').click();
    await waitPhase(page, 'question');
    await page.locator('#paused-banner').waitFor({ state: 'visible' });
  });
});

checkGroup('04', '三种技能真实点击：排除原位禁用不移位、回溯秒数变化、心流激活与专注扣减', 120000, async () => {
  await runInstance({ label: 's04-skills' }, async ({ page, base, dbPath }) => {
    await startFreeViaUi(page, base, {
      packIds: ['world_flag'], count: 10, assist: 'standard', difficulty: 'normal', opponentMode: 'standard',
    });
    const bid = dbQuery(dbPath, 'answer').id;
    assert.equal(dbQuery(dbPath, 'answer', bid).focus, 2, '初始灵感为 2');
    assert.ok((await page.locator('img.flag-img').evaluate((el) => el.naturalWidth)) > 0, '旗题图片正常加载');

    const beforeHint = dbQuery(dbPath, 'answer', bid);
    assert.equal(beforeHint.type, '单选');
    const orderBefore = await page.locator('.option-btn').evaluateAll((els) =>
      els.map((e) => ({ value: e.dataset.value, index: e.dataset.index, letter: e.dataset.letter })),
    );
    const hintRespP = page.waitForResponse((r) => r.url().endsWith('/api') && String(r.request().postData() || '').includes('duel_skill'));
    await page.locator('[data-action="use-skill"][data-skill="hint"]').click();
    await hintRespP;
    await page.locator('.option-btn.is-eliminated').first().waitFor({ state: 'attached' });

    const afterHint = dbQuery(dbPath, 'answer', bid);
    assert.equal(afterHint.focus, beforeHint.focus - 1, 'hint 扣 1 灵感');
    assert.equal(afterHint.hintUsed, true);
    assert.equal(afterHint.assisted, true, 'hint 按辅助作答');
    assert.equal(afterHint.hidden.length, 2, '四选一排除 2 个干扰项');
    const orderAfter = await page.locator('.option-btn').evaluateAll((els) =>
      els.map((e) => ({ value: e.dataset.value, index: e.dataset.index, letter: e.dataset.letter })),
    );
    assert.deepEqual(orderAfter, orderBefore, 'hint 排除后选项数量与顺序完全不变');
    const allBtns = page.locator('.option-btn');
    for (let i = 0; i < orderAfter.length; i += 1) {
      const btn = allBtns.nth(i);
      assert.equal(await btn.getAttribute('data-index'), String(i));
      if (afterHint.hidden.includes(i)) {
        assert.equal(await btn.isDisabled(), true, `下标 ${i} 被排除禁用`);
        assert.ok(await btn.evaluate((el) => el.classList.contains('is-eliminated')));
        assert.ok((await btn.textContent()).includes('已排除'));
      } else {
        assert.equal(await btn.isDisabled(), false);
      }
    }
    await selectAnswer(page, afterHint, 'correct');
    await page.locator('#submit-answer-btn').click();
    await waitPhase(page, 'feedback');
    assert.equal(await page.locator('[data-feedback="true"]').getAttribute('data-outcome-kind'), 'assisted_win');
    await nextUi(page);

    const focusOnR1 = dbQuery(dbPath, 'answer', bid).focus;
    assert.ok(focusOnR1 >= 1, '进入第 2 题仍有足够回溯灵感');
    await page.waitForFunction(() => {
      const m = (document.querySelector('#elapsed-inline')?.textContent || '').match(/已用时\s*([\d.]+)s/);
      return Boolean(m && Number(m[1]) >= 1.6);
    }, null, { timeout: 10000 });
    const loadBeforeR = dbQuery(dbPath, 'answer', bid);
    const serverElapsedBefore = Number(((await page.locator('#elapsed-inline').textContent()).match(/[\d.]+/) || ['0'])[0]);
    const rewindRespP = page.waitForResponse((r) => r.url().endsWith('/api') && String(r.request().postData() || '').includes('duel_skill'));
    await page.locator('[data-action="use-skill"][data-skill="rewind"]').click();
    await rewindRespP;
    await page.waitForFunction(() => {
      const el = document.querySelector('[data-skill="rewind"] small');
      return Boolean(el && el.textContent.includes('本题已用'));
    });
    const afterR = dbQuery(dbPath, 'answer', bid);
    assert.equal(afterR.rewindUsed, true);
    assert.equal(afterR.focus, loadBeforeR.focus - 1, 'rewind 扣 1 灵感');
    assert.equal(afterR.assisted, false, '回溯本身不标辅助作答');
    const shift = afterR.openedMs - loadBeforeR.openedMs;
    assert.ok(shift >= 1200 && shift <= 6000, `回溯 openedMs 前移合理: ${shift}ms`);
    const serverElapsedAfter = Number(((await page.locator('#elapsed-inline').textContent()).match(/[\d.]+/) || ['0'])[0]);
    assert.ok(serverElapsedAfter < serverElapsedBefore, `界面已用时减少: ${serverElapsedBefore} -> ${serverElapsedAfter}`);
    await answerAndSubmit(page, dbPath, 'correct', bid);
    await nextUi(page);

    for (let guard = 0; guard < 4; guard += 1) {
      const f = dbQuery(dbPath, 'answer', bid);
      if (f.focus >= 3 && !f.flowActive) break;
      await answerAndSubmit(page, dbPath, 'correct', bid);
      await nextUi(page);
    }
    const beforeF = dbQuery(dbPath, 'answer', bid);
    assert.ok(beforeF.focus >= 3, '攒够 3 点灵感');
    assert.equal(await page.locator('[data-skill="flow"]').isEnabled(), true);
    const flowRespP = page.waitForResponse((r) => r.url().endsWith('/api') && String(r.request().postData() || '').includes('duel_skill'));
    await page.locator('[data-action="use-skill"][data-skill="flow"]').click();
    await flowRespP;
    await page.locator('.question-meta .tag', { hasText: '心流爆发中' }).waitFor({ state: 'visible' });
    const afterF = dbQuery(dbPath, 'answer', bid);
    assert.equal(afterF.focus, beforeF.focus - 3, '心流扣 3 灵感');
    assert.equal(afterF.flowActive, true);
    assert.ok(Math.abs(afterF.bossSeconds - beforeF.bossPlanSeconds * 1.3) < 0.001, '做题王落笔秒数 ×1.3');
    assert.ok(await page.locator('.skill-btn[data-skill="flow"]').evaluate((el) => el.classList.contains('is-active')));
    assert.ok((await page.locator('.skill-btn[data-skill="flow"]').textContent()).includes('心流已激活'));
    await answerAndSubmit(page, dbPath, 'correct', bid);
    const fbTags = await page.locator('.feedback-banner .tag').allTextContents();
    assert.ok(fbTags.some((t) => t.trim() === '心流爆发'), '反馈徽标显示心流爆发');
  });
});

checkGroup('05', '自习教室联动：自建卷做题入范围可对战、iframe 跨路由保留、内置包与错题同步自动选中', 150000, async () => {
  await runInstance({ label: 's05-study' }, async ({ page, base, dbPath, post: api }) => {
    await page.goto(base + '#home');
    await page.locator('a[data-nav="study"]').click();
    await page.waitForURL(/#study$/);
    await page.locator('#study-frame').waitFor({ state: 'visible' });
    await page.waitForFunction(() => {
      const w = document.querySelector('#study-frame')?.contentWindow;
      const pg = w && w.document && w.document.querySelector('#page');
      return Boolean(w && typeof w.load === 'function' && pg && !pg.textContent.includes('正在读取本地试卷'));
    }, null, { timeout: 20000 });
    const frame = page.frameLocator('#study-frame');

    await frame.locator('a[href="#create"]').first().click();
    await frame.locator('#paper-text').waitFor({ state: 'visible' });
    const specs = [
      ['联动演练题一号：请选出指定的暗号甲。', '暗号青松甲', '暗号野草乙', '暗号石头丙', '暗号流水丁'],
      ['联动演练题二号：请选出指定的暗号乙。', '标记北斗二', '标记南斗二', '标记东辰二', '标记西宿二'],
      ['联动演练题三号：请选出指定的暗号丙。', '令牌赤金三', '令牌白银三', '令牌青铜三', '令牌黑铁三'],
      ['联动演练题四号：请选出指定的暗号丁。', '口令星河四', '口令云海四', '口令山川四', '口令花木四'],
      ['联动演练题五号：请选出指定的暗号戊。', '密令春风五', '密令夏雨五', '密令秋霜五', '密令冬雪五'],
      ['联动演练题六号：请选出指定的暗号己。', '符印海棠六', '符印茉莉六', '符印桂花六', '符印梅花六'],
    ];
    const customStems = specs.map((s) => s[0]);
    const lines = specs.map((s, i) => {
      const correct = s[1];
      const others = [s[2], s[3], s[4]];
      const pos = i % 4;
      const opts = [];
      for (let k = 0; k < 4; k += 1) opts.push(k === pos ? correct : others.shift());
      return ['单选', '联动测试', '10', s[0], opts.join('/'), 'ABCD'[pos], `联动解析第${i + 1}条`, '30'].join('|');
    });
    await frame.locator('#paper-text').fill(lines.join('\n'));
    await frame.getByText('核对试卷', { exact: true }).first().click();
    await frame.getByText('6 题', { exact: false }).first().waitFor({ state: 'visible' });
    await frame.locator('[name="name"]').fill('联动测试卷甲');
    await frame.getByText('保存并进入看板', { exact: true }).first().click();
    await frame.getByRole('heading', { name: '联动测试卷甲', exact: true }).first().waitFor({ state: 'visible' });

    await frame.getByText('立即开练', { exact: true }).first().click();
    await frame.locator('#choices label').first().waitFor({ state: 'visible' });
    await frame.locator('#choices label').first().click();
    await frame.getByText('草稿已保存', { exact: false }).first().waitFor({ state: 'visible' });
    await frame.getByRole('button', { name: '很确定' }).click();
    await frame.getByText('参考答案', { exact: false }).first().waitFor({ state: 'visible' });

    const bootAfterStudy = (await api('duel_bootstrap')).body;
    assert.equal(bootAfterStudy.profile.hasStudyScored, true, '自习已判分作答被游戏识别');
    assert.ok(bootAfterStudy.profile.badges.self_study, '自习启航徽章点亮');

    await page.evaluate(() => {
      const w = document.querySelector('#study-frame').contentWindow;
      w.__studyDomMarker = 'preserve-me-123';
      window.__origStudyWin = w;
    });
    const homeBootP = page.waitForResponse((r) => r.url().endsWith('/api') && String(r.request().postData() || '').includes('duel_bootstrap'));
    await page.locator('a[data-nav="home"]').click();
    await page.waitForURL(/#home$/);
    await homeBootP;
    await page.locator('#free-project option').filter({ hasText: '联动测试卷甲' }).first().waitFor({ state: 'attached' });
    await page.locator('#free-opponent').selectOption('standard');
    await page.locator('#free-project').waitFor({ state: 'visible' });
    const projIds = await page.locator('#free-project option').evaluateAll((opts) =>
      opts.filter((o) => o.textContent.includes('联动测试卷甲')).map((o) => o.value),
    );
    assert.equal(projIds.length, 1, '自习新卷出现在对战范围下拉');
    const customPid = projIds[0];
    await page.locator('#free-project').selectOption(customPid);
    await page.locator('#free-count').selectOption('5');
    await page.locator('#free-start-btn').click();
    await page.waitForURL(/#battle$/);
    await waitPhase(page, 'question');
    const firstStem = await page.locator('#question-stem').textContent();
    assert.ok(customStems.includes(firstStem), '对战题目确实来自所选自习卷: ' + firstStem);
    await playToFinish(page, dbPath, 'correct');

    await page.goto(base + '#home');
    await page.locator('.pack-checkbox').first().waitFor({ state: 'attached' });
    await page.locator('#free-project').selectOption('');
    await page.locator('#free-opponent').selectOption('standard');
    await page.locator('#free-count').selectOption('3');
    await page.locator('[data-action="clear-packs"]').click();
    await page.locator('.pack-checkbox[value="world_capital"]').check();
    await page.locator('#free-start-btn').click();
    await page.waitForURL(/#battle$/);
    await playToFinish(page, dbPath, 'wrong');
    const profWrong = (await api('duel_bootstrap')).body.profile;
    assert.ok(profWrong.unmasteredCount >= 1, '故意答错后有未掌握错题');

    await page.goto(base + '#home');
    await page.locator('[data-action="study-pack"][data-pack-id="world_capital"]').first().waitFor({ state: 'visible' });
    const packRespP = page.waitForResponse((r) => r.url().endsWith('/api') && String(r.request().postData() || '').includes('duel_study_pack'));
    await page.locator('[data-action="study-pack"][data-pack-id="world_capital"]').first().click();
    const packOut = await (await packRespP).json();
    assert.ok(packOut.projectId);
    await page.waitForURL(/#study$/);
    await page.waitForFunction((pid) => {
      const sel = document.querySelector('#study-frame')?.contentWindow?.document?.querySelector('#projects');
      return Boolean(sel && sel.value === pid);
    }, packOut.projectId, { timeout: 20000 });

    await page.locator('a[data-nav="records"]').click();
    await page.locator('#sync-wrong-btn').waitFor({ state: 'visible' });
    const syncRespP = page.waitForResponse((r) => r.url().endsWith('/api') && String(r.request().postData() || '').includes('duel_sync_wrong_study'));
    await page.locator('#sync-wrong-btn').click();
    const syncOut = await (await syncRespP).json();
    assert.ok(syncOut.projectId);
    await page.waitForURL(/#study$/);
    await page.waitForFunction((pid) => {
      const sel = document.querySelector('#study-frame')?.contentWindow?.document?.querySelector('#projects');
      return Boolean(sel && sel.value === pid);
    }, syncOut.projectId, { timeout: 20000 });
    const selectedText = await page.evaluate(() => {
      const sel = document.querySelector('#study-frame').contentWindow.document.querySelector('#projects');
      return sel.options[sel.selectedIndex]?.textContent || '';
    });
    assert.ok(selectedText.includes('错题'), '错题同步后自习下拉选中考题项目: ' + selectedText);

    const preserved = await page.evaluate(() => {
      const w = document.querySelector('#study-frame').contentWindow;
      return window.__origStudyWin === w && w.__studyDomMarker === 'preserve-me-123';
    });
    assert.equal(preserved, true, '自习 iframe 全局只创建一次，跨路由切换不丢 DOM 状态');

    for (const w of [1400, 360]) {
      await page.setViewportSize({ width: w, height: 844 });
      await sleep(100);
      const fitOuter = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);
      const fitInner = await page.evaluate(() => {
        const win = document.querySelector('#study-frame').contentWindow;
        return win.document.documentElement.scrollWidth <= win.innerWidth + 1;
      });
      assert.equal(fitOuter, true, `外层自习页 ${w}px 无横向溢出`);
      assert.equal(fitInner, true, `iframe 内自习 ${w}px 无横向溢出`);
    }

    await page.setViewportSize({ width: 1400, height: 930 });
    await frame.locator('.study-back').click();
    await page.waitForURL(/\/index\.html#home$|\/#home$/);
    await page.locator('#home-hero-title').waitFor({ state: 'visible' });
    assert.equal(new URL(page.url()).pathname.endsWith('study.html'), false, '返回大厅不在顶层打开成嵌套自习');
  });
});

const LEGACY_HOLDER_PY = [
  'import sys, sqlite3',
  'from pathlib import Path',
  'sys.path.insert(0, sys.argv[2])',
  'from server import Store',
  's = Store(Path(sys.argv[1]))',
  'paper = "单选|原库规则|10|原库同步题甲题干内容？|选项一/选项二/选项三/选项四|B|原库解析甲|30\\n判断|原库规则|5|原库判断题丙？||对|判断解析|20\\n填空|原库规则|5|原库填空题丁？||星期四|填空解析|30"',
  's.call({"action":"create", "name":"原库联动卷一号", "text": paper, "limit": 10, "goal": 15})',
  'con = sqlite3.connect(sys.argv[1])',
  'con.execute("PRAGMA journal_mode=WAL")',
  'con.execute("PRAGMA wal_autocheckpoint=0")',
  'con.execute("CREATE TABLE IF NOT EXISTS wal_touch(x)")',
  'con.execute("INSERT INTO wal_touch VALUES (1)")',
  'con.commit()',
  'con.execute("BEGIN")',
  'con.execute("SELECT count(*) FROM projects").fetchone()',
  'print("READY", flush=True)',
  'sys.stdin.read()',
  'con.rollback()',
  'con.close()',
].join('\n');

checkGroup('06', '本机原库只读同步 UI：带 WAL 源库 hash/mtime 不变，重复同步幂等不翻倍且提示保留', 90000, async () => {
  const legacyDir = path.join(work, 'legacy-src');
  fs.mkdirSync(legacyDir, { recursive: true });
  const legacyDb = path.join(legacyDir, 'personal.db');
  const holder = spawn(pythonExe, ['-B', '-X', 'utf8', '-c', LEGACY_HOLDER_PY, legacyDb, review], {
    cwd: review,
    env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1', PYTHONIOENCODING: 'utf-8' },
    windowsHide: true,
    stdio: ['pipe', 'pipe', 'pipe'],
  });
  liveChildren.add(holder);
  let herr = '';
  holder.stderr.on('data', (d) => { herr += d.toString('utf8'); });
  await new Promise((resolve, reject) => {
    let buf = '';
    const timer = setTimeout(() => reject(new Error('原库造数超时: ' + buf + herr)), 15000);
    holder.stdout.on('data', (d) => {
      buf += d.toString('utf8');
      if (buf.includes('READY')) { clearTimeout(timer); resolve(); }
    });
    holder.on('close', (code) => { clearTimeout(timer); reject(new Error('原库造数进程退出 ' + code + ' ' + herr)); });
  });

  const snapshotSource = () => {
    const snap = {};
    for (const suffix of ['', '-wal', '-shm']) {
      const f = legacyDb + suffix;
      if (fs.existsSync(f)) {
        const st = fs.statSync(f);
        snap[suffix || 'db'] = { hash: sha256File(f), mtimeMs: st.mtimeMs, size: st.size };
      }
    }
    return snap;
  };
  assert.ok(fs.existsSync(legacyDb + '-wal'), '源库 WAL 文件真实存在');
  const snapBefore = snapshotSource();
  assert.ok(snapBefore['-wal'], 'WAL 在快照中存在');

  await runInstance({
    label: 's06-legacy',
    server: { env: { EXAM_DUEL_LEGACY_DB: legacyDb } },
    cleanup: async () => {
      try { holder.stdin.end(); } catch {}
      await Promise.race([once(holder, 'close').catch(() => {}), sleep(3000)]);
      await stopChild(holder);
    },
  }, async ({ page, base, post: api }) => {
    await page.goto(base + '#settings');
    await page.locator('#legacy-import-btn').waitFor({ state: 'visible' });
    const r1p = page.waitForResponse((r) => r.url().endsWith('/api') && String(r.request().postData() || '').includes('legacy_import'));
    await page.locator('#legacy-import-btn').click();
    const out1 = await (await r1p).json();
    assert.equal(out1.sourceFound, true);
    assert.equal(out1.imported, 1, '首次导入 1 卷: ' + JSON.stringify(out1));
    const txt1 = await page.locator('#legacy-import-result').textContent();
    assert.ok(txt1.includes('同步完成') && txt1.includes('新增 1 卷'), '首次同步结果文案完整显示: ' + txt1);

    await page.locator('a[data-nav="home"]').click();
    await page.locator('#free-project option').first().waitFor({ state: 'attached' });
    const names1 = await page.locator('#free-project option').allTextContents();
    assert.ok(names1.some((t) => t.includes('原库联动卷一号')), '导入试卷出现在自习范围下拉');
    const list1 = (await api('list')).body.projects;
    assert.equal(list1.length, 1);

    await page.locator('a[data-nav="settings"]').click();
    await page.locator('#legacy-import-btn').waitFor({ state: 'visible' });
    const r2p = page.waitForResponse((r) => r.url().endsWith('/api') && String(r.request().postData() || '').includes('legacy_import'));
    await page.locator('#legacy-import-btn').click();
    const out2 = await (await r2p).json();
    assert.equal(out2.imported, 0, '第二次同步新增为 0');
    assert.ok(out2.reused >= 1, '第二次同步复用已有试卷');
    const txt2 = await page.locator('#legacy-import-result').textContent();
    assert.ok(txt2.includes('新增 0 卷') && txt2.includes('复用已有'), '第二次同步结果文案不被刷新覆盖: ' + txt2);

    const list2 = (await api('list')).body.projects;
    assert.equal(list2.length, 1, '自习试卷列表不翻倍');

    const snapAfter = snapshotSource();
    assert.deepEqual(snapAfter, snapBefore, '原库 .db/-wal/-shm 的 sha256/mtime/大小完全未变');
  });
});

async function fillAiSettings(page, { baseUrl, model, apiKey, allowLocal = true, timeoutSec = 12 }) {
  await page.locator('#ai-base-url').waitFor({ state: 'visible' });
  await page.locator('#ai-base-url').fill(baseUrl);
  await page.locator('#ai-model').fill(model);
  await page.locator('#ai-api-key').fill(apiKey);
  if (allowLocal) await page.locator('#ai-allow-local').check();
  else await page.locator('#ai-allow-local').uncheck();
  await page.locator('#ai-timeout').fill(String(timeoutSec));
  await page.locator('#ai-form button[type="submit"]').click();
}

checkGroup('07', 'AI 对手本机 mock：部分作答与回退、AI 讲解不改分、500 与超时全回退打完、Key 不落盘', 240000, async () => {
  const secret1 = 'sk-e2e-partial-111111';
  const mockState1 = {
    mode: 'partial',
    secretKey: secret1,
    explainText: '这是来自本机模拟接口的讲解：先看清题干限定条件，再逐项核对。',
    userContents: [],
    moveAnswer: 'B',
  };
  const mock1 = await startMockAi(mockState1);
  await runInstance({
    label: 's07-ai-partial',
    cleanup: () => mock1.close(),
  }, async ({ page, base, dbPath, post: api }) => {
    await page.goto(base + '#settings');
    await fillAiSettings(page, { baseUrl: mock1.baseUrl, model: 'mock-tid-1', apiKey: secret1, allowLocal: true, timeoutSec: 12 });
    await page.locator('#ai-test-btn').click();
    await page.waitForFunction(() => (document.querySelector('#ai-test-result')?.textContent || '').includes('连接成功'), null, { timeout: 15000 });
    assert.ok(!(await page.locator('#ai-test-result').textContent()).includes(secret1));

    await page.locator('a[data-nav="home"]').click();
    await page.locator('#home-hero-title').waitFor({ state: 'visible' });
    await page.locator('[data-action="clear-packs"]').click();
    await page.locator('.pack-checkbox[value="world_flag"]').check();
    await page.locator('#free-count').selectOption('5');
    await page.locator('#free-opponent').selectOption('ai');
    await page.locator('#free-start-btn').click();
    await page.waitForURL(/#battle$/, { timeout: 30000 });
    await waitPhase(page, 'question');

    const info0 = dbQuery(dbPath, 'answer');
    assert.equal(info0.totalRounds, 5);
    assert.equal(info0.aiMeta.requested, 5);
    assert.equal(info0.aiMeta.answered, 4, 'AI 返回 4 题有效答案');
    assert.equal(info0.aiMeta.fallback, 1, '缺失的 1 题回退基准替身');
    for (let i = 0; i < 5; i += 1) {
      if (i < 4) {
        assert.equal(info0.plans[i].source, 'ai');
        assert.equal(info0.plans[i].aiFallback, false);
        assert.equal(info0.plans[i].answer, 'B', '做题王采用 AI 给出的 B 而非标准答案');
      } else {
        assert.equal(info0.plans[i].source, 'ai-fallback');
        assert.equal(info0.plans[i].aiFallback, true);
      }
    }
    const bannerText = await page.locator('[data-ai-meta]').textContent();
    assert.ok(bannerText.includes('AI 作答 4 题') && bannerText.includes('回退基准替身 1 题'), bannerText);

    const moveReqs = mock1.requests.filter((r) => {
      try {
        const msgs = r.body.messages || [];
        return msgs.some((m) => m.role === 'user' && typeof m.content === 'string' && m.content.startsWith('{"questions"'));
      } catch { return false; }
    });
    assert.ok(moveReqs.length >= 1);
    assert.equal(moveReqs[0].auth, 'Bearer ' + secret1, '后端代理携带 Bearer Key 调 mock');
    assert.equal(moveReqs[0].body.model, 'mock-tid-1');
    const sentItems = JSON.parse(moveReqs[0].body.messages[1].content).questions;
    for (const item of sentItems) {
      assert.deepEqual(Object.keys(item).sort(), ['key', 'options', 'stem', 'type'], '发给 AI 的题目不含答案/解析/出处字段');
    }

    await answerAndSubmit(page, dbPath, 'correct');
    assert.ok((await page.locator('[data-card="boss"]').textContent()).includes('AI 作答'));
    const beforeExplain = (await api('duel_load', { id: info0.id })).body.battle;
    await page.locator('#ai-explain-btn').click();
    await page.locator('#ai-explain-result').waitFor({ state: 'visible' });
    assert.ok((await page.locator('#ai-explain-result').textContent()).includes('本机模拟接口的讲解'));
    const afterExplain = (await api('duel_load', { id: info0.id })).body.battle;
    assert.equal(afterExplain.revision, beforeExplain.revision, 'AI 讲解不改 revision');
    assert.equal(afterExplain.playerHp, beforeExplain.playerHp);
    assert.equal(afterExplain.bossHp, beforeExplain.bossHp);
    assert.equal(afterExplain.feedback.playerScore, beforeExplain.feedback.playerScore);

    await nextUi(page);
    await playToFinish(page, dbPath, 'correct');

    const lsRaw = await page.evaluate(() => JSON.stringify(window.localStorage));
    assert.ok(!lsRaw.includes(secret1), 'localStorage 不含 API Key');
    const aiStored = await page.evaluate((k) => window.localStorage.getItem(k), AI_KEY);
    assert.ok(aiStored);
    assert.equal('apiKey' in JSON.parse(aiStored), false);
    const exported = (await api('duel_export')).body;
    assert.ok(!JSON.stringify(exported).includes(secret1), '服务端导出 JSON 不含 Key');
    assert.ok(!(await page.evaluate(() => document.documentElement.innerHTML)).includes(secret1));
    assert.ok(!(await page.evaluate(() => document.body.innerText)).includes(secret1));
  });

  const secret2 = 'sk-e2e-fail500-222222';
  const mockState2 = { mode: 'fail500', secretKey: secret2, explainText: '', userContents: [] };
  const mock2 = await startMockAi(mockState2);
  await runInstance({
    label: 's07-ai-500',
    cleanup: () => mock2.close(),
  }, async ({ page, base, dbPath }) => {
    await page.goto(base + '#settings');
    await fillAiSettings(page, { baseUrl: mock2.baseUrl, model: 'mock-500', apiKey: secret2, allowLocal: true, timeoutSec: 5 });
    await page.locator('a[data-nav="home"]').click();
    await page.locator('#home-hero-title').waitFor({ state: 'visible' });
    await page.locator('[data-action="clear-packs"]').click();
    await page.locator('.pack-checkbox[value="world_flag"]').check();
    await page.locator('#free-count').selectOption('5');
    await page.locator('#free-opponent').selectOption('ai');
    await page.locator('#free-start-btn').click();
    await page.waitForURL(/#battle$/, { timeout: 30000 });
    await waitPhase(page, 'question');

    const info = dbQuery(dbPath, 'answer');
    assert.equal(info.aiMeta.fallback, 5, 'HTTP 500 全部回退');
    assert.equal(info.aiMeta.answered, 0);
    assert.ok(info.aiMeta.reason && !info.aiMeta.reason.includes(secret2));
    const banner = await page.locator('[data-ai-meta]').textContent();
    assert.ok(banner.includes('回退基准替身 5 题'));
    assert.ok(!banner.includes(secret2), '回退原因已脱敏不含 Key');

    await answerAndSubmit(page, dbPath, 'correct');
    const bossCardText = await page.locator('[data-card="boss"]').textContent();
    assert.ok(bossCardText.includes('回退'), '反馈卡明示本题为回退替身: ' + bossCardText);
    await nextUi(page);
    await playToFinish(page, dbPath, 'correct');
    const end = dbQuery(dbPath, 'answer');
    assert.equal(end.phase, 'finished', 'AI 500 回退后仍能完整打完一局');

    await page.locator('a[data-nav="settings"]').click();
    await page.locator('#export-save-btn').waitFor({ state: 'visible' });
    const [dl] = await Promise.all([page.waitForEvent('download'), page.locator('#export-save-btn').click()]);
    const raw = fs.readFileSync(await dl.path(), 'utf8');
    assert.ok(!raw.includes(secret2), '下载的存档文件不含 Key');
    assert.equal(JSON.parse(raw).app, 'exam-duel');
    assert.ok(mock2.requests.length >= 1 && mock2.requests[0].auth === 'Bearer ' + secret2);
  });

  const secret3 = 'sk-e2e-slow-333333';
  const mockState3 = { mode: 'slow', secretKey: secret3, explainText: '', userContents: [] };
  const mock3 = await startMockAi(mockState3);
  await runInstance({
    label: 's07-ai-timeout',
    cleanup: () => mock3.close(),
  }, async ({ page, base, dbPath }) => {
    await page.goto(base + '#settings');
    await fillAiSettings(page, { baseUrl: mock3.baseUrl, model: 'mock-slow', apiKey: secret3, allowLocal: true, timeoutSec: 3 });
    await page.locator('a[data-nav="home"]').click();
    await page.locator('#home-hero-title').waitFor({ state: 'visible' });
    await page.locator('[data-action="clear-packs"]').click();
    await page.locator('.pack-checkbox[value="world_flag"]').check();
    await page.locator('#free-count').selectOption('5');
    await page.locator('#free-opponent').selectOption('ai');
    const t0 = Date.now();
    await page.locator('#free-start-btn').click();
    await page.waitForURL(/#battle$/, { timeout: 30000 });
    await waitPhase(page, 'question', 30000);
    const startMs = Date.now() - t0;
    assert.ok(startMs < 9000, `timeoutSec=3 应在秒级超时返回，实际 ${startMs}ms`);
    const info = dbQuery(dbPath, 'answer');
    assert.equal(info.aiMeta.fallback, 5, '超时全部回退');
    assert.equal(info.aiMeta.answered, 0);
    assert.ok(String(info.aiMeta.reason).includes('超时'), '回退原因明示超时: ' + info.aiMeta.reason);
    assert.ok(!info.aiMeta.reason.includes(secret3));
    await playToFinish(page, dbPath, 'correct');
    assert.equal(dbQuery(dbPath, 'answer').phase, 'finished');
  });
});

checkGroup('08', 'AI 预设保留 Key、allowLocal/元数据/用户信息 SSRF 拦截、Key 会话记忆可选与立即清除', 120000, async () => {
  await runInstance({ label: 's08-ai-settings' }, async ({ page, base }) => {
    const key = 'sk-e2e-preset-444444';
    await page.goto(base + '#settings');
    await page.locator('#ai-api-key').waitFor({ state: 'visible' });
    await page.locator('#ai-api-key').fill(key);

    await page.locator('[data-preset="deepseek"]').click();
    assert.equal(await page.locator('#ai-base-url').inputValue(), 'https://api.deepseek.com/v1');
    assert.equal(await page.locator('#ai-model').inputValue(), 'deepseek-chat');
    assert.equal(await page.locator('#ai-allow-local').isChecked(), false);
    assert.equal(await page.locator('#ai-api-key').inputValue(), key);

    await page.locator('[data-preset="ollama"]').click();
    assert.equal(await page.locator('#ai-base-url').inputValue(), 'http://127.0.0.1:11434/v1');
    assert.equal(await page.locator('#ai-allow-local').isChecked(), true);
    assert.equal(await page.locator('#ai-api-key').inputValue(), key);

    await page.locator('[data-preset="openai"]').click();
    assert.equal(await page.locator('#ai-base-url').inputValue(), 'https://api.openai.com/v1');
    assert.equal(await page.locator('#ai-api-key').inputValue(), key);

    await page.locator('#toggle-key-btn').click();
    assert.equal(await page.locator('#ai-api-key').getAttribute('type'), 'text');
    await page.locator('#toggle-key-btn').click();
    assert.equal(await page.locator('#ai-api-key').getAttribute('type'), 'password');

    const runReject = async (url, allowLocal, expectFragment) => {
      await page.locator('#ai-base-url').fill(url);
      if (allowLocal) await page.locator('#ai-allow-local').check();
      else await page.locator('#ai-allow-local').uncheck();
      await page.locator('#ai-timeout').fill('12');
      const t0 = Date.now();
      await page.locator('#ai-test-btn').click();
      await page.waitForFunction(() => (document.querySelector('#ai-test-result')?.textContent || '').includes('连接失败'), null, { timeout: 8000 });
      const elapsed = Date.now() - t0;
      const text = await page.locator('#ai-test-result').textContent();
      assert.ok(elapsed < 5000, `SSRF 应在联网前毫秒级拒绝，实际 ${elapsed}ms`);
      assert.ok(text.includes(expectFragment), `${url} 失败原因含「${expectFragment}」: ${text}`);
      assert.ok(!text.includes(key), '错误提示绝不泄露 Key');
    };
    await runReject('http://127.0.0.1:11434/v1', false, '允许本地模型');
    await runReject('http://169.254.169.254/v1', true, '元数据');
    await runReject('https://user:plainpass123@example.com/v1', false, '用户名或密码');
    await runReject('http://8.8.8.8/v1', true, '本机或内网');

    await page.locator('#ai-base-url').fill('https://api.openai.com/v1');
    if (await page.locator('#ai-remember-key').isChecked()) await page.locator('#ai-remember-key').uncheck();
    await page.locator('#ai-api-key').fill('sk-session-off-10101');
    await page.locator('#ai-timeout').fill('12');
    let storages = await page.evaluate(() => ({ ls: JSON.stringify(localStorage), ss: JSON.stringify(sessionStorage) }));
    assert.ok(!storages.ls.includes('sk-session-off-10101'));
    assert.ok(!storages.ss.includes('sk-session-off-10101'));
    await page.reload();
    await page.locator('#ai-api-key').waitFor({ state: 'visible' });
    assert.equal(await page.locator('#ai-api-key').inputValue(), '', '未勾选会话记忆刷新后不恢复 Key');

    await page.locator('#ai-api-key').fill('sk-session-on-20202');
    await page.locator('#ai-remember-key').check();
    storages = await page.evaluate(() => ({ ls: JSON.stringify(localStorage), ss: JSON.stringify(sessionStorage) }));
    assert.ok(storages.ss.includes('sk-session-on-20202'), '勾选会话记忆写入 sessionStorage');
    assert.ok(!storages.ls.includes('sk-session-on-20202'), '勾选会话记忆也不写 localStorage');
    await page.reload();
    await page.locator('#ai-api-key').waitFor({ state: 'visible' });
    assert.equal(await page.locator('#ai-api-key').inputValue(), 'sk-session-on-20202', '会话内刷新恢复 Key');
    assert.equal(await page.locator('#ai-remember-key').isChecked(), true);

    await page.locator('[data-action="clear-api-key"]').click();
    assert.equal(await page.locator('#ai-api-key').inputValue(), '');
    storages = await page.evaluate(() => ({ ls: JSON.stringify(localStorage), ss: JSON.stringify(sessionStorage) }));
    assert.ok(!storages.ls.includes('sk-session-on-20202') && !storages.ss.includes('sk-session-on-20202'));
    await page.reload();
    await page.locator('#ai-api-key').waitFor({ state: 'visible' });
    assert.equal(await page.locator('#ai-api-key').inputValue(), '');
  });
});

checkGroup('09', '错题复仇（含 1–2 题边界）与跨场掌握、空错题提示、报错 XSS 与导出、存档预览确认导入', 150000, async () => {
  await runInstance({ label: 's09-revenge' }, async ({ page, base, dbPath, post: api }) => {
    await startFreeViaUi(page, base, {
      packIds: ['world_flag'], count: 5, assist: 'standard', difficulty: 'normal', opponentMode: 'standard',
    });
    for (let i = 0; i < 5; i += 1) {
      await answerAndSubmit(page, dbPath, i < 2 ? 'wrong' : 'correct');
      await nextUi(page);
    }
    await waitPhase(page, 'finished');
    const prof = (await api('duel_bootstrap')).body.profile;
    assert.equal(prof.unmasteredCount, 2, '恰好 2 道未掌握错题: ' + JSON.stringify(prof.wrongList.map((w) => w.mastered)));
    const wrongUids = prof.wrongList.filter((w) => !w.mastered).map((w) => w.uid);

    await page.locator('a[data-nav="records"]').click();
    await page.locator('#revenge-start-btn').waitFor({ state: 'visible' });
    await page.locator('#revenge-start-btn').click();
    await page.waitForURL(/#battle$/, { timeout: 20000 });
    await waitPhase(page, 'question');
    const rInfo = dbQuery(dbPath, 'answer');
    assert.equal(rInfo.totalRounds, 3, '仅 2 道错题时循环抽足至少 3 轮不报错');
    for (const uid of rInfo.questionUids) assert.ok(wrongUids.includes(uid), '复仇题来自未掌握错题池');
    await playToFinish(page, dbPath, 'correct');

    const prof2 = (await api('duel_bootstrap')).body.profile;
    assert.equal(prof2.unmasteredCount, 0, '跨场未辅助满分答对后标记掌握');
    for (const uid of wrongUids) {
      const item = prof2.wrongList.find((w) => w.uid === uid);
      assert.ok(item && item.mastered === true, '错题 uid 已掌握: ' + uid);
    }
    const rawProf = await dbQuery(dbPath, 'profile');
    for (const uid of wrongUids) assert.equal(rawProf.wrongBook[uid].mastered, true);

    await page.locator('a[data-nav="records"]').click();
    await page.locator('#revenge-start-btn').waitFor({ state: 'visible' });
    await page.locator('#revenge-start-btn').click();
    await sleep(400);
    assert.match(page.url(), /#records$/);
    assert.ok((await page.locator('#records-action-status').textContent()).includes('错题本里还没有未攻克'));
    assert.ok((await page.locator('#toast-region').textContent()).includes('错题本'));
  });

  await runInstance({ label: 's09-report-import' }, async ({ page, base, dbPath, post: api }) => {
    await startFreeViaUi(page, base, { packIds: ['world_flag'], count: 3, assist: 'standard' });
    await answerAndSubmit(page, dbPath, 'correct');
    await page.locator('#report-question-btn').click();
    await page.locator('#report-submit-btn').waitFor({ state: 'visible' });
    const cats = await page.locator('#report-category option').allTextContents();
    assert.deepEqual(cats, ['答案有误', '题目歧义', '出处过时', '表述不清', '其他']);
    await page.locator('#report-category').selectOption('答案有误');
    const xssDetail = 'XSS_PROBE"><script>window.__xss1=1</script><img src=x onerror="window.__xss2=1">测试报错';
    await page.locator('#report-detail').fill(xssDetail);
    await page.locator('#report-submit-btn').click();
    await page.locator('.modal-card').waitFor({ state: 'detached' });
    await page.waitForFunction(() => (document.querySelector('#toast-region')?.textContent || '').includes('题目报错已记录'));
    assert.equal(await page.evaluate(() => window.__xss1), undefined, 'script XSS 未执行');
    assert.equal(await page.evaluate(() => window.__xss2), undefined, 'onerror XSS 未执行');
    assert.equal(await page.locator('img[src="x"]').count(), 0);

    await page.locator('a[data-nav="settings"]').click();
    await page.locator('#export-save-btn').waitFor({ state: 'visible' });
    const memoryKey = 'sk-export-shield-30303';
    await page.locator('#ai-api-key').fill(memoryKey);
    await page.locator('#ai-timeout').fill('12');

    const [repDl] = await Promise.all([page.waitForEvent('download'), page.locator('#export-reports-btn').click()]);
    const repData = JSON.parse(fs.readFileSync(await repDl.path(), 'utf8'));
    assert.equal(repData.app, 'exam-duel-reports');
    assert.equal(repData.version, 1);
    assert.equal(repData.count, repData.questionReports.length);
    assert.ok(repData.count >= 1);
    const foundRep = repData.questionReports.find((r) => String(r.detail).includes('XSS_PROBE'));
    assert.ok(foundRep, '导出的报错 JSON 含刚才提交的记录');
    assert.ok(foundRep.stem && foundRep.stem.length > 0, '报错记录附带非空题干');
    assert.ok(foundRep.reference && foundRep.reference.length > 0, '报错记录附带非空参考答案');
    assert.equal(foundRep.category, '答案有误');
    assert.ok(!JSON.stringify(repData).includes(memoryKey));

    const [saveDl] = await Promise.all([page.waitForEvent('download'), page.locator('#export-save-btn').click()]);
    const saveRaw = fs.readFileSync(await saveDl.path(), 'utf8');
    assert.ok(!saveRaw.includes(memoryKey), '内存中的 Key 不进入下载存档');
    const saveObj = JSON.parse(saveRaw);
    assert.equal(saveObj.app, 'exam-duel');
    assert.equal(saveObj.version, 1);

    await page.locator('#nickname-input').fill('本机改名后');
    const nickResp1 = page.waitForResponse((r) => r.url().endsWith('/api') && String(r.request().postData() || '').includes('duel_update_profile'));
    await page.locator('[data-action="save-nickname"]').click();
    await nickResp1;

    const bad1 = path.join(work, 'bad-save-1.json');
    const bad2 = path.join(work, 'bad-save-2.json');
    fs.writeFileSync(bad1, '{not valid json');
    fs.writeFileSync(bad2, JSON.stringify({ app: 'other-app', version: 99 }));
    await page.locator('#import-file-input').setInputFiles(bad1);
    await page.waitForFunction(() => (document.querySelector('#import-status')?.textContent || '').includes('导入失败'));
    // 回归：设置页因保存昵称等操作整体重渲染后，导入状态文案不能丢失或退回默认值
    await page.locator('#nickname-input').fill('竞态回归昵称');
    const nickResp2 = page.waitForResponse((r) => r.url().endsWith('/api') && String(r.request().postData() || '').includes('duel_update_profile'));
    await page.locator('[data-action="save-nickname"]').click();
    await nickResp2;
    await page.waitForFunction(() => (document.querySelector('#import-status')?.textContent || '').includes('导入失败'));
    assert.equal(await page.locator('.modal-card').count(), 0);
    await page.locator('#import-file-input').setInputFiles(bad2);
    await page.waitForFunction(() => (document.querySelector('#import-status')?.textContent || '').includes('校验未通过'));
    assert.equal(await page.locator('.modal-card').count(), 0);

    const goodObj = JSON.parse(saveRaw);
    goodObj.profile.nickname = '存档还原小桃';
    goodObj.profile.rating = 1357;
    const goodPath = path.join(work, 'good-save.json');
    fs.writeFileSync(goodPath, JSON.stringify(goodObj));
    await page.locator('#import-file-input').setInputFiles(goodPath);
    await page.locator('#import-confirm-btn').waitFor({ state: 'attached' });
    assert.equal(await page.locator('#import-confirm-btn').isDisabled(), true, '未勾选确认前导入按钮禁用');
    assert.ok((await page.locator('.modal-card').textContent()).includes('存档导入预览与确认'));
    await page.locator('input[name="import-mode"][value="replace"]').check();
    await page.locator('#import-confirm-check').check();
    assert.equal(await page.locator('#import-confirm-btn').isEnabled(), true);
    await page.locator('#import-confirm-btn').click();
    await page.locator('.modal-card').waitFor({ state: 'detached' });
    await page.waitForFunction(() => {
      const t = document.querySelector('#import-status')?.textContent || '';
      return t.includes('已导入') && t.includes('替换模式');
    });
    const afterProf = (await api('duel_bootstrap')).body.profile;
    assert.equal(afterProf.nickname, '存档还原小桃');
    assert.equal(afterProf.rating, 1357);
    assert.equal(await page.locator('#nickname-input').inputValue(), '存档还原小桃');
  });
});

checkGroup('10', '键盘全路径：Tab 焦点环、弹窗循环与 Esc 归还、A/B 选择、Enter 单次提交与下一题、输入隔离', 150000, async () => {
  await runInstance({ label: 's10-keyboard' }, async ({ page, base, dbPath }) => {
    await page.goto(base + '#home');
    await page.locator('#hero-start-btn').waitFor({ state: 'visible' });

    for (let i = 0; i < 3; i += 1) {
      await page.keyboard.press('Tab');
      const vis = await page.evaluate(() => {
        const el = document.activeElement;
        if (!el || el === document.body) return { ok: false };
        const cs = getComputedStyle(el);
        const r = el.getBoundingClientRect();
        const outlineOk = cs.outlineStyle !== 'none' && parseFloat(cs.outlineWidth) >= 2;
        const shadowOk = cs.boxShadow && cs.boxShadow !== 'none';
        return { ok: r.width > 0 && r.height > 0 && (outlineOk || Boolean(shadowOk)), outline: cs.outline };
      });
      assert.ok(vis.ok, `第 ${i + 1} 次 Tab 焦点可见: ${JSON.stringify(vis)}`);
    }

    const rulesBtn = page.locator('#route-home [data-action="open-rules"]').first();
    await rulesBtn.focus();
    await page.keyboard.press('Enter');
    await page.locator('.modal-card').waitFor({ state: 'visible' });
    await sleep(80);
    const inModal = () => page.evaluate(() => Boolean(document.activeElement?.closest('.modal-card')));
    assert.equal(await inModal(), true, '弹窗打开后焦点进入弹窗');
    for (let i = 0; i < 16; i += 1) {
      await page.keyboard.press('Tab');
      assert.equal(await inModal(), true, `Tab 第 ${i + 1} 次仍在弹窗焦点圈内`);
    }
    const wrapCheck = await page.evaluate(() => {
      const sec = document.querySelector('.modal-card');
      const sel = 'button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])';
      const items = Array.from(sec.querySelectorAll(sel)).filter((n) => !n.hidden && n.getClientRects().length > 0);
      items[items.length - 1].focus();
      return items.length;
    });
    assert.ok(wrapCheck >= 2);
    await page.keyboard.press('Tab');
    const wrappedToFirst = await page.evaluate(() => {
      const sec = document.querySelector('.modal-card');
      const items = Array.from(sec.querySelectorAll('button:not([disabled]), a[href]')).filter((n) => !n.hidden && n.getClientRects().length > 0);
      return document.activeElement === items[0];
    });
    assert.equal(wrappedToFirst, true, '末尾 Tab 循环回首项');
    await page.keyboard.press('Shift+Tab');
    const backToLast = await page.evaluate(() => {
      const sec = document.querySelector('.modal-card');
      const items = Array.from(sec.querySelectorAll('button:not([disabled]), a[href]')).filter((n) => !n.hidden && n.getClientRects().length > 0);
      return document.activeElement === items[items.length - 1];
    });
    assert.equal(backToLast, true, '首项 Shift+Tab 循环回末项');
    await page.keyboard.press('Escape');
    await page.locator('.modal-card').waitFor({ state: 'detached' });
    await sleep(80);
    assert.equal(await rulesBtn.evaluate((el) => document.activeElement === el), true, 'Esc 关闭弹窗焦点归还触发按钮');

    await startFreeViaUi(page, base, { packIds: ['world_flag'], count: 5, assist: 'standard' });
    let submitCount = 0;
    let nextCount = 0;
    let skillCount = 0;
    page.on('request', (req) => {
      if (!req.url().endsWith('/api')) return;
      let a = '';
      try { a = JSON.parse(req.postData() || '{}').action || ''; } catch {}
      if (a === 'duel_submit') submitCount += 1;
      if (a === 'duel_next') nextCount += 1;
      if (a === 'duel_skill') skillCount += 1;
    });

    await page.locator('#question-stem').focus();
    await page.keyboard.press('a');
    assert.equal(await page.locator('.option-btn[data-letter="A"]').getAttribute('aria-pressed'), 'true');
    await page.keyboard.press('b');
    assert.equal(await page.locator('.option-btn[data-letter="B"]').getAttribute('aria-pressed'), 'true');
    assert.equal(await page.locator('.option-btn[data-letter="A"]').getAttribute('aria-pressed'), 'false');

    await page.locator('#instant-submit-inline').focus();
    await page.keyboard.press('c');
    await page.keyboard.press('1');
    assert.equal(await page.locator('.option-btn[data-letter="B"]').getAttribute('aria-pressed'), 'true', 'input 聚焦时字母不改选项');
    assert.equal(skillCount, 0, 'input 聚焦时数字 1 不触发技能');

    const info0 = dbQuery(dbPath, 'answer');
    await page.locator('#question-stem').focus();
    await page.keyboard.press(info0.uiValues[0].toLowerCase());
    assert.equal(await page.locator(`.option-btn[data-value=${JSON.stringify(info0.uiValues[0])}]`).getAttribute('aria-pressed'), 'true');
    await page.keyboard.press('Enter');
    await waitPhase(page, 'feedback');
    await sleep(200);
    assert.equal(submitCount, 1, 'Enter 只提交一次');
    assert.equal(await page.evaluate(() => document.activeElement && document.activeElement.id), 'next-round-btn', '结算后焦点移到下一题按钮');

    await page.keyboard.press('Enter');
    await page.waitForFunction(() => !document.querySelector('[data-feedback="true"]') && Boolean(document.querySelector('#question-stem')));
    await sleep(200);
    assert.equal(nextCount, 1, '焦点在下一题按钮上 Enter 只触发一次 next');
    assert.equal(dbQuery(dbPath, 'answer').roundIndex, 1, '只前进一题不跳题');

    const info1 = dbQuery(dbPath, 'answer');
    await page.locator('#question-stem').focus();
    await page.keyboard.press(info1.uiValues[0].toLowerCase());
    await page.evaluate(() => {
      for (let i = 0; i < 3; i += 1) {
        document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
      }
    });
    await page.keyboard.press('Enter');
    await waitPhase(page, 'feedback');
    await sleep(200);
    assert.equal(submitCount, 2, '连发多次 Enter 仍只提交一次');

    await page.locator('#question-stem').focus();
    await page.keyboard.press('Enter');
    await page.waitForFunction(() => !document.querySelector('[data-feedback="true"]') && Boolean(document.querySelector('#question-stem')));
    await sleep(150);
    assert.equal(nextCount, 2, '反馈阶段非按钮焦点 Enter 也只触发一次 next');
    assert.equal(dbQuery(dbPath, 'answer').roundIndex, 2);

    await page.locator('#question-stem').focus();
    await page.keyboard.press('Escape');
    await page.locator('.modal-card', { hasText: '对局已暂停' }).waitFor({ state: 'visible' });
    await page.locator('#paused-banner').waitFor({ state: 'visible' });
    assert.equal(dbQuery(dbPath, 'answer').paused, true);
    await page.keyboard.press('Escape');
    await page.locator('.modal-card').waitFor({ state: 'detached' });
    await page.locator('#paused-banner').waitFor({ state: 'visible' });
    await page.locator('#resume-battle-btn').click();
    await page.locator('#paused-banner').waitFor({ state: 'detached' });
    assert.equal(dbQuery(dbPath, 'answer').paused, false);
  });

  await runInstance({ label: 's10-fill-enter' }, async ({ page, base, dbPath }) => {
    await startFreeViaUi(page, base, {
      packIds: ['accounting_finance'], category: '会计等式与报表', count: 5, assist: 'standard',
    });
    let foundFill = false;
    for (let i = 0; i < 3; i += 1) {
      const info = dbQuery(dbPath, 'answer');
      if (info.type === '填空') { foundFill = true; break; }
      await answerAndSubmit(page, dbPath, 'correct');
      await nextUi(page);
    }
    assert.equal(foundFill, true, '会计等式与报表分类前 5 题必含至少一道填空');
    const fillInfo = dbQuery(dbPath, 'answer');
    assert.equal(fillInfo.type, '填空');
    let submits = 0;
    let skills = 0;
    page.on('request', (req) => {
      if (!req.url().endsWith('/api')) return;
      let a = '';
      try { a = JSON.parse(req.postData() || '{}').action || ''; } catch {}
      if (a === 'duel_submit') submits += 1;
      if (a === 'duel_skill') skills += 1;
    });
    await page.locator('#battle-answer-input').click();
    await page.keyboard.type(fillInfo.text, { delay: 15 });
    assert.equal(await page.locator('#battle-answer-input').inputValue(), fillInfo.text, '键盘逐字输入填空内容完整');
    await page.keyboard.press('Enter');
    await waitPhase(page, 'feedback');
    await sleep(200);
    assert.equal(submits, 1, '填空输入框 Enter 只提交一次');
    assert.equal(skills, 0);
    const kind = await page.locator('[data-feedback="true"]').getAttribute('data-outcome-kind');
    assert.ok(['fast_win', 'slow_win'].includes(kind), '输入标准答案满分: ' + kind);
  });
});

checkGroup('11', 'prefers-reduced-motion、高对比/静音/音量 0 持久化与 localStorage 损坏不白屏', 90000, async () => {
  assert.ok(duelCssSource.includes('@media (prefers-reduced-motion: reduce)'), 'CSS 含系统减弱动效媒体查询');
  await runInstance({
    label: 's11-prefs',
    contextOpts: { reducedMotion: 'reduce' },
    initScript: ({ pk, ak }) => {
      try {
        if (sessionStorage.getItem('__e2eCorruptedOnce')) return;
        sessionStorage.setItem('__e2eCorruptedOnce', '1');
        localStorage.setItem(pk, '{broken json!!');
        localStorage.setItem(ak, '["broken-array"');
      } catch {}
    },
    initArg: { pk: PREFS_KEY, ak: AI_KEY },
  }, async ({ page, base, post: api }) => {
    await page.goto(base + '#home');
    await page.locator('#home-hero-title').waitFor({ state: 'visible' });
    await page.locator('.pack-checkbox').first().waitFor({ state: 'attached' });
    assert.equal(await page.evaluate(() => matchMedia('(prefers-reduced-motion: reduce)').matches), true);
    const prefsParsed = await page.evaluate((k) => {
      try { const v = JSON.parse(localStorage.getItem(k)); return v && typeof v === 'object' && !Array.isArray(v); } catch { return false; }
    }, PREFS_KEY);
    assert.equal(prefsParsed, true, '损坏的本地偏好被安全重建为合法 JSON 对象');

    await page.locator('a[data-nav="settings"]').click();
    await page.locator('input[data-pref="highContrast"]').waitFor({ state: 'visible' });
    const divider = await page.locator('hr.panel-divider').evaluate((el) => {
      const r = el.getBoundingClientRect();
      return { width: Math.round(r.width), height: Math.round(r.height) };
    });
    assert.ok(divider.width >= 200 && divider.height <= 4, '偏好区分隔线是横贯面板的细线而不是缩成圆点: ' + JSON.stringify(divider));
    assert.equal(await page.locator('input[data-pref="sound"]').isChecked(), true, '损坏 JSON 回退到默认音效开启');
    await page.locator('input[data-pref="highContrast"]').check();
    assert.equal(await page.locator('body').evaluate((el) => el.classList.contains('high-contrast')), true);
    await page.locator('input[data-pref="sound"]').uncheck();
    assert.equal(await page.locator('body').evaluate((el) => el.classList.contains('sound-muted')), true);
    await page.locator('#pref-volume').focus();
    await page.keyboard.press('Home');
    assert.equal(await page.locator('label[for="pref-volume"]').textContent(), '音量大小（当前 0%）');

    let serverPrefs = null;
    for (let i = 0; i < 40; i += 1) {
      serverPrefs = (await api('duel_bootstrap')).body.profile.preferences;
      if (serverPrefs.highContrast === true && serverPrefs.sound === false && serverPrefs.volume === 0) break;
      await sleep(120);
    }
    assert.deepEqual(
      { highContrast: serverPrefs.highContrast, sound: serverPrefs.sound, volume: serverPrefs.volume },
      { highContrast: true, sound: false, volume: 0 },
      '偏好同步持久化到独立游戏档案',
    );
    await page.reload();
    await page.locator('input[data-pref="highContrast"]').waitFor({ state: 'visible' });
    await page.waitForFunction(() => document.body.classList.contains('high-contrast') && document.body.classList.contains('sound-muted'));
    assert.equal(await page.locator('#pref-volume').inputValue(), '0');
    assertGameMarkupClean(page);
  });
});

checkGroup('12', '五档视口矩阵：大厅/答题/反馈/结算/自习含iframe/设置零横向溢出、按钮高度与不遮挡', 300000, async () => {
  const viewports = [
    [320, 568],
    [360, 640],
    [390, 844],
    [768, 1024],
    [1440, 900],
  ];
  await runInstance({ label: 's12-responsive' }, async ({ page, base, dbPath }) => {
    const checkLayout = async (label, centerTargets = [], { checkTouch = true } = {}) => {
      for (const [w, h] of viewports) {
        await page.setViewportSize({ width: w, height: h });
        await sleep(90);
        const res = await page.evaluate(({ sels, doTouch }) => {
          const rootW = Math.max(document.documentElement.scrollWidth, document.body.scrollWidth);
          const winW = window.innerWidth;
          const smallBtns = [];
          if (doTouch) {
            for (const el of document.querySelectorAll('.btn, .option-btn, .skill-btn')) {
              if (!el.getClientRects().length) continue;
              if (el.closest('[hidden]') || el.closest('.sr-only')) continue;
              if (getComputedStyle(el).visibility === 'hidden') continue;
              const bh = el.getBoundingClientRect().height;
              if (bh < 43.5) smallBtns.push({ cls: el.className, text: (el.textContent || '').trim().slice(0, 24), h: Math.round(bh * 10) / 10 });
            }
          }
          const occluded = [];
          for (const sel of sels) {
            const el = document.querySelector(sel);
            if (!el) { occluded.push({ sel, why: 'missing' }); continue; }
            let ancestor = el;
            let inFixed = false;
            while (ancestor && ancestor !== document.documentElement) {
              if (getComputedStyle(ancestor).position === 'fixed') { inFixed = true; break; }
              ancestor = ancestor.parentElement;
            }
            if (!inFixed) el.scrollIntoView({ block: 'center', behavior: 'instant' });
            const r = el.getBoundingClientRect();
            const cx = Math.max(1, Math.min(winW - 1, r.left + r.width / 2));
            const cy = Math.max(1, Math.min(window.innerHeight - 1, r.top + r.height / 2));
            const hit = document.elementFromPoint(cx, cy);
            if (!(hit && (hit === el || el.contains(hit)))) {
              occluded.push({ sel, why: 'center-hit', hitTag: hit && (hit.tagName + '.' + hit.className) });
            }
          }
          let lastOptionCovered = null;
          let lastOptionUnreachable = null;
          if (document.body.classList.contains('battle-question-active')) {
            window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' });
            const bar = document.querySelector('.battle-action-bar');
            const opts = Array.from(document.querySelectorAll('#route-battle .option-btn'));
            const last = opts.length ? opts[opts.length - 1] : document.querySelector('#battle-answer-input');
            if (bar && last && getComputedStyle(bar).position === 'fixed') {
              const lr = last.getBoundingClientRect();
              const br = bar.getBoundingClientRect();
              lastOptionCovered = lr.bottom > br.top + 2 && lr.top < br.bottom - 2;
              last.scrollIntoView({ block: 'center', behavior: 'instant' });
              const r2 = last.getBoundingClientRect();
              const cx = Math.max(1, Math.min(winW - 1, r2.left + r2.width / 2));
              const cy = Math.max(1, Math.min(window.innerHeight - 1, r2.top + r2.height / 2));
              const hit = document.elementFromPoint(cx, cy);
              lastOptionUnreachable = !(r2.top >= 0 && r2.bottom <= br.top && hit && (hit === last || last.contains(hit)));
            }
          }
          return { overflow: rootW > winW + 1, rootW, winW, smallBtns, occluded, lastOptionCovered, lastOptionUnreachable };
        }, { sels: centerTargets, doTouch: checkTouch });
        assert.equal(res.overflow, false, `${label} @${w}x${h} 横向溢出 ${res.rootW}>${res.winW}`);
        assert.deepEqual(res.smallBtns, [], `${label} @${w} 存在高度 <44px 的触控按钮`);
        assert.deepEqual(res.occluded, [], `${label} @${w} 主按钮被遮挡: ${JSON.stringify(res.occluded)}`);
        assert.notEqual(res.lastOptionCovered, true, `${label} @${w} 滚到底后末选项仍被固定底栏遮挡`);
        assert.notEqual(res.lastOptionUnreachable, true, `${label} @${w} 末选项滚入视野后被固定栏遮挡或不可点击`);
      }
    };

    await page.goto(base + '#home');
    await page.locator('#free-start-btn').waitFor({ state: 'visible' });
    await checkLayout('大厅', ['#hero-start-btn', '#free-start-btn']);
    for (const [w] of [[320, 568], [1440, 900]]) {
      await page.setViewportSize({ width: w, height: 700 });
      await page.locator('#route-home [data-action="open-assets"]').first().click();
      await page.locator('#assets-dialog').waitFor({ state: 'visible' });
      const boxOk = await page.locator('#assets-dialog').evaluate((el) => {
        const r = el.getBoundingClientRect();
        return r.left >= -1 && r.right <= window.innerWidth + 1;
      });
      assert.equal(boxOk, true, `素材弹窗在 ${w}px 不超出屏幕`);
      await page.keyboard.press('Escape');
      await page.locator('#assets-dialog').waitFor({ state: 'detached' });
    }

    await startFreeViaUi(page, base, { packIds: ['world_flag'], count: 3, assist: 'standard' });
    assert.ok(await page.locator('img.flag-img').count() === 1);
    await page.waitForFunction(() => {
      const img = document.querySelector('img.flag-img');
      return Boolean(img && img.complete && img.naturalWidth > 0);
    });
    const flagOk = await page.locator('img.flag-img').evaluate((img) => img.complete && img.naturalWidth > 0 && getComputedStyle(img).objectFit === 'contain');
    assert.equal(flagOk, true, '旗图加载成功且 object-fit: contain 不拉伸');
    await checkLayout('答题页', ['#submit-answer-btn', '#pause-battle-btn']);

    await answerAndSubmit(page, dbPath, 'wrong');
    await checkLayout('交锋反馈页', ['#next-round-btn']);
    await nextUi(page);
    for (let i = 0; i < 6; i += 1) {
      if (await page.locator('#result-outcome-title').count()) break;
      await waitPhase(page, 'question');
      await page.locator('#blank-answer-btn').click();
      await waitPhase(page, 'feedback');
      await nextUi(page);
    }
    await waitPhase(page, 'finished');
    await checkLayout('结算页', ['#rematch-btn', '#share-text']);

    await page.locator('a[data-nav="study"]').click();
    await page.waitForURL(/#study$/);
    await page.waitForFunction(() => {
      const w = document.querySelector('#study-frame')?.contentWindow;
      const pg = w && w.document && w.document.querySelector('#page');
      return Boolean(w && typeof w.load === 'function' && pg && !pg.textContent.includes('正在读取本地试卷'));
    }, null, { timeout: 20000 });
    for (const [w, h] of viewports) {
      await page.setViewportSize({ width: w, height: h });
      await sleep(100);
      const studyFit = await page.evaluate(() => {
        const outerOk = Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) <= window.innerWidth + 1;
        const win = document.querySelector('#study-frame').contentWindow;
        const innerOk = Math.max(win.document.documentElement.scrollWidth, win.document.body.scrollWidth) <= win.innerWidth + 1;
        return { outerOk, innerOk, innerW: win.innerWidth, innerScroll: win.document.documentElement.scrollWidth };
      });
      assert.equal(studyFit.outerOk, true, `自习外层 @${w} 无横向溢出`);
      assert.equal(studyFit.innerOk, true, `自习 iframe @${w} 无横向溢出: ${JSON.stringify(studyFit)}`);
    }

    await page.locator('a[data-nav="settings"]').click();
    await page.locator('#ai-test-btn').waitFor({ state: 'visible' });
    await checkLayout('设置页', ['#ai-test-btn', '#export-save-btn']);
  });
});

checkGroup('13', 'file:// 离线指引不跳原端口、启动本机服务后手动与自动重连回 /#home', 120000, async () => {
  const portProbe = http.createServer();
  await new Promise((resolve) => portProbe.listen(0, '127.0.0.1', resolve));
  const freePort = portProbe.address().port;
  await new Promise((resolve) => portProbe.close(resolve));

  const fileDir = path.join(work, 'file-launch-web');
  copyTree(path.join(review, 'web'), fileDir);
  for (const name of ['duel.js', 'app.js']) {
    const fp = path.join(fileDir, name);
    if (fs.existsSync(fp)) {
      fs.writeFileSync(fp, fs.readFileSync(fp, 'utf8').replaceAll('http://127.0.0.1:18768', `http://127.0.0.1:${freePort}`), 'utf8');
    }
  }
  const fileUrl = pathToFileURL(path.join(fileDir, 'index.html')).href;
  const targetOrigin = `http://127.0.0.1:${freePort}`;
  const errors = [];
  const allowedOrigins = new Set([targetOrigin]);
  const context = await browser.newContext({ viewport: { width: 1280, height: 860 } });
  await context.addInitScript(() => {
    window.__cspViolations = [];
    window.addEventListener('securitypolicyviolation', (e) => window.__cspViolations.push(e.violatedDirective + ':' + e.blockedURI));
  });
  wireGuard(context, { allowedOrigins, errors, label: 's13-file' });
  context.on('request', (req) => {
    if (req.url().includes(':18768')) errors.push('file 模式仍请求旧默认端口: ' + req.url());
  });
  let server = null;
  let failure = null;
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    await page.goto(fileUrl);
    await page.locator('#file-reconnect').waitFor({ state: 'visible' });
    assert.ok((await page.locator('#route-home').textContent()).includes('启动游戏.cmd'));
    await page.waitForFunction(() => (document.querySelector('#file-status')?.textContent || '').includes('暂未检测到本机服务'), null, { timeout: 10000 });
    assert.ok(page.url().startsWith('file:'));
    assert.equal(await page.locator('#study-frame').getAttribute('src'), null, 'file 离线时不加载自习 iframe');

    server = await startServer({ port: freePort });
    assert.equal(server.port, freePort);
    await page.locator('#file-reconnect').click();
    await page.waitForURL(targetOrigin + '/#home', { timeout: 15000 });
    await page.locator('#home-hero-title').waitFor({ state: 'visible' });
    await page.locator('.pack-checkbox').first().waitFor({ state: 'attached' });
    assert.equal(page.url(), targetOrigin + '/#home');

    const page2 = await context.newPage();
    page2.setDefaultTimeout(15000);
    await page2.goto(fileUrl);
    await page2.waitForURL(targetOrigin + '/#home', { timeout: 12000 });
    await page2.locator('#home-hero-title').waitFor({ state: 'visible' });

    for (const p of [page, page2]) {
      const csp = await p.evaluate(() => window.__cspViolations || []);
      assert.deepEqual(csp, []);
    }
    assert.deepEqual(errors, [], 'file 重连流程无外部/18766/旧端口请求或脚本错误');
  } catch (error) {
    failure = error;
  } finally {
    await context.close().catch(() => {});
    if (server) await server.stop();
  }
  if (failure) throw failure;
});

checkGroup('14', '性能冒烟：大厅可交互耗时、提交到反馈渲染耗时、自习加载与静态遍历', 120000, async () => {
  await runInstance({ label: 's14-perf' }, async ({ page, base, dbPath, server }) => {
    const t0 = Date.now();
    await page.goto(base + '#home', { waitUntil: 'domcontentloaded' });
    await page.locator('#hero-start-btn').waitFor({ state: 'visible' });
    await page.waitForFunction(() => document.querySelectorAll('.pack-checkbox').length === 5, null, { timeout: 10000 });
    const interactiveMs = Date.now() - t0;
    assert.ok(interactiveMs < 5000, `大厅可交互 ${interactiveMs}ms < 5000ms`);

    await startFreeViaUi(page, base, { packIds: ['world_flag'], count: 5, assist: 'standard' });
    const fbTimes = [];
    for (let i = 0; i < 5; i += 1) {
      if (await page.locator('#result-outcome-title').count()) break;
      await waitPhase(page, 'question');
      const info = dbQuery(dbPath, 'answer');
      await selectAnswer(page, info, 'correct');
      const t1 = Date.now();
      await page.locator('#submit-answer-btn').click();
      await page.locator('[data-feedback="true"]').waitFor({ state: 'visible', timeout: 10000 });
      const fbMs = Date.now() - t1;
      fbTimes.push(fbMs);
      assert.ok(fbMs < 1500, `第 ${i + 1} 题提交到反馈渲染 ${fbMs}ms < 1500ms`);
      await nextUi(page);
    }

    const ts = Date.now();
    await page.goto(base + 'study.html');
    await page.waitForFunction(() => {
      const pg = document.querySelector('#page');
      return Boolean(pg && !pg.textContent.includes('正在读取本地试卷'));
    }, null, { timeout: 10000 });
    const studyMs = Date.now() - ts;
    assert.ok(studyMs < 5000, `自习页加载 ${studyMs}ms < 5000ms`);

    const fbSorted = fbTimes.slice().sort((a, b) => a - b);
    const medianFb = fbSorted.length ? fbSorted[Math.floor(fbSorted.length / 2)] : 0;
    const perf = { interactiveMs, feedbackTimesMs: fbTimes, feedbackMedianMs: medianFb, studyMs, port: server.port };
    scenarioStats.push(perf);
    console.log('PERF_RESULT ' + JSON.stringify(perf));
  });
});

checkGroup('15', '中断保护：过期心跳提交不判分不吞答案不播答错音、迟到暂停在最后心跳冻结、恢复后重新提交才结算', 180000, async () => {
  // 心跳请求在客户端被假应答：前端毫无察觉，服务端收不到心跳（等价于休眠/断网）。
  const fakePings = async (page) => {
    const handler = async (route) => {
      let action = '';
      try { action = JSON.parse(route.request().postData() || '{}').action || ''; } catch {}
      if (action === 'duel_ping') {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ ok: true, serverNowMs: Date.now() }),
        });
        return;
      }
      await route.continue();
    };
    await page.route('**/api', handler);
    return handler;
  };
  const countOscillators = () => {
    window.__oscCount = 0;
    const Ctor = window.AudioContext || window.webkitAudioContext;
    if (!Ctor || !Ctor.prototype.createOscillator) return;
    const original = Ctor.prototype.createOscillator;
    Ctor.prototype.createOscillator = function createOscillatorCounted() {
      window.__oscCount += 1;
      return original.call(this);
    };
  };
  const isText = (info) => info.type === '填空' || info.type === '简答';
  const expectedDraft = (info) => (isText(info) ? info.text : info.uiValues.join(''));
  const assertLocalKept = async (page, info) => {
    if (isText(info)) {
      assert.equal(await page.locator('#battle-answer-input').inputValue(), info.text, '文本答案未被旧草稿覆盖');
      return;
    }
    for (const v of info.uiValues) {
      assert.equal(
        await page.locator(`.option-btn[data-value=${JSON.stringify(String(v))}]`).getAttribute('aria-pressed'),
        'true',
        '本地选择未被旧草稿覆盖: ' + v,
      );
    }
  };

  await runInstance({ label: 's15-recovered-submit', initScript: countOscillators }, async ({ page, base, dbPath }) => {
    await startFreeViaUi(page, base, {
      packIds: ['world_flag'], count: 5, assist: 'relaxed', difficulty: 'easy', opponentMode: 'standard',
    });
    const info = dbQuery(dbPath, 'answer');
    const bid = info.id;
    const handler = await fakePings(page);
    const draftWait = page.waitForResponse(
      (r) => r.url().endsWith('/api') && String(r.request().postData() || '').includes('duel_draft'),
      { timeout: 8000 },
    );
    await selectAnswer(page, info, 'correct');
    await draftWait;
    const drafted = dbQuery(dbPath, 'answer', bid);
    assert.equal(drafted.draft, expectedDraft(info), '草稿已落库');
    await sleep(9500); // 超过 8 秒心跳窗口，服务端应判定中断

    const before = dbQuery(dbPath, 'answer', bid);
    const oscBefore = await page.evaluate(() => window.__oscCount || 0);
    await page.evaluate(() => window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' }));
    await page.locator('#submit-answer-btn').click();
    await page.locator('#paused-banner').waitFor({ state: 'visible', timeout: 8000 });
    await page.waitForFunction(() => {
      const r = document.querySelector('#paused-banner').getBoundingClientRect();
      return r.top >= 0 && r.bottom <= window.innerHeight;
    }, null, { timeout: 6000 }).catch(() => {});
    const bannerBox = await page.locator('#paused-banner').evaluate((el) => {
      const r = el.getBoundingClientRect();
      return { top: Math.round(r.top), bottom: Math.round(r.bottom), vh: window.innerHeight };
    });
    assert.ok(bannerBox.top >= 0 && bannerBox.bottom <= bannerBox.vh, '暂停横幅自动滚入视野，玩家能直接看到「继续作答」: ' + JSON.stringify(bannerBox));
    const toast = (await page.locator('#toast-region').textContent()) || '';
    assert.ok(toast.includes('尚未生效'), '明确提示本次答案未生效: ' + toast);
    assert.equal(await page.locator('[data-feedback="true"]').count(), 0, '没有进入判分反馈');
    const paused = dbQuery(dbPath, 'answer', bid);
    assert.equal(paused.paused, true);
    assert.equal(paused.historyLen, before.historyLen, '本次提交未结算');
    assert.equal(paused.playerHp, before.playerHp);
    assert.equal(paused.bossHp, before.bossHp);
    const frozen = paused.pausedAtMs - paused.openedMs;
    assert.ok(frozen >= 0 && frozen < 8000, `在最后心跳时刻冻结: ${frozen}`);
    assert.equal(await page.evaluate(() => window.__oscCount || 0), oscBefore, '不播答错音或任何结算音效');
    await assertLocalKept(page, info);

    await page.unroute('**/api', handler);
    const flushWait = page.waitForResponse(
      (r) => r.url().endsWith('/api') && String(r.request().postData() || '').includes('duel_draft'),
      { timeout: 8000 },
    );
    await page.locator('#resume-battle-btn').click();
    await page.locator('#paused-banner').waitFor({ state: 'detached', timeout: 8000 });
    await flushWait;
    const resumed = dbQuery(dbPath, 'answer', bid);
    assert.equal(resumed.paused, false);
    assert.equal(resumed.draft, expectedDraft(info), '恢复后本地作答已同步为服务端草稿');
    await assertLocalKept(page, info);

    await page.locator('#submit-answer-btn').click();
    await waitPhase(page, 'feedback');
    const settled = dbQuery(dbPath, 'answer', bid);
    assert.equal(settled.historyLen, before.historyLen + 1, '恢复后重新提交才结算');
  });

  await runInstance({ label: 's15-late-pause' }, async ({ page, base, dbPath, post: api }) => {
    await startFreeViaUi(page, base, {
      packIds: ['world_flag'], count: 5, assist: 'relaxed', difficulty: 'easy', opponentMode: 'standard',
    });
    const info = dbQuery(dbPath, 'answer');
    const bid = info.id;
    const handler = await fakePings(page);
    await sleep(9500);
    const before = dbQuery(dbPath, 'answer', bid);
    await page.evaluate(() => window.dispatchEvent(new Event('pagehide')));
    await page.locator('#paused-banner').waitFor({ state: 'visible', timeout: 8000 });
    const paused = dbQuery(dbPath, 'answer', bid);
    assert.equal(paused.paused, true);
    const frozen = paused.pausedAtMs - paused.openedMs;
    assert.ok(frozen >= 0 && frozen < 8000, `迟到暂停在最后心跳时刻冻结: ${frozen}`);
    const banner = (await page.locator('#paused-banner').textContent()) || '';
    assert.ok(banner.includes('中断') && banner.includes('请求迟到'), '暂停原因说明迟到请求: ' + banner);
    assert.equal(paused.historyLen, before.historyLen);
    assert.equal(paused.playerHp, before.playerHp);
    assert.equal(paused.bossHp, before.bossHp);

    await page.unroute('**/api', handler);
    await page.locator('#resume-battle-btn').click();
    await page.locator('#paused-banner').waitFor({ state: 'detached', timeout: 8000 });
    const resumed = (await api('duel_load', { id: bid })).body.battle;
    assert.equal(resumed.paused, false);
    assert.ok(resumed.roundState.elapsedMs < 8000, `恢复后未把休眠时间算进已用时: ${resumed.roundState.elapsedMs}`);
    assert.ok(resumed.roundState.remainingMs > 0);
    await selectAnswer(page, info, 'correct');
    await page.locator('#submit-answer-btn').click();
    await waitPhase(page, 'feedback');
    const settled = (await api('duel_load', { id: bid })).body.battle;
    assert.equal(settled.history.length, before.historyLen + 1);
    assert.equal(settled.feedback.timedOut, false, '未因休眠被判超时');
    assert.equal(settled.feedback.playerScore, settled.feedback.points);
  });
});
