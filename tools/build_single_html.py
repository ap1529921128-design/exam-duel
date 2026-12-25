"""把《粉衣少女挑战做题王》打包成一个可直接双击打开的单文件 HTML。

原理：
* 内嵌 Pyodide 0.26.4（CPython 3.12 + SQLite）与全部 Python 题库/判分模块，
  在浏览器内直接运行与 server.py 完全相同的 Store / api_result 逻辑；
* 内嵌大厅页、自习页、样式与全部图片/旗帜资源，不请求本机 Python 服务；
* 存档写入挂载在 IndexedDB（IDBFS）上的 /home/pyodide/data，跨刷新保留；
* 不内嵌任何个人 wiki、原助手数据库或上级工作区路径。

用法：
  py -3.12 -B -X utf8 tools/build_single_html.py
  py -3.12 -B -X utf8 tools/build_single_html.py --pyodide-dir <目录> --out <输出.html>
  py -3.12 -B -X utf8 tools/build_single_html.py --download   # 缺文件时从官方 CDN 拉取并校验
"""

import argparse
import base64
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sys
import urllib.request


ROOT = Path(__file__).resolve().parent.parent
PYODIDE_VERSION = '0.26.4'
PYODIDE_CDN = f'https://cdn.jsdelivr.net/npm/pyodide@{PYODIDE_VERSION}/'
BUILD_VERSION = '1.0.0'

# 文件名 -> (字节数, sha256, 浏览器 MIME)
PYODIDE_FILES = {
    'pyodide.js': (
        14761,
        'c0069107621d5b942a659e737a12e774cc0451feaa2256f475d72e071d844ec7',
        'text/javascript',
    ),
    'pyodide.asm.js': (
        1229099,
        '919560652ed3dad3707cb3a394785da1e046fb13dc0defa162058ff230cb7eed',
        'text/javascript',
    ),
    'pyodide.asm.wasm': (
        10088051,
        'b7e66a19427a55010ac3367c1b6c64b893f9826f783412945fdf0c3337f3bc94',
        'application/wasm',
    ),
    'python_stdlib.zip': (
        2341872,
        '72894522b791858b9d613ac786b951d8b5094035dcf376313ea24a466810f336',
        'application/zip',
    ),
    'pyodide-lock.json': (
        106335,
        'cd50b49de944c579045e122fe8628b31f9ce446379f032f36c05e273d38766e0',
        'application/json',
    ),
    'sqlite3-1.0.0.zip': (
        1454039,
        'e05c4defc15eac256607c87c3533af267fc072f3a1749a4f6b8bfe074e1be7f6',
        'application/zip',
    ),
}

PY_MODULES = [
    'bank.py',
    'engine.py',
    'duel.py',
    'question_packs.py',
    'explain.py',
    'word_paper.py',
    'duel_service.py',
    'ai_bridge.py',
    'wiki_builder.py',
    'server.py',
    'web_runtime.py',
]

ASSET_MIMES = {
    '.webp': 'image/webp',
    '.png': 'image/png',
    '.svg': 'image/svg+xml',
    '.jpg': 'image/jpeg',
    '.ico': 'image/x-icon',
}


def replace_exact(text, old, new, count=1, label=''):
    actual = text.count(old)
    if actual != count:
        raise RuntimeError(f'锚点命中次数不符 [{label or old[:40]}]：期望 {count}，实际 {actual}')
    return text.replace(old, new)


def js_safe_json(value):
    return json.dumps(value, ensure_ascii=False).replace('</', '<\\/').replace('<!--', '<\\!--')


def assert_inline_safe(code, label):
    low = code.lower()
    if '</script' in low or '<!--' in code:
        raise RuntimeError(f'{label} 含有破坏内联 script 的片段（script 结束标签或 HTML 注释起始符）')


def gz_b64(data):
    return base64.b64encode(gzip.compress(data, compresslevel=6, mtime=0)).decode('ascii')


