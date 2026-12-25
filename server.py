"""本地 Web 入口。个人记录在同步目录之外，每次更改使用一个 SQLite 事务。"""

import argparse
from functools import partial
import hashlib
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from random import Random
from shutil import copyfileobj, rmtree
import sqlite3
import subprocess
import sys
import tempfile
from threading import BoundedSemaphore, Lock
import time
from urllib.parse import parse_qs, unquote, urlsplit
import uuid
import webbrowser
import traceback

from duel_service import DUEL_ACTIONS, DuelMixin, Conflict
from bank import examples, parse_paper
from explain import citation, explanation, question_key, read_cards
from word_paper import MAX_FILE, read_docx
from wiki_builder import build_wiki
from engine import (
    apply,
    new_project,
    plan,
    report,
    TACTICS,
    import_responses,
    scored_question,
    step_seconds,
    recommend,
    remaining_questions,
    exposures,
    review_attempt,
    solution_visible,
    HOUR,
)

ROOT = Path(__file__).resolve().parent
# 知识库只在本游戏目录内解析：绝不读取项目上一级（用户工作区）的 wiki/ 与 raw/。
WIKI = ROOT / 'wiki'
RAW = ROOT / 'raw'
DATABASE = Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'ExamDuel' / 'game.db'
STATIC = {
    '/': ('index.html', 'text/html'),
    '/index.html': ('index.html', 'text/html'),
    '/study.html': ('study.html', 'text/html'),
    '/duel.js': ('duel.js', 'text/javascript'),
    '/duel.css': ('duel.css', 'text/css'),
    '/app.js': ('app.js', 'text/javascript'),
    '/wiki.js': ('wiki.js', 'text/javascript'),
    '/explain.js': ('explain.js', 'text/javascript'),
    '/style.css': ('style.css', 'text/css'),
}
ASSET_MIMES = {
    '.webp': 'image/webp',
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.svg': 'image/svg+xml',
    '.ico': 'image/x-icon',
}
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; media-src 'self'; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'self'"
)


def wiki_page(filename, folder=WIKI):
    folder = folder.resolve()
    if not filename or Path(filename).is_absolute() or ':' in filename or '..' in Path(filename).parts:
        raise ValueError('请选择本知识库中的页面')
    path = (folder / filename).resolve()
    if not path.is_relative_to(folder) or path.suffix.lower() != '.md' or not path.is_file():
        raise ValueError('请选择可用的知识页面')
    try:
        if path.stat().st_size > 2_000_000:
            raise ValueError('本页过长，请选择更具体的资料')
        return path.read_text(encoding='utf-8-sig')
    except OSError as error:
        raise ValueError('知识页暂时不可读，请检查本地同步状态') from error


def wiki_files(folder, query):
    query = query.strip().casefold()
    matches = []
    for page in folder.rglob('*.md'):
        relative = page.relative_to(folder)
        if any(part.startswith('.') for part in relative.parts):
            continue
        if not page.is_file() or not page.resolve().is_relative_to(folder):
            continue
        name = relative.as_posix()
        if query and query not in name.casefold():
            try:
                if query not in wiki_page(name, folder).casefold():
                    continue
            except (ValueError, UnicodeError):
                continue
        matches.append(name)
    return sorted(matches, key=lambda name: (
        query not in name.casefold(), name != 'index.md', not name.startswith('topics/'), name
    ))


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def paper(cmd):
    return examples(cmd['sample']) if cmd.get('sample') else parse_paper(cmd.get('text', ''))


def fingerprint(s):
    return hashlib.sha256(encode([s['name'], s['items']]).encode()).hexdigest()


