"""单文件网页版 Python 桥（web_runtime）与 api_result 的行为测试。

不访问任何真实网络：AI 的 DNS 解析与聊天响应全部通过喂入 outcome 模拟，
并用单次直连参考跑核对「两段式重放」在冻结时刻与随机源下结果完全一致。
"""

import base64
from contextlib import closing
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest
import uuid
from zipfile import ZIP_DEFLATED, ZipFile

import ai_bridge
import server
import web_runtime


NOW_MS = 1_800_000_000_000
SEED = 20261225
PUBLIC_IP = '93.184.216.34'


def ai_cfg(**overrides):
    cfg = {
        'baseUrl': 'https://api.example.com/v1',
        'apiKey': 'sk-single-file-test',
        'model': 'test-model',
        'timeoutSec': 5,
        'allowLocal': False,
    }
    cfg.update(overrides)
    return cfg


def make_docx(text=(
    '业务自测卷\n'
    '一、单项选择题（每题1分，共1分）\n'
    '1．单位边际贡献等于（　Ｂ　）。\n'
    'A．单价加变动成本\n'
    'B．单价减变动成本\n'
    '二、判断题（每题1分，共1分）\n'
    '2．固定成本总额在相关范围内不变。（　√　）\n'
    '参考答案\n'
    '1.B\n'
    '2.√\n'
)):
    from xml.sax.saxutils import escape

    buf = BytesIO()
    with ZipFile(buf, 'w', ZIP_DEFLATED) as archive:
        body = ''.join(f'<w:p><w:r><w:t>{escape(line)}</w:t></w:r></w:p>' for line in text.splitlines())
        archive.writestr(
            'word/document.xml',
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f'<w:body>{body}</w:body></w:document>',
        )
    return buf.getvalue()


def fake_chat_dict(payload, seconds=6.5):
    user = json.loads(payload['messages'][1]['content'])
    answers = []
    for item in user.get('questions', []):
        kind = item.get('type')
        text = 'A' if kind in ('单选', '多选') else ('对' if kind == '判断' else '测试答案')
        answers.append({'key': item['key'], 'answer': text, 'seconds': seconds})
    return {'choices': [{'message': {'content': json.dumps({'answers': answers}, ensure_ascii=False)}}]}


class FrozenRandom:
    def __init__(self, seed):
        import random

        self.rng = random.Random(seed)

    def randbits(self, bits):
        return self.rng.getrandbits(bits)


class WebRuntimeTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self._saved = (
            web_runtime.DATA_DIR,
            web_runtime.DB_PATH,
            web_runtime._store,
            web_runtime._dirty,
            os.environ.get('EXAM_DUEL_LEGACY_DB'),
        )
        os.environ['EXAM_DUEL_LEGACY_DB'] = str(self.base / 'must-not-read.db')
        web_runtime.DATA_DIR = self.base / 'data'
        web_runtime.DATA_DIR.mkdir(parents=True, exist_ok=True)
        web_runtime.DB_PATH = web_runtime.DATA_DIR / 'game.db'
        web_runtime._store = None
        web_runtime._dirty = False
        self.addCleanup(self._restore)

    def _restore(self):
        data_dir, db_path, store, dirty, env_val = self._saved
        web_runtime.DATA_DIR, web_runtime.DB_PATH = data_dir, db_path
        web_runtime._store, web_runtime._dirty = store, dirty
        if env_val is None:
            os.environ.pop('EXAM_DUEL_LEGACY_DB', None)
        else:
            os.environ['EXAM_DUEL_LEGACY_DB'] = env_val

    def test_boot_isolation_and_legacy_disabled(self):
        boot = json.loads(web_runtime.boot('test'))
        self.assertTrue(boot['ok'], boot)
        self.assertEqual(boot['packs'], 5)
        self.assertEqual(boot['chapters'], 5)
        self.assertFalse(boot['legacyAvailable'])
        self.assertEqual(boot['libraries'], 1 if server.WIKI.is_dir() else 0)
        self.assertEqual(server.WIKI, server.ROOT / 'wiki')
        store = web_runtime.store()
        self.assertIsNone(store.legacy_path)
        self.assertNotIn('EXAM_DUEL_LEGACY_DB', os.environ)
        legacy = store.call({'action': 'legacy_import'})
        self.assertEqual(legacy.get('imported', 0), 0)

    def test_api_error_mapping_and_docx_match_api_result(self):
        ref_db = self.base / 'ref' / 'game.db'
        ref = server.Store(ref_db, legacy_path=None)
        for payload in (
            {'action': 'list'},
            {'action': 'wiki_list'},
            {'action': 'wiki', 'library': 'missing'},
            {'action': 'definitely_unknown'},
            {'action': 'create', 'name': ''},
        ):
            body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            exp_status, exp_body = server.api_result(ref, '/api', 'application/json', body, now_ms=NOW_MS)
            got = json.loads(web_runtime.api(body.decode('utf-8')))
            self.assertEqual(got['status'], exp_status, payload)
            self.assertEqual(got['body'], exp_body, payload)

        b64 = base64.b64encode(make_docx()).decode('ascii')
        preview = json.loads(web_runtime.docx(b64))
        self.assertEqual(preview['status'], 200, preview)
        self.assertTrue(preview['body']['items'])

        bad = json.loads(web_runtime.docx('!!!not-base64!!!'))
        self.assertEqual(bad['status'], 400)
        huge = json.loads(web_runtime.docx(base64.b64encode(b'x' * 4_500_001).decode('ascii')))
        self.assertEqual(huge['status'], 400)
        self.assertIn('4.5 MB', huge['body']['error'])

    def test_two_stage_ai_replay_is_deterministic(self):
        cfg = ai_cfg()
        start_cmd = {
            'action': 'duel_start',
            'mode': 'free',
            'packIds': ['accounting_finance'],
            'count': 5,
            'opponentMode': 'ai',
            'aiConfig': cfg,
            'key': 'single-file-ai-key-01',
        }
        body = json.dumps(start_cmd, ensure_ascii=False).encode('utf-8')

        seen_transport = []

        def ref_transport(endpoint, headers, payload, timeout_sec, max_bytes):
            seen_transport.append((endpoint, payload))
            return fake_chat_dict(payload)

        ref = server.Store(self.base / 'ref.db', legacy_path=None, ai_transport=ref_transport)
        saved = (secrets.randbits, uuid.uuid4, ai_bridge._default_resolver)
        try:
            secrets.randbits = FrozenRandom(SEED).randbits
            uuid.uuid4 = web_runtime._FrozenRandom(SEED).uuid4
            ai_bridge._default_resolver = lambda host, port: [PUBLIC_IP]
            ref_status, ref_body = server.api_result(ref, '/api', 'application/json', body, now_ms=NOW_MS)
        finally:
            secrets.randbits, uuid.uuid4, ai_bridge._default_resolver = saved
        self.assertEqual(ref_status, 200, ref_body)
        self.assertEqual(ref_body['aiMeta']['fallback'], 0, ref_body['aiMeta'])

        web_runtime._dirty = True
        r1 = json.loads(web_runtime.request(body.decode('utf-8'), NOW_MS, SEED))
        self.assertEqual(r1['status'], 'pending', r1)
        self.assertEqual(r1['request']['kind'], 'resolve')
        self.assertEqual(r1['request']['host'], 'api.example.com')
        self.assertTrue(r1['dirty'], 'pending 中间态不应清空 dirty')

        outcomes = {'resolve': {'ok': True, 'ips': [PUBLIC_IP]}}
        r2 = json.loads(web_runtime.resume(body.decode('utf-8'), NOW_MS, SEED, json.dumps(outcomes)))
        self.assertEqual(r2['status'], 'pending', r2)
        self.assertEqual(r2['request']['kind'], 'chat')
        self.assertEqual(r2['request']['endpoint'], 'https://api.example.com/v1/chat/completions')
        self.assertTrue(r2['dirty'])
        # 冻结随机源下，重放抽到的题与第一次完全一致。
        self.assertEqual(r2['request']['payload'], seen_transport[0][1])
        self.assertEqual(r2['request']['headers']['Authorization'], 'Bearer sk-single-file-test')

        outcomes['chat'] = {'ok': True, 'body': json.dumps(fake_chat_dict(r2['request']['payload']), ensure_ascii=False)}
        r3 = json.loads(web_runtime.resume(body.decode('utf-8'), NOW_MS, SEED, json.dumps(outcomes)))
        self.assertEqual(r3['status'], 'done', r3)
        self.assertEqual(r3['httpStatus'], 200, r3['result'])
        self.assertTrue(r3['dirty'])
        self.assertEqual(r3['result']['aiMeta'], ref_body['aiMeta'])

        import sqlite3
        with closing(sqlite3.connect(ref.path)) as c1, closing(sqlite3.connect(web_runtime.DB_PATH)) as c2:
            s1 = json.loads(c1.execute('SELECT payload FROM duel_battles').fetchone()[0])
            s2 = json.loads(c2.execute('SELECT payload FROM duel_battles').fetchone()[0])
        self.assertEqual(s2['questions'], s1['questions'])
        self.assertEqual(s2['plans'], s1['plans'])
        self.assertEqual(s2['seed'], s1['seed'])
        self.assertFalse(json.loads(web_runtime.health())['dirty'])

    def test_doh_private_ip_rejected_before_chat_and_failure_falls_back(self):
        start_cmd = {
            'action': 'duel_start',
            'mode': 'free',
            'packIds': ['accounting_finance'],
            'count': 5,
            'opponentMode': 'ai',
            'aiConfig': ai_cfg(),
            'key': 'single-file-ai-key-02',
        }
        payload = json.dumps(start_cmd, ensure_ascii=False)
        r1 = json.loads(web_runtime.request(payload, NOW_MS, SEED))
        self.assertEqual(r1['status'], 'pending')
        # 公网域名被解析到环回地址：Python _check_ip 必须在发 chat 前拦下并降级。
        r2 = json.loads(web_runtime.resume(payload, NOW_MS, SEED, json.dumps({
            'resolve': {'ok': True, 'ips': ['127.0.0.1']},
        })))
        self.assertEqual(r2['status'], 'done', r2)
        self.assertEqual(r2['httpStatus'], 200)
        self.assertEqual(r2['result']['aiMeta']['fallback'], 5)
        self.assertIn('内网或环回', r2['result']['aiMeta']['reason'])

        fail_test = json.dumps({'action': 'ai_test', 'aiConfig': ai_cfg()}, ensure_ascii=False)
        t1 = json.loads(web_runtime.request(fail_test, NOW_MS, SEED))
        self.assertEqual(t1['status'], 'pending')
        t2 = json.loads(web_runtime.resume(fail_test, NOW_MS, SEED, json.dumps({
            'resolve': {'ok': False},
        })))
        self.assertEqual(t2['status'], 'done')
        self.assertEqual(t2['httpStatus'], 400)
        self.assertIn('无法解析 AI 接口域名', t2['result']['error'])

        chat_fail = json.dumps({'action': 'ai_test', 'aiConfig': ai_cfg()}, ensure_ascii=False)
        web_runtime.request(chat_fail, NOW_MS, SEED)
        c2 = json.loads(web_runtime.resume(chat_fail, NOW_MS, SEED, json.dumps({
            'resolve': {'ok': True, 'ips': [PUBLIC_IP]},
            'chat': {'ok': False, 'kind': 'http', 'status': 401},
        })))
        self.assertEqual(c2['status'], 'done')
        self.assertEqual(c2['httpStatus'], 400)
        self.assertIn('API 密钥', c2['result']['error'])
        self.assertNotIn('sk-single-file-test', json.dumps(c2, ensure_ascii=False))