def fetch_pyodide_file(name, dest, allow_download):
    def ok(path):
        if not path.is_file():
            return False
        raw = path.read_bytes()
        expected_size, expected_sha, _ = PYODIDE_FILES[name]
        return len(raw) == expected_size and hashlib.sha256(raw).hexdigest() == expected_sha

    if ok(dest):
        return
    if not allow_download:
        raise RuntimeError(
            f'缺少或校验失败：{dest}\n'
            f'请用 --pyodide-dir 指定含 Pyodide {PYODIDE_VERSION} 六个文件的目录，或加 --download 自动下载。'
        )
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = PYODIDE_CDN + name
    print(f'[build] 下载 {url} ...')
    with urllib.request.urlopen(url, timeout=90) as resp:
        data = resp.read()
    expected_size, expected_sha, _ = PYODIDE_FILES[name]
    if len(data) != expected_size or hashlib.sha256(data).hexdigest() != expected_sha:
        raise RuntimeError(f'{name} 下载后哈希/大小不符，已中止打包')
    tmp = dest.with_suffix(dest.suffix + '.part')
    tmp.write_bytes(data)
    os.replace(tmp, dest)


def build_duel_js(raw):
    code = replace_exact(
        raw,
        'function ensureStudyIframe() {\n'
        '  const iframe = $(\'#study-frame\');\n'
        "  if (!iframe || state.studyIframeInit || location.protocol === 'file:') return;\n"
        '  state.studyIframeInit = true;\n'
        "  iframe.src = iframe.dataset.src || '/study.html';\n"
        '}',
        'function ensureStudyIframe() {\n'
        '  const iframe = $(\'#study-frame\');\n'
        '  if (!iframe || state.studyIframeInit) return;\n'
        '  state.studyIframeInit = true;\n'
        '  window.__packMountStudy(iframe);\n'
        '}',
        1,
        'ensureStudyIframe',
    )
    # 剩余 5 处都是「file:// 直开时禁用交互/跳转」守卫；单文件版在 file:// 下正常启用全部功能。
    code = replace_exact(code, "location.protocol === 'file:'", 'false', 5, 'file: guards')
    code = replace_exact(
        code,
        "$('#study-frame').src = '/study.html#home';",
        'window.__packMountStudy(null, true);',
        1,
        'study reset',
    )
    code = replace_exact(
        code,
        "h('img', { src, alt, class: `portrait-img ${posClass || ''}` }),",
        "h('img', { src: window.__packAsset(src), alt, class: `portrait-img ${posClass || ''}` }),",
        1,
        'portrait src',
    )
    code = replace_exact(
        code,
        'src: `assets/flags/${q.flag}.svg`',
        'src: window.__packAsset(`assets/flags/${q.flag}.svg`)',
        1,
        'flag src',
    )
    code = replace_exact(
        code,
        '无法连接本机游戏服务，请确认「启动游戏.cmd」正在运行',
        '游戏引擎暂时无响应，请刷新页面重试',
    )
    code = replace_exact(
        code,
        '读取本机数据失败：${error.message}（请确认已通过「启动游戏.cmd」启动服务）',
        '读取游戏数据失败：${error.message}（请刷新页面重试）',
    )
    code = replace_exact(
        code,
        '请先双击游戏文件夹中的「启动游戏.cmd」，保持本机服务运行后再刷新本页。',
        '请刷新页面重试；若仍失败，请换用新版 Chrome 或 Edge。',
    )
    code = replace_exact(
        code,
        '暂未检测到本机服务。请确认已双击「启动游戏.cmd」，然后点击「重新连接」（页面每 2.5 秒也会自动检测）。',
        '游戏引擎尚未就绪，请刷新页面重试。',
    )
    code = replace_exact(
        code,
        "h('strong', { text: '请先双击游戏文件夹中的「启动游戏.cmd」' }),",
        "h('strong', { text: '单文件引擎正在启动' }),",
    )
    code = replace_exact(
        code,
        "        state.legacyAvailable ? h('button', { type: 'button', class: 'btn btn-ghost', 'data-action': 'legacy-import', text: '只读同步原小助手试卷' }) : null,\n",
        '',
    )
    code = replace_exact(
        code,
        "text: state.legacyAvailable ? `本机原库：${state.legacyLabel}` : (state.legacyLabel || '未启用原助手同步，可在自习教室直接导入试卷。'),",
        "text: '单文件版不读取原助手个人库；可在自习教室直接导入试卷。',",
    )
    start_anchor = '  const syncPanel = h(\n'
    end_anchor = '  const savePanel = h(\n'
    if code.count(start_anchor) != 1 or code.count(end_anchor) != 1:
        raise RuntimeError('settings syncPanel / savePanel 锚点不唯一')
    i = code.index(start_anchor)
    j = code.index(end_anchor)
    sync_panel = (
        '  const syncPanel = h(\n'
        "    'section',\n"
        "    { class: 'panel stack' },\n"
        "    h('h2', { text: '知识库与试卷导入' }),\n"
        "    h('p', { class: 'small-text', text: '单文件版不读取本机原助手个人库或工作区知识库，存档独立保存在本机浏览器中。' }),\n"
        "    h('p', { class: 'small-text', text: '想导入新知识或新试卷？进入「自习教室 → 导入资料」即可导入文本、JSON、CSV、TSV 或 Word（.docx）试卷并加入对战范围。' }),\n"
        "    h('div', { class: 'btn-row' },\n"
        "      h('a', { href: '#study', class: 'btn btn-ghost', text: '打开自习教室导入新卷' })),\n"
        '  );\n\n'
    )
    code = code[:i] + sync_panel + code[j:]
    code = replace_exact(
        code,
        'if (false) initFileMode();\nelse initHttpMode();',
        'window.__packReady.then(\n'
        '  () => initHttpMode(),\n'
        "  (err) => { console.error(err); renderHomeError(String((err && err.message) || err || '单文件引擎加载失败')); },\n"
        ');',
        1,
        'boot entry',
    )
    assert_inline_safe(code, 'duel.js')
    return code