def view(s, project, rev, now):
    data = {
        k: s[k]
        for k in ('scope', 'name', 'limit', 'goal', 'exam', 'actual', 'done', 'last_round', 'exams')
    }
    data.update(id=project, rev=rev, now=now, summary=report(s, now), tips=TACTICS)
    data['items'] = [
        {key: q[key] for key in ('stem', 'type', 'topic', 'points', 'options', 'seconds', 'partial')}
        for q in s['items']
    ]
    available = recommend(s, now)
    data['suggest'] = plan(s, now, 300)
    data['shortest'] = min((step_seconds(s['items'][i]) for i in available), default=None)
    run = s['run']
    data['run'] = None
    if run:
        data['run'] = {k: v for k, v in run.items() if k != 'answers'}
        data['run']['resuming'] = 'paused' in s
        current_id = run['ids'][run['pos']]
        if run['mode'] == '拆题':
            current = scored_question(s['items'][current_id], run.get('step'))
            data['run']['steps'] = [r['label'] for r in current['rubric']]
            data['run']['hint'] = current['note']
            data['run']['points'] = current['points']
            data['run']['seconds'] = (
                step_seconds(s['items'][current_id])
                if run.get('step') is not None
                else current['seconds']
            )
        else:
            data['run']['independent_at'] = exposures(s).get(str(current_id), 0) + 6 * HOUR
    data['attempts'] = []
    if run and run['mode'] == '模考':
        return data
    data['can_resume'] = bool(remaining_questions(s))
    previous_scores = {}
    for a in s['attempts']:
        q = scored_question(s['items'][a['id']], a.get('step'))
        result = dict(a, points=q['points'], delta=None)
        if a['valid'] and a['score'] is not None:
            previous = previous_scores.get(a['id'])
            if previous is not None:
                result['delta'] = round(a['score'] - previous, 2)
            previous_scores[a['id']] = a['score']
        if solution_visible(a):
            result.update(reference=q['answer'], note=q['note'], source=q['source'], rubric=q['rubric'])
        data['attempts'].append(result)
    return data


