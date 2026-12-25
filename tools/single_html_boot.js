/* 单文件版引导与桥接脚本模板。
 * 由 tools/build_single_html.py 替换 '@...@' 占位符后内联进 HTML。
 * 注意：本文件内容不得包含结束 script 标签字面量或 HTML 注释起始符。
 */
(() => {
  const NONCE = '@NONCE@';
  const PY_DATA = '@PY_DATA@';
  const MODULES_GZ = '@MODULES_GZ@';
  const STUDY_HTML = '@STUDY_HTML@';
  const PACK_ASSETS = '@PACK_ASSETS@';
  const BUILD_INFO = '@BUILD_INFO@';
  const PY_MIME = '@PY_MIME@';
  const PY_FILES = Object.create(null);

  window.__packAsset = (src) => {
    const key = String(src || '').replace(/^\.\//, '').replace(/^\/+/, '');
    return PACK_ASSETS[key] || src;
  };

  const nativeFetch = window.fetch.bind(window);
  let pyodide = null;
  let FS = null;
  let rt = null;
  let bridgeError = null;
  let storageOk = true;
  window.__packStorageWarning = '';

  function setBanner(text, warn) {
    const el = document.getElementById('global-banner');
    if (el) { el.textContent = text; el.hidden = false; }
    const card = document.querySelector('#route-home .loading-card p:last-of-type');
    if (card && !warn) card.textContent = text;
  }

  function warnStorage(message) {
    storageOk = false;
    window.__packStorageWarning = String(message || '存档持久化不可用');
    setBanner('提示：浏览器存档持久化不可用，本次可正常游玩；请刷新前在「设置 → 导出存档 JSON」备份进度。', true);
  }

  function b64ToBytes(b64) {
    const bin = atob(b64);
    const len = bin.length;
    const bytes = new Uint8Array(len);
    for (let i = 0; i < len; i++) bytes[i] = bin.charCodeAt(i);
    return bytes;
  }

  function bytesToB64(bytes) {
    const chunk = 0x8000;
    let out = '';
    for (let i = 0; i < bytes.length; i += chunk) {
      out += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
    }
    return btoa(out);
  }

  async function gunzip(bytes) {
    const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'));
    return new Uint8Array(await new Response(stream).arrayBuffer());
  }

  function loadClassic(bytes) {
    return new Promise((resolve, reject) => {
      const url = URL.createObjectURL(new Blob([bytes], { type: 'text/javascript' }));
      const s = document.createElement('script');
      s.src = url;
      s.nonce = NONCE;
      s.onload = () => resolve();
      s.onerror = () => reject(new Error('内置脚本加载失败'));
      document.head.appendChild(s);
    });
  }

  // 所有 Python 调用与整段 AI 重放共用一个串行队列，避免重放间隙别的请求改库导致结果漂移。
  let pyQueue = Promise.resolve();
  function enqueue(fn) {
    const run = pyQueue.then(fn, fn);
    pyQueue = run.then(() => undefined, () => undefined);
    return run;
  }

  let syncChain = Promise.resolve();
  function syncOnce() {
    return new Promise((resolve, reject) => {
      FS.syncfs(false, (err) => (err ? reject(err) : resolve()));
    });
  }
  function syncPersist() {
    if (!FS || !storageOk) return Promise.resolve();
    const next = syncChain.then(() => syncOnce());
    syncChain = next.catch((err) => {
      console.warn('[pack] IndexedDB 写入失败', err);
      warnStorage(err);
    });
    return next.then(() => undefined, () => undefined);
  }

  function jsonResponse(obj, status) {
    return new Response(JSON.stringify(obj), {
      status: status || 200,
      headers: { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' },
    });
  }

  function abortReason(signal) {
    return (signal && signal.reason) || new DOMException('Aborted', 'AbortError');
  }

  function withSignal(promise, signal) {
    if (!signal) return promise;
    return new Promise((resolve, reject) => {
      if (signal.aborted) { reject(abortReason(signal)); return; }
      const onAbort = () => reject(abortReason(signal));
      signal.addEventListener('abort', onAbort, { once: true });
      promise.then(
        (v) => { signal.removeEventListener('abort', onAbort); resolve(v); },
        (e) => { signal.removeEventListener('abort', onAbort); reject(e); }
      );
    });
  }

  async function readBodyText(input, init) {
    if (init && init.body !== undefined && init.body !== null) {
      if (typeof init.body === 'string') return init.body;
      if (init.body && typeof init.body.text === "function" && typeof init.body.arrayBuffer === "function") return await init.body.text();
      return String(init.body);
    }
    if (input && typeof input.text === 'function') return await input.text();
    return '{}';
  }

  // AI 域名解析：Pyodide 内 socket.getaddrinfo 返回伪造 IP，因此由浏览器 DoH 查询真实 A/AAAA，
  // 解析结果回传 Python ai_bridge._check_ip 逐条过网段规则后才允许发 chat 请求。
  async function doResolve(req) {
    const host = String(req.host || '');
    if (host === 'localhost') return { ok: true, ips: ['127.0.0.1', '::1'] };
    const ips = [];
    for (const type of ['A', 'AAAA']) {
      try {
        const ctrl = new AbortController();
        const timer = setTimeout(() => ctrl.abort(), 8000);
        let res;
        try {
          res = await nativeFetch('https://dns.google/resolve?name=' + encodeURIComponent(host) + '&type=' + type, {
            method: 'GET',
            headers: { Accept: 'application/dns-json' },
            credentials: 'omit',
            redirect: 'error',
            signal: ctrl.signal,
          });
        } finally {
          clearTimeout(timer);
        }
        if (!res.ok) continue;
        const data = await res.json();
        const want = type === 'A' ? 1 : 28;
        for (const item of (Array.isArray(data.Answer) ? data.Answer : [])) {
          if (item && item.type === want && typeof item.data === 'string') ips.push(item.data);
        }
      } catch (e) {
        // 单个记录类型查询失败不影响另一种类型。
      }
    }
    return ips.length ? { ok: true, ips } : { ok: false };
  }

  async function doChat(req) {
    const timeoutMs = Math.max(1000, Number(req.timeoutSec || 30) * 1000);
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(new DOMException('timeout', 'TimeoutError')), timeoutMs);
    try {
      const res = await nativeFetch(req.endpoint, {
        method: 'POST',
        headers: req.headers || {},
        body: JSON.stringify(req.payload),
        redirect: 'manual',
        credentials: 'omit',
        signal: ctrl.signal,
      });
      if (res.type === 'opaqueredirect' || (res.status >= 300 && res.status < 400)) {
        return { ok: false, kind: 'http', status: res.status || 302 };
      }
      if (!res.ok) return { ok: false, kind: 'http', status: res.status };
      const text = await res.text();
      return { ok: true, body: text };
    } catch (err) {
      if (ctrl.signal.aborted) return { ok: false, kind: 'timeout' };
      return { ok: false, kind: 'network' };
    } finally {
      clearTimeout(timer);
    }
  }

  async function runApiInner(bodyText, signal) {
    if (!rt) return jsonResponse({ error: '游戏引擎正在启动，请稍候再试' }, 503);
    if (signal && signal.aborted) throw abortReason(signal);
    let cmd = null;
    try { cmd = JSON.parse(bodyText || '{}'); } catch (e) { cmd = null; }
    const isAi = Boolean(cmd && typeof cmd === 'object' && (
      cmd.action === 'ai_test' ||
      cmd.action === 'duel_ai_explain' ||
      (cmd.action === 'duel_start' && cmd.opponentMode === 'ai')
    ));
    if (!isAi) {
      const out = JSON.parse(String(rt.api(bodyText)));
      if (out.dirty) await syncPersist();
      return jsonResponse(out.body, out.status);
    }
    const nowMs = Date.now();
    const seed = (window.crypto && crypto.getRandomValues)
      ? crypto.getRandomValues(new Uint32Array(1))[0]
      : Math.floor(Math.random() * 4294967296);
    const outcomes = {};
    for (let pass = 0; pass < 8; pass++) {
      if (signal && signal.aborted) throw abortReason(signal);
      const raw = pass === 0
        ? rt.request(bodyText, nowMs, seed)
        : rt.resume(bodyText, nowMs, seed, JSON.stringify(outcomes));
      const msg = JSON.parse(String(raw));
      if (msg.status === 'done') {
        if (msg.dirty) await syncPersist();
        return jsonResponse(msg.result, msg.httpStatus || 200);
      }
      if (msg.status === 'pending' && msg.request) {
        const req = msg.request;
        if (req.kind === 'resolve') outcomes.resolve = await doResolve(req);
        else if (req.kind === 'chat') outcomes.chat = await doChat(req);
        else return jsonResponse({ error: '未知的 AI 子请求类型' }, 500);
        continue;
      }
      return jsonResponse({ error: 'AI 运行状态异常，请重试' }, 500);
    }
    return jsonResponse({ error: 'AI 请求步骤超出预期，请重试' }, 504);
  }

  async function runDocxInner(input, init) {
    if (!rt) return jsonResponse({ error: '游戏引擎正在启动，请稍候再试' }, 503);
    const body = init && init.body !== undefined ? init.body : input;
    if (!body || typeof body.arrayBuffer !== "function") return jsonResponse({ error: '请选择要导入的 Word 文件' }, 400);
    const bytes = new Uint8Array(await body.arrayBuffer());
    const out = JSON.parse(String(rt.docx(bytesToB64(bytes))));
    if (out.dirty) await syncPersist();
    return jsonResponse(out.body, out.status);
  }

  async function bridgeFetch(input, init) {
    const options = init || {};
    const signal = options.signal || (input && input.signal);
    const rawUrl = typeof input === 'string'
      ? input
      : (input instanceof URL ? input.href : (input && input.url) || String(input));

    // Pyodide 运行时资源：按文件名从内存中返回，绝不发真实网络请求。
    const lastSeg = rawUrl.split('#')[0].split('?')[0].split('/').pop();
    if (PY_FILES[lastSeg]) {
      return new Response(PY_FILES[lastSeg], {
        status: 200,
        headers: {
          'Content-Type': PY_MIME[lastSeg] || 'application/octet-stream',
          'Content-Length': String(PY_FILES[lastSeg].length),
        },
      });
    }

    let parsed = null;
    try { parsed = new URL(rawUrl, window.location.href); } catch (e) { parsed = null; }

    // 单文件版绝不连接本机 CMD 游戏端口或原助手端口。
    if (parsed && (parsed.hostname === '127.0.0.1' || parsed.hostname === 'localhost') &&
        (parsed.port === '18768' || parsed.port === '18766')) {
      return jsonResponse({ error: '单文件版不连接本机服务端口' }, 503);
    }

    const method = String(options.method || (input && input.method) || 'GET').toUpperCase();
    // Windows 上 file:// 页面中 '/api' 会被解析成 file:///C:/api（pathname 为 /C:/api），两种都要识别。
    const isFileUrl = Boolean(parsed && parsed.protocol === 'file:');
    const cleanRaw = rawUrl.split('#')[0].split('?')[0];
    const pathname = parsed ? parsed.pathname.replace(/\/$/, '') : '';
    const isPath = (target) => isFileUrl && (
      cleanRaw === target ||
      pathname === target ||
      new RegExp('^/[A-Za-z]:' + target + '$').test(pathname)
    );
    if (isPath('/api') && method === 'POST') {
      const bodyText = await readBodyText(input, options);
      return withSignal(enqueue(() => runApiInner(bodyText, signal)), signal);
    }
    if (isPath('/api/docx') && method === 'POST') {
      return withSignal(enqueue(() => runDocxInner(input, options)), signal);
    }
    if (isFileUrl && (isPath('/wiki-pdf') || isPath('/review-pdf'))) {
      return jsonResponse({ error: '单文件版未内置知识库原件 PDF' }, 404);
    }
    if (isFileUrl) {
      // 单文件版不读取任何外部本地文件；未识别的本地请求一律由桥内返回，避免触发原生 file fetch 报错。
      return jsonResponse({ error: '单文件版资源已内嵌，外部文件请求不可用' }, 404);
    }
    return nativeFetch(input, init);
  }

  window.fetch = bridgeFetch;

  window.__packMountStudy = (target, force) => {
    let iframe = (target && target.nodeType === 1) ? target : document.querySelector('#study-frame');
    if (!iframe) return null;
    if (iframe.__packMounted && !force) return iframe;
    // document.open 会复用原 Window（const 绑定与监听器残留）；重载时换新 iframe 节点保证全新 Realm。
    if (force || iframe.__packUsedOnce) {
      const clone = iframe.cloneNode(false);
      clone.removeAttribute('src');
      clone.removeAttribute('data-src');
      clone.__packMounted = false;
      iframe.parentNode.replaceChild(clone, iframe);
      iframe = clone;
    }
    iframe.removeAttribute('src');
    iframe.__packMounted = true;
    iframe.__packUsedOnce = true;
    const w = iframe.contentWindow;
    try { w.fetch = bridgeFetch; } catch (e) {}
    const doc = iframe.contentDocument || w.document;
    doc.open();
    doc.write(STUDY_HTML);
    doc.close();
    try {
      w.fetch = bridgeFetch;
      w.history.replaceState(null, '', '#home');
    } catch (e) {}
    doc.querySelectorAll('[data-pack-back]').forEach((a) => {
      a.addEventListener('click', (ev) => {
        ev.preventDefault();
        if (window.location.hash !== '#home') window.location.hash = '#home';
        else window.dispatchEvent(new HashChangeEvent('hashchange'));
      });
    });
    return iframe;
  };

  window.addEventListener('pagehide', () => { syncPersist(); });
  document.addEventListener('visibilitychange', () => { if (document.hidden) syncPersist(); });

  window.__packDebug = {
    get pyodide() { return pyodide; },
    get FS() { return FS; },
    get rt() { return rt; },
    bridgeFetch,
    syncPersist,
    enqueue,
    buildInfo: BUILD_INFO,
  };

  window.__packReady = (async () => {
    try {
      const t0 = performance.now();
      setBanner('正在解压内置 Python 引擎与题库资源（单文件约 10 MB，请稍候）…');
      await Promise.all(Object.entries(PY_DATA).map(async ([name, gz]) => {
        PY_FILES[name] = await gunzip(b64ToBytes(gz));
      }));

      setBanner('正在启动内置 Python 3.12 与 SQLite…');
      await loadClassic(PY_FILES['pyodide.asm.js']);
      await loadClassic(PY_FILES['pyodide.js']);
      pyodide = await loadPyodide({ indexURL: 'https://pyodide.invalid/' });
      await pyodide.loadPackage(['sqlite3']);
      FS = pyodide.FS;

      setBanner('正在挂载本地存档（IndexedDB）…');
      try { FS.mkdir('/home/pyodide/data'); } catch (e) {}
      try {
        FS.mount(FS.filesystems.IDBFS, {}, '/home/pyodide/data');
        await new Promise((resolve, reject) => FS.syncfs(true, (e) => (e ? reject(e) : resolve())));
      } catch (err) {
        console.warn('[pack] IndexedDB 挂载/读取失败，退化为内存存档', err);
        warnStorage(err && err.message ? err.message : String(err));
      }

      setBanner('正在载入题库与判分模块…');
      for (const [name, gz] of Object.entries(MODULES_GZ)) {
        FS.writeFile('/home/pyodide/' + name, await gunzip(b64ToBytes(gz)));
      }
      rt = pyodide.runPython("import sys\nif '/home/pyodide' not in sys.path:\n    sys.path.insert(0, '/home/pyodide')\nimport web_runtime\nweb_runtime");
      const boot = JSON.parse(String(rt.boot(BUILD_INFO.version)));
      if (!boot.ok) throw new Error(boot.error || '游戏引擎自检未通过');
      await syncPersist();
      const banner = document.getElementById('global-banner');
      if (banner && !window.__packStorageWarning) { banner.hidden = true; banner.textContent = ''; }
      window.__packBootInfo = Object.assign({}, boot, { bootMs: Math.round(performance.now() - t0), storageOk });
      return window.__packBootInfo;
    } catch (err) {
      console.error('[pack] boot failed', err);
      bridgeError = String((err && err.message) || err);
      setBanner('单文件引擎启动失败：' + bridgeError, true);
      throw new Error('单文件引擎启动失败：' + bridgeError + '。请使用新版 Chrome 或 Edge 浏览器打开。');
    }
  })();
})();