def build_app_js(raw):
    code = replace_exact(raw, "location.protocol === 'file:'", 'false', 1, 'app file guard')
    code = replace_exact(
        code,
        '本机连接中断，请双击桌面的“考前复习突击小助手”，再回到此页重试。',
        '页面连接中断，请刷新后重试。',
    )
    code = replace_exact(
        code,
        '请先双击游戏文件夹中的“启动游戏.cmd”启动本机服务，再点击“重新连接”。',
        '页面引擎连接中断，请刷新页面后重试。',
    )
    assert_inline_safe(code, 'app.js')
    return code


def build_wiki_js(raw):
    code = replace_exact(
        raw,
        '      <button type="button" class="simple" id="wiki-new" aria-expanded="false" aria-controls="wiki-create">新建 Wiki</button>',
        '      <button type="button" class="simple" id="wiki-new" aria-expanded="false" aria-controls="wiki-create" hidden>新建 Wiki</button>\n'
        '      <p class="note">单文件版不读取本机文件夹建库；可直接在「导入资料」导入试卷或文本。需要接入本地 Wiki 文件夹建库时，请使用「启动游戏.cmd」服务端版。</p>',
        1,
        'wiki-new',
    )
    code = replace_exact(
        code,
        '  function showLibraries(rows, preferred) {\n    setLibraryOptions(rows);',
        '  function showLibraries(rows, preferred) {\n'
        '    if (!rows.length) {\n'
        '      setLibraryOptions(rows);\n'
        "      library.innerHTML = option('', '尚未接入知识库');\n"
        "      files.innerHTML = option('', '尚未接入知识库');\n"
        '      query.disabled = true;\n'
        "      $('#wiki-search button').disabled = true;\n"
        "      status(result, '单文件版未内置知识库；可在「导入资料」直接导入试卷或文本。');\n"
        '      return Promise.resolve();\n'
        '    }\n'
        '    setLibraryOptions(rows);',
        1,
        'showLibraries',
    )
    assert_inline_safe(code, 'wiki.js')
    return code