class Store(DuelMixin):
    def __init__(self, path, ai_explainer=None, legacy_path=None, ai_transport=None):
        self.path = Path(path)
        self.ai_explainer = ai_explainer
        self.ai_transport = ai_transport
        # 默认不读取本机原助手个人库：只有显式传参或设置 EXAM_DUEL_LEGACY_DB 才启用只读同步，
        # 避免用户工作区里的私人试卷、资料库路径与讲解卡自动流进本项目。
        self.legacy_path = (
            Path(legacy_path)
            if legacy_path
            else (
                Path(os.environ['EXAM_DUEL_LEGACY_DB'])
                if os.environ.get('EXAM_DUEL_LEGACY_DB')
                else None
            )
        )
        self.duel_start_lock = Lock()
        self.ai_semaphore = BoundedSemaphore(2)
        self.wiki_lock = Lock()
        self.building = None
        path.parent.mkdir(parents=True, exist_ok=True)
        path = self.path
        db = sqlite3.connect(path)
        try:
            db.execute('PRAGMA busy_timeout=15000')
            db.execute("""CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY, name TEXT, fingerprint TEXT UNIQUE, revision INTEGER,
                last_key TEXT, payload TEXT, updated INTEGER
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS requests (
                project TEXT, key TEXT, digest TEXT, PRIMARY KEY(project,key)
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS libraries (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, folder TEXT UNIQUE NOT NULL
            )""")
            self._init_duel_schema(db, int(time.time() * 1000))
            db.commit()
        finally:
            db.close()

    def libraries(self):
        db = sqlite3.connect(self.path)
        try:
            rows = db.execute('SELECT id,name,folder FROM libraries ORDER BY rowid DESC')
            result = [dict(id=key, name=name, folder=path) for key, name, path in rows]
            # 只在游戏目录内确有 wiki/ 时才提供默认库，绝不回退到项目上一级的工作区。
            if WIKI.is_dir() and not WIKI.is_symlink() and not WIKI.is_junction():
                result.append(dict(id='default', name='内置知识库', folder=str(WIKI)))
            return result
        finally:
            db.close()

    def wiki_folder(self, key):
        entry = next((item for item in self.libraries() if item['id'] == key), None)
        if not entry:
            raise ValueError('请选择已接入的 Wiki')
        folder = Path(entry['folder'])
        if not folder.is_dir() or folder.is_symlink() or folder.is_junction():
            raise ValueError('知识库路径暂不可用，请检查磁盘或切换知识库')
        return folder.resolve()

    def original_pdf(self, key, file):
        folder = self.wiki_folder(key)
        manifest = folder / '.wiki-cache.json'
        if key == 'default' or manifest.is_symlink() or not file.startswith('sources/'):
            raise ValueError('无对应原件')
        data = json.loads(manifest.read_text('utf8'))
        for item in data['files']:
            if file not in item.get('outputs', []) or 'duplicate' in item:
                continue
            relative = Path(item['path'])
            if relative.anchor or '..' in relative.parts or ':' in item['path']:
                break
            pdf = (folder.parent / relative).resolve(strict=True)
            if (pdf.is_relative_to(folder.parent) and pdf.suffix.lower() == '.pdf'
                    and pdf.is_file() and pdf.stat().st_size == item['bytes']):
                return pdf
        raise ValueError('原件已变化或找不到此页来源')

    def create_wiki(self, cmd):
        root = Path(cmd['path'].strip().strip('"'))
        if not root.is_absolute() or root.drive.startswith('\\\\') or '..' in root.parts:
            raise ValueError('请输入本机资料文件夹的完整路径')
        root = root.resolve()
        if not root.is_dir() or root == root.parent or root.drive.startswith('\\\\'):
            raise ValueError('请选择一个存在的本机资料文件夹')
        folder = root if root.name.lower() == 'wiki' else root / 'wiki'
        if folder.is_symlink() or folder.is_junction():
            raise ValueError('请选择实际的 Wiki 文件夹')
        name = cmd.get('name', '').strip() or folder.parent.name
        if not name or len(name) > 80 or any(c in name for c in '\n\r|'):
            raise ValueError('请填写 1～80 个字的知识库名称')
        if not self.wiki_lock.acquire(blocking=False):
            raise ValueError('已有资料正在建库，请等待完成')
        try:
            for entry in self.libraries():
                if Path(entry['folder']) == folder:
                    if not folder.is_dir():
                        raise ValueError('原知识库目录暂不可用，请检查磁盘')
                    return dict(**entry, reused=True)

            def progress(done, total):
                self.building = dict(name=name, done=done, total=total)

            summary = None
            if not folder.exists():
                summary = build_wiki(root, name, progress)
            elif not folder.is_dir() or not next(folder.rglob('*.md'), None):
                raise ValueError('已有 wiki 目录缺少 Markdown 页面，请选择资料所在的其他目录')
            db = sqlite3.connect(self.path, timeout=8)
            try:
                db.execute('INSERT OR IGNORE INTO libraries VALUES (?,?,?)',
                           (uuid.uuid4().hex, name, str(folder)))
                key, label = db.execute('SELECT id,name FROM libraries WHERE folder=?',
                                        (str(folder),)).fetchone()
                db.commit()
            finally:
                db.close()
            return dict(id=key, name=label, folder=str(folder), summary=summary, reused=summary is None)
        finally:
            self.building = None
            self.wiki_lock.release()

    def answered_question(self, project, index):
        db = sqlite3.connect(self.path, timeout=8)
        try:
            row = db.execute('SELECT payload FROM projects WHERE id=?', (project,)).fetchone()
        finally:
            db.close()
        if not row:
            raise ValueError('没有找到这个考试项目')
        s = json.loads(row[0])
        attempt = review_attempt(s, index)
        if not solution_visible(attempt):
            raise ValueError('请先在跳过的题目上点“查看答案与讲解”')
        return scored_question(s['items'][attempt['id']], attempt.get('step'))

    def review_pdf(self, project, index, digest):
        q = self.answered_question(project, index)
        card = read_cards(self.path).get(question_key(q), {})
        raw = RAW
        for item in card.get('evidence', []):
            if not item.get('raw_pdf') or item.get('digest') != digest:
                continue
            relative = Path(item['raw_pdf'])
            if relative.anchor or '..' in relative.parts or ':' in str(relative):
                break
            path = (raw / relative).resolve()
            if path.suffix.lower() != '.pdf' or not path.is_relative_to(raw):
                break
            stream = path.open('rb')
            try:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
                    raise ValueError('原件已变化，请核对版本')
                stream.seek(0)
                return stream
            except Exception:
                stream.close()
                raise
        raise ValueError('未找到本题登记的原件')

    def explain_attempt(self, cmd):
        q = self.answered_question(cmd['id'], cmd.get('index'))
        libraries = self.libraries()
        key, file, page = citation(q['source'], libraries)
        query = cmd.get('query', '').strip()
        if len(query) > 100:
            raise ValueError('检索词请控制在 100 字内')
        if query or 'library' in cmd:
            key, file, page = cmd.get('library', key), '', None
        card = {}
        if not query:
            card = read_cards(self.path).get(question_key(q), {})
            if card.get('library', 'default') != key:
                card = {}
        if key is None:
            raise ValueError('存在同名知识库，请选择要核对的库')
        try:
            folder = self.wiki_folder(key)
        except ValueError as error:
            # 尚未接入任何知识库时仍要能看题库解析，只是没有可核对的本机资料。
            if query or 'library' in cmd:
                raise
            return dict(evidence=[], issue='', choices={}, explanation='',
                        reviewed=bool(card), search=False, library=key,
                        libraryUnavailable=str(error))
        read = partial(wiki_page, folder=folder)
        names = [file] if file else []
        if not file and not card.get('evidence'):
            names = wiki_files(folder, '')
        result = explanation(q, card, read, names, file, page, query)
        for item in result['evidence']:
            item.pop('raw_pdf', None)
            if item.get('page') and item.get('file'):
                try:
                    self.original_pdf(key, item['file'])
                    item['original'] = True
                except (KeyError, ValueError, OSError):
                    pass
        return dict(result, library=key)

    def call(self, cmd, now=None, now_ms=None):
        if now_ms is None:
            now_ms = int(now * 1000) if now is not None else int(time.time() * 1000)
        if now is None:
            now = int(now_ms // 1000)
        op = cmd.get('action') if isinstance(cmd, dict) else None
        if op in DUEL_ACTIONS:
            return self._dispatch_duel(cmd, now, now_ms)
        return self._call_study(cmd, now=now)

    def _call_study(self, cmd, now=None):
        if now is None:
            now = int(time.time())
        op = cmd['action']
        if op == 'explain':
            return self.explain_attempt(cmd)
        if op == 'ai_explain':
            question = self.answered_question(cmd['id'], cmd.get('index'))
            if self.ai_explainer is None:
                return dict(available=False, explanation='')
            try:
                text = self.ai_explainer(question)
            except (OSError, ValueError, RuntimeError):
                raise ValueError('补充讲解暂时不可用，可继续查看本机依据。') from None
            if not isinstance(text, str) or not text.strip():
                raise ValueError('未获取到补充讲解，可继续查看本机依据。')
            return dict(available=True, explanation=text)
        if op == 'wiki_create':
            return self.create_wiki(cmd)
        if op == 'wiki_list':
            return dict(libraries=self.libraries(), building=self.building)
        if op == 'wiki':
            folder = self.wiki_folder(cmd.get('library', 'default'))
            if cmd.get('file'):
                return dict(content=wiki_page(cmd['file'], folder))
            return dict(files=wiki_files(folder, cmd.get('query', '')))
        if op == 'preview':
            items = paper(cmd)
            return dict(items=items, total=sum(q['points'] for q in items))
        db = sqlite3.connect(self.path, timeout=8)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA busy_timeout=15000')
            if op == 'list':
                rows = db.execute('SELECT id,name FROM projects ORDER BY updated DESC,rowid DESC')
                return dict(projects=[dict(row) for row in rows])
            db.execute('BEGIN IMMEDIATE')
            if op == 'create':
                items = paper(cmd)
                s = new_project(
                    cmd['name'],
                    items,
                    cmd['limit'],
                    cmd['goal'],
                    cmd.get('exam', ''),
                    cmd.get('done', 0),
                )
                identity = fingerprint(s)
                existing = db.execute(
                    'SELECT id FROM projects WHERE fingerprint=?', (identity,)
                ).fetchone()
                if existing:
                    project = existing['id']
                else:
                    project = uuid.uuid4().hex
                    import_responses(s, cmd.get('prior', ''), now)
                    db.execute(
                        'INSERT INTO projects VALUES (?,?,?,?,?,?,?)',
                        (project, s['name'], identity, 0, '', encode(s), now),
                    )
            else:
                project = cmd['id']
            row = db.execute('SELECT * FROM projects WHERE id=?', (project,)).fetchone()
            if row is None:
                raise ValueError('没有找到这个考试项目')
            s = json.loads(row['payload'])
            revision = row['revision']
            run = s['run']
            expired = run and run['deadline'] and now >= run['deadline']
            key = cmd.get('key', '')
            writing = op not in ('load', 'create') and not expired
            if writing:
                digest = hashlib.sha256(encode(sorted(cmd.items())).encode()).hexdigest()
                receipt = db.execute(
                    'SELECT digest FROM requests WHERE project=? AND key=?', (project, key)
                ).fetchone()
                if receipt:
                    if receipt['digest'] != digest:
                        raise Conflict('该请求编号已被使用，请核对当前答卷。')
                    writing = False
                elif cmd.get('rev') != revision or not key:
                    raise Conflict('此页进度已更新，已载入最新答卷。请核对后继续。')
                else:
                    db.execute('INSERT INTO requests VALUES (?,?,?)', (project, key, digest))
            if expired or writing:
                apply(s, cmd, now)
                revision += 1
                identity = fingerprint(s) if s['name'] != row['name'] else row['fingerprint']
                try:
                    db.execute(
                        'UPDATE projects SET name=?, fingerprint=?, revision=?, last_key=?, payload=?, updated=? WHERE id=?',
                        (s['name'], identity, revision, key, encode(s), now, project),
                    )
                except sqlite3.IntegrityError:
                    raise ValueError('已有同名同内容的试卷，请选用另一个名称') from None
            if writing and op == 'draft' and cmd.get('brief'):
                db.commit()
                return dict(rev=revision, draft=s['run']['draft'])
            output = view(s, project, revision, now)
            if output['attempts']:
                cards = read_cards(self.path)
                if cards:
                    answered = {a['id'] for a in output['attempts'] if solution_visible(a) and a.get('step') is None}
                    output['review'] = [i for i in answered if cards.get(question_key(s['items'][i]), {}).get('issue')]
            output['duplicate'] = op == 'create' and bool(existing)
            db.commit()
            return output
        finally:
            db.close()


def api_result(store, path, content_type, body, now_ms=None):
    """处理一次 /api 或 /api/docx 请求，返回 (状态码, 响应体)。

    本机 HTTP 服务与单文件网页版共用这一处：请求体大小校验、判分入口与
    错误映射（409 冲突 / 400 输入 / 503 读写 / 500 兜底）只写一遍。
    now_ms 仅供单文件版重放同一时刻使用，缺省时按本机真实时钟。
    """
    word = path == '/api/docx'
    mime = 'application/octet-stream' if word else 'application/json'
    if path not in ('/api', '/api/docx') or content_type != mime:
        return 403, dict(error='请使用本机页面')
    try:
        length = len(body)
        if word:
            if not 1 <= length <= MAX_FILE:
                raise ValueError('请选择 4.5 MB 以内的 Word 文件')
            preview = read_docx(body)
            # 预留创建请求中考试设置的空间，避免预览成功、保存时超限。
            draft = dict(text=encode(preview['items']), prior=preview['prior'])
            if len(encode(draft).encode()) > 4_900_000:
                raise ValueError('试题文字过多，请分卷导入')
            return 200, preview
        if not 1 <= length <= 5_000_000:
            raise ValueError('提交内容应在 5 MB 内')
        cmd = json.loads(body)
        output = store.call(cmd, now_ms=now_ms)
        return 200, output
    except Conflict as error:
        payload = dict(error=store._redact(str(error), locals().get('cmd')), **(error.extra or {}))
        return 409, payload
    except ValueError as error:
        secret = ''
        if isinstance(locals().get('cmd'), dict) and isinstance(cmd.get('aiConfig'), dict):
            secret = str(cmd['aiConfig'].get('apiKey') or '')
        msg = str(error)
        if secret:
            msg = msg.replace(secret, '***')
        return 400, dict(error=msg)
    except (KeyError, TypeError, IndexError, AttributeError, OverflowError):
        return 400, dict(error='请检查输入字段和题目格式')
    except (sqlite3.Error, OSError):
        traceback.print_exc()
        return 503, dict(error='暂时无法读写本机记录，请稍后再试')
    except Exception:
        traceback.print_exc()
        return 500, dict(error='服务暂时出现异常，请稍后重试')


class Handler(BaseHTTPRequestHandler):
    def send_body(self, status, data, mime='application/json', headers=None):
        payload = data if isinstance(data, bytes) else encode(data).encode()
        content_type = mime if mime.startswith('image/') else mime + '; charset=utf-8'
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Content-Security-Policy', CSP)
        self.send_header('X-Frame-Options', 'SAMEORIGIN')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'same-origin')
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        try:
            self.end_headers()
            self.wfile.write(payload)
        except ConnectionError:
            # 刷新或离开导入页时，浏览器可能已关闭等待中的连接。
            self.close_connection = True

    def local_request(self, allow_file=False):
        port = self.server.server_port
        allowed = {f'127.0.0.1:{port}', f'localhost:{port}'}
        origin = self.headers.get('Origin')
        host = self.headers.get('Host')
        return host in allowed and (
            origin is None or origin == 'http://' + host or (allow_file and origin == 'null')
        )

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == '/health' and self.local_request(allow_file=True):
            if self.headers.get('Origin') == 'null':
                headers = {'Access-Control-Allow-Origin': 'null'}
            else:
                headers = {'X-ExamDuel-Instance': instance_id(self.server.store.path)}
            self.send_body(200, dict(service='ExamDuel'), headers=headers)
            return
        if self.local_request() and url.path in ('/wiki-pdf', '/review-pdf'):
            self.send_pdf(parse_qs(url.query), url.path == '/review-pdf')
            return
        if url.path.startswith('/assets/'):
            if not self.local_request():
                self.send_body(404, dict(error='页面不存在'))
                return
            self.send_asset(url.path)
            return
        target = STATIC.get(url.path)
        if not self.local_request() or not target:
            self.send_body(404, dict(error='页面不存在'))
            return
        filename, mime = target
        try:
            self.send_body(200, (ROOT / 'web' / filename).read_bytes(), mime)
        except OSError:
            self.send_body(404, dict(error='页面文件暂不可用'))

    def send_asset(self, raw_path):
        decoded = unquote(raw_path)
        if any(mark in decoded for mark in ('\\', ':', '\x00', '%')):
            self.send_body(404, dict(error='页面不存在'))
            return
        if not decoded.startswith('/assets/'):
            self.send_body(404, dict(error='页面不存在'))
            return
        relative = decoded[len('/assets/'):]
        parts = relative.split('/')
        if not parts or any(part in ('', '.', '..') for part in parts):
            self.send_body(404, dict(error='页面不存在'))
            return
        mime = ASSET_MIMES.get(Path(parts[-1]).suffix.lower())
        if mime is None:
            self.send_body(404, dict(error='页面不存在'))
            return
        try:
            asset_root = (ROOT / 'web' / 'assets').resolve()
            cursor = asset_root
            for part in parts[:-1]:
                cursor = cursor / part
                if cursor.is_symlink() or cursor.is_junction():
                    self.send_body(404, dict(error='页面不存在'))
                    return
            candidate = asset_root.joinpath(*parts)
            if candidate.is_symlink() or candidate.is_junction():
                self.send_body(404, dict(error='页面不存在'))
                return
            resolved = candidate.resolve()
            if (
                not resolved.is_relative_to(asset_root)
                or not resolved.is_file()
                or resolved.stat().st_size > 5 * 1024 * 1024
            ):
                self.send_body(404, dict(error='页面不存在'))
                return
            self.send_body(200, resolved.read_bytes(), mime)
        except (OSError, ValueError):
            self.send_body(404, dict(error='页面不存在'))

    def send_pdf(self, params, review):
        try:
            if review:
                stream = self.server.store.review_pdf(
                    params['id'][0], int(params['index'][0]), params['digest'][0]
                )
            else:
                path = self.server.store.original_pdf(params['library'][0], params['file'][0])
                stream = path.open('rb')
        except (ValueError, KeyError, TypeError, AttributeError, OSError):
            self.send_body(404, dict(error='请检查本机 PDF 原件及知识库目录'))
            return
        with stream:
            self.send_response(200)
            self.send_header('Content-Type', 'application/pdf')
            self.send_header('Content-Length', str(os.fstat(stream.fileno()).st_size))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
            try:
                self.end_headers()
                copyfileobj(stream, self.wfile, 256 * 1024)
            except ConnectionError:
                self.close_connection = True

    def do_POST(self):
        word = self.path == '/api/docx'
        mime = 'application/octet-stream' if word else 'application/json'
        if (
            self.path not in ('/api', '/api/docx')
            or not self.local_request()
            or self.headers.get_content_type() != mime
        ):
            self.send_body(403, dict(error='请使用本机页面'))
            return
        length = int(self.headers.get('Content-Length', '0'))
        # 先按声明长度粗筛，超限直接拒绝而不把请求体读进内存。
        if length > (MAX_FILE if word else 5_000_000):
            self.send_body(400, dict(error='提交内容应在 5 MB 内'))
            return
        try:
            body = self.rfile.read(length) if length > 0 else b''
        except OSError:
            self.close_connection = True
            return
        status, payload = api_result(self.server.store, self.path, mime, body)
        self.send_body(status, payload)

    def log_message(self, *args):
        pass


