"""单文件网页版的 Python 运行时入口。

只在浏览器（Pyodide）里使用，本机 HTTP 版的 server.py 不会导入它。
它复用 server.Store 的全部判分与持久化逻辑，只把 HTTP 层换成
「JS 调用 Python 函数」的一层薄桥，并负责三件事：

* 数据落在挂载到 IndexedDB 的 Emscripten 文件系统里，跨会话保留；
* 每次调用后告诉 JS 侧「本次是否写过库」，由 JS 决定是否刷回 IndexedDB；
* AI 对手与 AI 讲解改走 JS 侧 fetch。Pyodide 里 urllib 与 http.client
  不可用，也没有 greenlet 可做同步阻塞，因此采用「两段式重放」：先在
  冻结的时刻与随机源下试跑，一旦需要外网就挂起，由 JS 侧异步取回结果
  后用同一时刻、同一随机源重放整次调用，保证两次抽到的题完全一致。

AI 的 SSRF 校验与本机版完全一致：域名解析这一步同样交给 JS 侧（DoH），
解析结果再回到 ai_bridge._check_ip 里走同一套网段规则；解析不到就
按「无法解析 AI 接口域名」失败，不做放行。
"""

import base64
import json
import os
import random
import secrets
import sqlite3
import sys
import traceback
import uuid
from pathlib import Path

import ai_bridge
import server
from duel_service import Conflict

DATA_DIR = Path('/home/pyodide/data')
DB_PATH = DATA_DIR / 'game.db'

_store = None
_dirty = False


def _json_default(value):
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f'无法序列化 {type(value).__name__}')


def _encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(',', ':'),
                      allow_nan=False, default=_json_default)


def _reply(status, body):
    """统一出口。dirty 告诉 JS 侧本次是否写过库，需要把内存盘刷回 IndexedDB。"""
    global _dirty
    was, _dirty = _dirty, False
    return _encode({'status': status, 'body': body, 'dirty': was})


def _reply_raw(shape):
    global _dirty
    was, _dirty = _dirty, False
    return _encode(dict(shape, dirty=was))


def store():
    """按需创建 Store。legacy_path 固定 None：绝不读原助手个人库。"""
    global _store, _dirty
    if _store is None:
        # 保险：即便有人在浏览器里设过这个变量，也不让它把私人库带进来。
        os.environ.pop('EXAM_DUEL_LEGACY_DB', None)
        _store = server.Store(DB_PATH, legacy_path=None)
        _dirty = True
    return _store


def _error_payload(error, cmd):
    """api_result 之外的兜底映射，与本机 HTTP 版保持同一套状态码与文案。"""
    if isinstance(error, Conflict):
        return 409, dict(error=server.Store._redact(str(error), cmd), **(error.extra or {}))
    if isinstance(error, ValueError):
        secret = ''
        if isinstance(cmd, dict) and isinstance(cmd.get('aiConfig'), dict):
            secret = str(cmd['aiConfig'].get('apiKey') or '')
        message = str(error)
        if secret:
            message = message.replace(secret, '***')
        return 400, dict(error=message)
    if isinstance(error, (KeyError, TypeError, IndexError, AttributeError, OverflowError)):
        return 400, dict(error='请检查输入字段和题目格式')
    traceback.print_exc()
    if isinstance(error, (sqlite3.Error, OSError)):
        return 503, dict(error='暂时无法读写本机记录，请稍后再试')
    return 500, dict(error='服务暂时出现异常，请稍后重试')


def health():
    return _reply(200, {'service': 'ExamDuel', 'mode': 'single-file'})


def boot(version=''):
    """启动自检：建库并读一次对战大厅，返回 JSON 摘要。"""
    try:
        out = store().call({'action': 'duel_bootstrap'})
        _mark_written()
        return _reply_raw({
            'ok': True,
            'python': sys.version.split()[0],
            'sqlite': sqlite3.sqlite_version,
            'packs': len(out.get('packs') or []),
            'chapters': len(out.get('chapters') or []),
            'libraries': len(store().libraries()),
            'legacyAvailable': bool(out.get('legacyAvailable')),
            'version': version,
        })
    except Exception:
        traceback.print_exc()
        return _reply_raw({'ok': False, 'error': '单文件版启动失败，请用新版 Chrome 或 Edge 打开'})


def _mark_written():
    global _dirty
    _dirty = True


def api(payload_json):
    """执行一次 /api 请求，与本机 HTTP 版共用 server.api_result 的错误映射。"""
    cmd = None
    try:
        body = payload_json.encode('utf-8') if isinstance(payload_json, str) else bytes(payload_json)
        cmd = json.loads(body) if body else {}
        if not isinstance(cmd, dict):
            raise ValueError('请检查输入字段和题目格式')
        status, payload = server.api_result(store(), '/api', 'application/json', body)
        if status == 200:
            _mark_written()
        return _reply(status, payload)
    except Exception as error:
        status, payload = _error_payload(error, cmd)
        return _reply(status, payload)


def docx(b64_text):
    """解析上传的 .docx 试卷（base64 传入，避免跨语言字节转换歧义）。"""
    try:
        data = base64.b64decode(b64_text or '', validate=True)
        status, payload = server.api_result(
            store(), '/api/docx', 'application/octet-stream', data
        )
        return _reply(status, payload)
    except Exception as error:
        status, payload = _error_payload(error, None)
        return _reply(status, payload)


# ------------------------------------------------------------------ AI 两段式重放

class _Pending(BaseException):
    """需要外网：把请求交给 JS 侧异步执行后再重放本次调用。

    必须继承 BaseException。ai_bridge 会把普通 Exception 兜底成「接口
    调用失败」并静默降级成基准替身，那样挂起就永远不会发生。
    """

    def __init__(self, request):
        super().__init__('pending network request')
        self.request = request