def build_study_html(web_dir, nonce, assets):
    html = (web_dir / 'study.html').read_text(encoding='utf-8')
    css = (web_dir / 'style.css').read_text(encoding='utf-8')
    if '</style' in css.lower():
        raise RuntimeError('style.css 含有 </style')
    html = replace_exact(html, '<link rel="stylesheet" href="./style.css">', '<style>\n' + css + '\n</style>')
    html = replace_exact(
        html,
        '<link rel="icon" href="./assets/icon.svg" type="image/svg+xml">',
        f'<link rel="icon" href="{assets["assets/icon.svg"]}" type="image/svg+xml">',
    )
    for name in ('wiki.js', 'explain.js', 'app.js'):
        html = replace_exact(html, f'  <script src="./{name}" defer></script>\n', '')
    html = replace_exact(
        html,
        '<a class="study-back" href="./index.html#home" target="_top">← 返回对战大厅</a>',
        '<a class="study-back" href="#home" data-pack-back="1">← 返回对战大厅</a>',
    )
    wiki_js = build_wiki_js((web_dir / 'wiki.js').read_text(encoding='utf-8'))
    explain_raw = (web_dir / 'explain.js').read_text(encoding='utf-8')
    assert_inline_safe(explain_raw, 'explain.js')
    app_js = build_app_js((web_dir / 'app.js').read_text(encoding='utf-8'))
    scripts = (
        f'  <script nonce="{nonce}">\n{wiki_js}\n</script>\n'
        f'  <script nonce="{nonce}">\n{explain_raw}\n</script>\n'
        f'  <script nonce="{nonce}">\n{app_js}\n</script>\n'
    )
    html = replace_exact(html, '</body>', scripts + '</body>')
    return html


def build_index_html(web_dir, nonce, assets):
    html = (web_dir / 'index.html').read_text(encoding='utf-8')
    css = (web_dir / 'duel.css').read_text(encoding='utf-8')

    def repl_css_url(match):
        ref = match.group(1).replace('\\', '/')
        key = ref.lstrip('./')
        if key not in assets:
            raise RuntimeError(f'duel.css 引用了未知资源：{ref}')
        return f'url("{assets[key]}")'

    css = re.sub(r'url\(["\']?(\./assets/[^"\')]+)["\']?\)', repl_css_url, css)
    if '</style' in css.lower():
        raise RuntimeError('duel.css 含有 </style')

    csp = (
        f"default-src 'none'; script-src 'nonce-{nonce}' blob: 'wasm-unsafe-eval'; "
        "style-src 'unsafe-inline'; img-src data: blob:; font-src data:; "
        "connect-src https: http:; frame-src 'self'; media-src data: blob:; "
        "form-action 'none'; base-uri 'none'"
    )
    html = replace_exact(
        html,
        '<meta charset="utf-8">',
        f'<meta charset="utf-8">\n  <meta http-equiv="Content-Security-Policy" content="{csp}">',
    )
    html = replace_exact(
        html,
        '<link rel="icon" href="./assets/icon.svg" type="image/svg+xml">',
        f'<link rel="icon" href="{assets["assets/icon.svg"]}" type="image/svg+xml">',
    )
    html = replace_exact(html, '<link rel="stylesheet" href="./duel.css">', '<style>\n' + css + '\n</style>')
    html = replace_exact(html, '  <script src="./duel.js" defer></script>\n', '')
    html = replace_exact(
        html,
        '<img class="brand-icon" src="./assets/icon.svg" alt="" width="40" height="40">',
        f'<img class="brand-icon" src="{assets["assets/icon.svg"]}" alt="" width="40" height="40">',
    )
    html = replace_exact(
        html,
        '<iframe id="study-frame" title="自习教室（原考前复习突击小助手）" data-src="/study.html"></iframe>',
        '<iframe id="study-frame" title="自习教室（原考前复习突击小助手）"></iframe>',
    )
    duel_js = build_duel_js((web_dir / 'duel.js').read_text(encoding='utf-8'))
    return html, duel_js