class LocalServer(ThreadingHTTPServer):
    # Windows 的端口复用会让两个并行实例同时占有一个监听地址。
    allow_reuse_address = False


def serve(port, path):
    httpd = LocalServer(('127.0.0.1', port), Handler)
    try:
        httpd.store = Store(path)
    except Exception:
        httpd.server_close()
        raise
    return httpd


def instance_id(path):
    paths = [os.path.normcase(str(p.resolve())) for p in (ROOT, path)]
    return hashlib.sha256(encode(paths).encode()).hexdigest()


def running(port, path):
    client = HTTPConnection('127.0.0.1', port, timeout=1)
    try:
        client.request('GET', '/health')
        response = client.getresponse()
        return response.status == 200 and response.getheader('X-ExamDuel-Instance') == instance_id(path)
    except (OSError, HTTPException):
        return False
    finally:
        client.close()


def available_server(path, primary=0):
    # 部分 Windows 设备会为端口 0 分配浏览器禁止访问的低端口。
    # 登录启动与双击碰巧同时遇到端口冲突时，按同一顺序尝试并复用先启动的服务。
    seed = f'{instance_id(path)}:{primary}' if primary else None
    for candidate in Random(seed).sample(range(49152, 65536), 16):
        if candidate == primary:
            continue
        try:
            return serve(candidate, path), candidate
        except OSError as error:
            if not port_busy(error):
                raise
        if primary and running(candidate, path):
            return None, candidate
    raise OSError('无法分配可用的本机网页端口')