class _FrozenRandom:
    """重放期间替换 secrets 与 uuid 的随机源，保证两次试跑完全一致。"""

    def __init__(self, seed):
        self._rng = random.Random(seed)

    def randbits(self, bits):
        return self._rng.getrandbits(bits)

    def uuid4(self):
        return uuid.UUID(int=self._rng.getrandbits(128), version=4)


def _apply_response(kind, outcome, args):
    """把 JS 侧的结果转成 ai_bridge 期望的返回值或 AIError。"""
    if kind == 'resolve':
        if outcome.get('ok'):
            ips = outcome.get('ips')
            if isinstance(ips, list) and ips:
                return [str(ip) for ip in ips]
        raise ai_bridge.AIError('无法解析 AI 接口域名')
    if outcome.get('ok'):
        raw = outcome.get('body') or ''
        if len(raw.encode('utf-8')) > args[4]:
            raise ai_bridge.AIError('AI 返回内容过大')
        try:
            data = json.loads(raw)
        except ValueError:
            raise ai_bridge.AIError('AI 返回的不是有效 JSON') from None
        if not isinstance(data, dict):
            raise ai_bridge.AIError('AI 返回格式不正确')
        return data
    failure = outcome.get('kind') or 'network'
    code = outcome.get('status')
    if failure == 'timeout':
        raise ai_bridge.AIError('AI 响应超时')
    if failure == 'http' and isinstance(code, int):
        if 300 <= code < 400:
            raise ai_bridge.AIError('AI 接口不允许跳转地址')
        if code in (401, 403):
            raise ai_bridge.AIError('API 密钥或接口权限不正确')
        if code == 429:
            raise ai_bridge.AIError('AI 请求过于频繁或额度不足')
        raise ai_bridge.AIError(f'AI 服务返回 HTTP {code}')
    raise ai_bridge.AIError('无法连接 AI 接口，请检查地址或网络')


def _make_answer(outcomes):
    """同时充当 ai_bridge 的 transport 与 DNS resolver。

    两者参数个数不同（resolver 2 个、transport 5 个），据此区分；某一步
    还没有结果就挂起，交给 JS 侧去取。一轮 AI 开局最多两段：先解析域名，
    再发聊天请求。
    """

    def answer(*args):
        kind = 'resolve' if len(args) == 2 else 'chat'
        outcome = outcomes.get(kind)
        if outcome is None:
            if kind == 'resolve':
                raise _Pending({'kind': kind, 'host': str(args[0]), 'port': int(args[1])})
            raise _Pending({
                'kind': kind,
                'endpoint': str(args[0]),
                'headers': {str(k): str(v) for k, v in dict(args[1]).items()},
                'payload': args[2],
                'timeoutSec': args[3],
                'maxBytes': args[4],
            })
        return _apply_response(kind, outcome, args)

    return answer


def _run_replay(body, cmd, now_ms, seed, outcomes):
    """在冻结的时刻与随机源下执行一次调用。"""
    global _dirty
    target = store()
    answer = _make_answer(outcomes)
    saved = (target.ai_transport, secrets.randbits, uuid.uuid4, ai_bridge._default_resolver)
    target.ai_transport = answer
    secrets.randbits = _FrozenRandom(seed).randbits
    uuid.uuid4 = _FrozenRandom(seed).uuid4
    ai_bridge._default_resolver = answer
    try:
        status, payload = server.api_result(
            target, '/api', 'application/json', body, now_ms=now_ms
        )
        if status == 200:
            _dirty = True
        return _reply_raw({'status': 'done', 'httpStatus': status, 'result': payload})
    except _Pending as pending:
        # pending 只是中间态，绝不清空 _dirty：试跑阶段已提交的写入留到最终 done 再统一上报刷盘。
        return _encode({'status': 'pending', 'request': pending.request, 'dirty': _dirty})
    except Exception as error:
        status, payload = _error_payload(error, cmd)
        return _reply_raw({'status': 'done', 'httpStatus': status, 'result': payload})
    finally:
        (target.ai_transport, secrets.randbits, uuid.uuid4,
         ai_bridge._default_resolver) = saved


def _parse(payload_json):
    body = payload_json.encode('utf-8') if isinstance(payload_json, str) else bytes(payload_json)
    cmd = json.loads(body) if body else {}
    if not isinstance(cmd, dict):
        raise ValueError('请检查输入字段和题目格式')
    return body, cmd


def request(payload_json, now_ms, seed):
    """第一段：冻结时刻与随机源试跑；一旦需要外网就返回挂起请求。"""
    cmd = None
    try:
        body, cmd = _parse(payload_json)
        return _run_replay(body, cmd, int(now_ms), int(seed), {})
    except _Pending as pending:
        return _reply_raw({'status': 'pending', 'request': pending.request})
    except Exception as error:
        status, payload = _error_payload(error, cmd)
        return _reply_raw({'status': 'done', 'httpStatus': status, 'result': payload})


def resume(payload_json, now_ms, seed, outcomes_json):
    """第二段：用同一时刻、同一随机源重放，喂入已取回的外网结果。"""
    cmd = None
    try:
        body, cmd = _parse(payload_json)
        outcomes = json.loads(outcomes_json) if outcomes_json else {}
        if not isinstance(outcomes, dict):
            raise ValueError('请检查输入字段和题目格式')
        return _run_replay(body, cmd, int(now_ms), int(seed), outcomes)
    except Exception as error:
        status, payload = _error_payload(error, cmd)
        return _reply_raw({'status': 'done', 'httpStatus': status, 'result': payload})