def build_bootstrap_js(nonce, py_data, modules_gz_b64, study_html, assets, build_info):
    template = (Path(__file__).resolve().parent / 'single_html_boot.js').read_text(encoding='utf-8')
    replacements = {
        "'@NONCE@'": js_safe_json(nonce),
        "'@PY_DATA@'": js_safe_json(py_data),
        "'@MODULES_GZ@'": js_safe_json(modules_gz_b64),
        "'@STUDY_HTML@'": js_safe_json(study_html),
        "'@PACK_ASSETS@'": js_safe_json(assets),
        "'@BUILD_INFO@'": js_safe_json(build_info),
        "'@PY_MIME@'": js_safe_json({k: v[2] for k, v in PYODIDE_FILES.items()}),
    }
    code = template
    for key, value in replacements.items():
        code = replace_exact(code, key, value, 1, f'bootstrap placeholder {key}')
    assert_inline_safe(code, 'bootstrap')
    return code


def collect_assets(web_dir):
    assets = {}
    for path in sorted((web_dir / 'assets').rglob('*')):
        if not path.is_file():
            continue
        mime = ASSET_MIMES.get(path.suffix.lower())
        if not mime:
            continue
        key = path.relative_to(web_dir).as_posix()
        assets[key] = f'data:{mime};base64,' + base64.b64encode(path.read_bytes()).decode('ascii')
    for required in ('assets/icon.svg', 'assets/characters/girl-neutral.webp', 'assets/bg/classroom-night.webp'):
        if required not in assets:
            raise RuntimeError(f'缺少内嵌素材：{required}')
    return assets


def build(pyodide_dir, out_path, allow_download=False):
    pyodide_dir = Path(pyodide_dir)
    py_data = {}
    for name in PYODIDE_FILES:
        fetch_pyodide_file(name, pyodide_dir / name, allow_download)
        py_data[name] = gz_b64((pyodide_dir / name).read_bytes())

    modules_gz_b64 = {}
    for name in PY_MODULES:
        src = (ROOT / name).read_bytes()
        modules_gz_b64[name] = gz_b64(src)

    web_dir = ROOT / 'web'
    nonce = secrets.token_hex(16)
    assets = collect_assets(web_dir)
    study_html = build_study_html(web_dir, nonce, assets)
    index_html, duel_js = build_index_html(web_dir, nonce, assets)
    boot_js = build_bootstrap_js(
        nonce, py_data, modules_gz_b64, study_html, assets, {'version': BUILD_VERSION}
    )

    tail_scripts = (
        f'<script nonce="{nonce}">\n{boot_js}\n</script>\n'
        f'<script nonce="{nonce}">\n{duel_js}\n</script>\n'
    )
    html = replace_exact(index_html, '</body>', tail_scripts + '</body>')
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding='utf-8', newline='\n')
    return out_path, html


def default_pyodide_dir():
    candidates = []
    if os.environ.get('PYODIDE_DIR'):
        candidates.append(Path(os.environ['PYODIDE_DIR']))
    candidates.append(ROOT / 'vendor' / 'pyodide')
    temp = os.environ.get('TEMP') or os.environ.get('TMP')
    if temp:
        candidates.append(Path(temp) / 'pyodide-spike')
    for path in candidates:
        if all((path / name).is_file() for name in PYODIDE_FILES):
            return path
    return candidates[0]


def main(argv=None):
    parser = argparse.ArgumentParser(description='打包粉衣少女挑战做题王为单个可直接双击的 HTML')
    parser.add_argument('--pyodide-dir', type=Path, default=None, help='Pyodide 0.26.4 六个文件所在目录')
    parser.add_argument('--out', type=Path, default=ROOT / 'dist' / '粉衣少女挑战做题王-单文件版.html')
    parser.add_argument('--download', action='store_true', help='缺失时从 jsDelivr 官方 Pyodide 包下载并校验 SHA256')
    args = parser.parse_args(argv)
    pyodide_dir = args.pyodide_dir or default_pyodide_dir()
    out, html = build(pyodide_dir, args.out, args.download)
    print(f'[build] OK {out} ({out.stat().st_size / 1024 / 1024:.2f} MB)')
    return 0


if __name__ == '__main__':
    sys.exit(main())