def port_busy(error):
    return error.errno in (98, 10048) or getattr(error, 'winerror', None) in (10048, 10013)


def listen(port, path):
    """固定入口优先复用正在运行的实例，端口 0 用于独立测试。"""
    if not port:
        return available_server(path)

    # 只有发生端口冲突才会留下备用地址，主端口恢复空闲后也要接回原服务。
    fallback = path.with_name(f'{path.name}.{port}.port')
    if fallback.is_file():
        try:
            previous = int(fallback.read_text(encoding='ascii'))
        except (OSError, ValueError):
            previous = 0
        if 49152 <= previous <= 65535 and running(previous, path):
            return None, previous
        fallback.unlink(missing_ok=True)
    try:
        return serve(port, path), port
    except OSError as error:
        if not port_busy(error):
            raise
    if running(port, path):
        return None, port
    httpd, active = available_server(path, port)
    if httpd is None:
        return None, active
    try:
        fallback.write_text(str(active), encoding='ascii')
    except OSError:
        httpd.server_close()
        raise
    return httpd, active


def launch(port, path, open_browser, on_ready=None):
    httpd, active = listen(port, path)
    url = f'http://127.0.0.1:{active}/'
    if on_ready is not None:
        on_ready(url)
    if sys.stdout is not None:
        print(f'粉衣少女挑战做题王  {url}     ', flush=True)
    if open_browser:
        webbrowser.open(url + '#home')
    if httpd is None:
        return
    with httpd:
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass


DETACH_SIGNAL = 'EXAM_DUEL_DETACH_SIGNAL'
DETACH_TIMEOUT_SEC = 20


def write_signal(path, text):
    temp = f'{path}.tmp'
    Path(temp).write_text(text, encoding='utf-8')
    os.replace(temp, path)


def signal_ready(path, url):
    # 启动日志句柄到此为止，之后的输出直接丢弃，父进程才能删除临时日志。
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, 1)
        os.dup2(devnull, 2)
        os.close(devnull)
    except OSError:
        pass
    if path:
        write_signal(path, f'READY {url}')


def read_startup_log(path):
    try:
        text = Path(path).read_text(encoding='utf-8', errors='replace').strip()
    except OSError:
        return ''
    return text[-600:]


def read_signal(path):
    try:
        return Path(path).read_text(encoding='utf-8').strip()
    except (OSError, UnicodeDecodeError):
        return ''


def stop_child(child):
    if child.poll() is not None:
        return
    child.kill()
    try:
        child.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def spawn_detached(port, path, open_browser):
    """启动完全脱离调用方句柄的后台服务，等它监听成功后再返回 (地址, 错误)。"""
    # 信号文件必须由子进程原子写入：父进程预先建好的空文件会被当成"已回报但内容异常"。
    workdir = tempfile.mkdtemp(prefix='exam-duel-start-')
    signal = os.path.join(workdir, 'ready.signal')
    log_path = os.path.join(workdir, 'startup.log')
    command = [
        sys.executable, '-B', '-X', 'utf8', str(Path(__file__).resolve()),
        '--port', str(port), '--db', str(path),
    ]
    if open_browser:
        command.append('--open')
    flags = getattr(subprocess, 'DETACHED_PROCESS', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
    try:
        with open(log_path, 'ab', buffering=0) as log:
            child = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                close_fds=True,
                creationflags=flags,
                env={**os.environ, DETACH_SIGNAL: signal},
            )
    except OSError as error:
        rmtree(workdir, ignore_errors=True)
        return None, f'无法启动后台服务进程：{error}'
    deadline = time.monotonic() + DETACH_TIMEOUT_SEC
    try:
        while True:
            text = read_signal(signal)
            if text.startswith('READY '):
                return text[6:].strip(), ''
            if text.startswith('ERROR '):
                stop_child(child)
                return None, text[6:].strip() or '后台服务启动失败'
            code = child.poll()
            if code is not None:
                return None, f'后台服务进程提前退出（退出码 {code}）：{read_startup_log(log_path)}'
            if time.monotonic() > deadline:
                stop_child(child)
                return None, f'后台服务在 {DETACH_TIMEOUT_SEC} 秒内没有就绪：{read_startup_log(log_path)}'
            time.sleep(0.05)
    finally:
        rmtree(workdir, ignore_errors=True)


def message_box(text):
    from ctypes import windll
    windll.user32.MessageBoxW(0, text, '粉衣少女挑战做题王', 16)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=18768)
    parser.add_argument('--db', type=Path, default=DATABASE)
    parser.add_argument('--open', action='store_true')
    parser.add_argument('--detach', action='store_true')
    options = parser.parse_args(argv)
    if options.detach:
        url, error = spawn_detached(options.port, options.db, options.open)
        if url is None:
            if sys.stderr is not None:
                print(f'启动失败：{error}', file=sys.stderr, flush=True)
            elif options.open:
                message_box(f'本机服务启动失败。\n{error}')
            return 1
        if sys.stdout is not None:
            print(f'粉衣少女挑战做题王  {url}', flush=True)
        return 0
    signal = os.environ.get(DETACH_SIGNAL)
    try:
        launch(options.port, options.db, options.open,
               on_ready=partial(signal_ready, signal) if signal else None)
    except (OSError, sqlite3.Error) as error:
        if signal:
            write_signal(signal, f'ERROR {error}')
        if sys.stderr is not None:
            raise
        if options.open:
            message_box(f'本机服务启动失败，请检查 Python 环境和数据目录。\n{error}')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
