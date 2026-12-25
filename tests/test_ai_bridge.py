import hashlib
import json
import socket
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import ai_bridge
from ai_bridge import AIError, explain_answer, generate_moves, test_connection, validate_config


PUBLIC_IP = '8.8.8.8'


def public_resolver(host, port):
    return [PUBLIC_IP]


def public_cfg(**overrides):
    cfg = {
        'baseUrl': 'https://api.example.com/v1',
        'apiKey': 'sk-test-key',
        'model': 'test-model',
        'timeoutSec': 5,
        'allowLocal': False,
    }
    cfg.update(overrides)
    return cfg


def local_cfg(port, **overrides):
    cfg = {
        'baseUrl': f'http://127.0.0.1:{port}/v1',
        'apiKey': 'sk-local-secret-987',
        'model': 'local-model',
        'timeoutSec': 5,
        'allowLocal': True,
    }
    cfg.update(overrides)
    return cfg


def q_single(stem='1+1=?', answer='B'):
    return {
        'type': '单选',
        'topic': '算术',
        'points': 10,
        'stem': stem,
        'options': ['1', '2', '3', '4'],
        'answer': answer,
        'note': '内部解析绝密NOTE',
        'seconds': 20,
        'source': '内部来源绝密SRC',
        'partial': 0,
    }


class QuietServer(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True


class MockHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get('Content-Length', '0'))
        raw = self.rfile.read(length)
        state = self.server.state
        state['requests'].append(
            {'path': self.path, 'headers': dict(self.headers.items()), 'raw': raw, 'json': None}
        )
        try:
            state['requests'][-1]['json'] = json.loads(raw.decode('utf-8'))
        except (ValueError, UnicodeError):
            pass

        if self.path == '/v1/target':
            state['target_hits'] += 1

        behavior = state.get('routes', {}).get(self.path, state)
        delay = behavior.get('delay', 0)
        if delay:
            time.sleep(delay)
        status = behavior.get('status', 200)
        headers = dict(behavior.get('headers', {}))
        if status in (301, 302, 303, 307, 308):
            headers.setdefault('Location', '/v1/target')
        if 'raw' in behavior:
            body = behavior['raw']
        elif 'response' in behavior:
            body = json.dumps(behavior['response'], ensure_ascii=False).encode('utf-8')
        else:
            reply = behavior.get('reply', '{"answers":[{"key":"q1","answer":"B","seconds":3.5}]}')
            body = json.dumps({'choices': [{'message': {'content': reply}}]}, ensure_ascii=False).encode(
                'utf-8'
            )
        headers.setdefault('Content-Type', 'application/json')
        headers['Content-Length'] = str(len(body))
        try:
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass


class ServerCase(unittest.TestCase):
    def start_server(self, **behavior):
        server = QuietServer(('127.0.0.1', 0), MockHandler)
        state = {
            'requests': [],
            'target_hits': 0,
            'routes': {},
        }
        state.update(behavior)
        server.state = state
        thread = Thread(target=lambda: server.serve_forever(poll_interval=0.05), daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            thread.join(timeout=3)
            server.server_close()

        self.addCleanup(stop)
        return server.server_port, state


class ConfigSecurityTests(unittest.TestCase):
    def test_https_public_valid_and_endpoint_normalization(self):
        v = validate_config(
            public_cfg(baseUrl='https://api.example.com/v1/'), resolver=public_resolver
        )
        self.assertEqual(v['endpoint'], 'https://api.example.com/v1/chat/completions')
        self.assertEqual(v['apiKey'], 'sk-test-key')
        self.assertEqual(v['model'], 'test-model')
        self.assertEqual(v['timeoutSec'], 5)
        self.assertFalse(v['allowLocal'])
        v2 = validate_config(
            public_cfg(baseUrl='https://api.example.com/v1/chat/completions'),
            resolver=public_resolver,
        )
        self.assertEqual(v2['endpoint'], 'https://api.example.com/v1/chat/completions')

    def test_default_https_rejects_plain_http_even_public(self):
        with self.assertRaises(AIError):
            validate_config(
                public_cfg(baseUrl='http://8.8.8.8/v1'), resolver=public_resolver
            )

    def test_default_rejects_loopback_private_and_mixed_dns(self):
        for ips in (['127.0.0.1'], ['192.168.1.8'], ['10.1.2.3'], ['172.16.0.1'], ['::1'], ['fd12::1'],
                    [PUBLIC_IP, '10.0.0.9']):
            with self.subTest(ips=ips):
                with self.assertRaises(AIError):
                    validate_config(
                        public_cfg(baseUrl='https://rebind.example/v1'),
                        resolver=lambda host, port, ips=ips: ips,
                    )

    def test_metadata_linklocal_cgnat_and_mapped_blocked_always(self):
        bad_ips = [
            '169.254.169.254',
            '169.254.1.1',
            'fe80::1',
            '::ffff:169.254.169.254',
            '100.100.100.200',
            '100.64.0.1',
            '0.0.0.0',
            '::',
            '224.0.0.1',
            '255.255.255.255',
        ]
        for allow_local in (False, True):
            for ip in bad_ips:
                with self.subTest(ip=ip, allow_local=allow_local):
                    scheme = 'http' if allow_local else 'https'
                    with self.assertRaises(AIError):
                        validate_config(
                            public_cfg(
                                baseUrl=f'{scheme}://meta.example/v1', allowLocal=allow_local
                            ),
                            resolver=lambda host, port, ip=ip: [ip],
                        )
        with self.assertRaises(AIError):
            validate_config(public_cfg(baseUrl='http://169.254.169.254/v1', allowLocal=True))

    def test_allow_local_loopback_and_private_allowed(self):
        for url in (
            'http://127.0.0.1:11434/v1',
            'http://192.168.1.50:1234/v1',
            'http://10.0.0.5:8000/v1',
            'http://[::1]:11434/v1',
        ):
            with self.subTest(url=url):
                v = validate_config(public_cfg(baseUrl=url, allowLocal=True))
                self.assertTrue(v['allowLocal'])
                self.assertTrue(v['endpoint'].endswith('/chat/completions'))
        v = validate_config(
            public_cfg(baseUrl='http://localhost:11434/v1', allowLocal=True),
            resolver=lambda host, port: ['127.0.0.1', '::1'],
        )
        self.assertEqual(v['endpoint'], 'http://localhost:11434/v1/chat/completions')

    def test_allow_local_http_rejects_public_ip(self):
        with self.assertRaises(AIError):
            validate_config(
                public_cfg(baseUrl='http://8.8.8.8/v1', allowLocal=True),
                resolver=public_resolver,
            )

    def test_allow_local_string_false_cannot_bypass_type(self):
        with self.assertRaises(AIError):
            validate_config(
                public_cfg(baseUrl='http://127.0.0.1:11434/v1', allowLocal='false')
            )
        with self.assertRaises(AIError):
            validate_config(
                public_cfg(baseUrl='http://127.0.0.1:11434/v1', allowLocal='true')
            )

    def test_url_userinfo_fragment_query_backslash_bad_port_scheme_rejected(self):
        bad_urls = [
            'https://user:pass@api.example.com/v1',
            'https://api.example.com/v1#frag',
            'https://api.example.com/v1?api_key=abc',
            'https://api.example.com\\@127.0.0.1/v1',
            'https://api.example.com:99999/v1',
            'https://api.example.com:0/v1',
            'https://api.example.com:notaport/v1',
            'file:///etc/passwd',
            'ftp://api.example.com/v1',
            'https://api.example.com/v1 with space',
        ]
        for url in bad_urls:
            with self.subTest(url=url):
                with self.assertRaises(AIError):
                    validate_config(public_cfg(baseUrl=url), resolver=public_resolver)

    def test_api_key_crlf_and_length_rejected(self):
        for key in ('sk-abc\r\nX-Evil: 1', 'sk-abc\n', 'k' * 513, 12345):
            with self.subTest(key=repr(key)[:20]):
                with self.assertRaises(AIError):
                    validate_config(public_cfg(apiKey=key), resolver=public_resolver)
        v = validate_config(public_cfg(apiKey=''), resolver=public_resolver)
        self.assertEqual(v['apiKey'], '')

    def test_model_and_timeout_validation(self):
        for model in ('', '   ', 'm' * 121, 'bad\nmodel'):
            with self.subTest(model=model):
                with self.assertRaises(AIError):
                    validate_config(public_cfg(model=model), resolver=public_resolver)
        for timeout in (2, 21, True, float('nan'), float('inf'), '12'):
            with self.subTest(timeout=timeout):
                with self.assertRaises(AIError):
                    validate_config(public_cfg(timeoutSec=timeout), resolver=public_resolver)
        cfg = public_cfg()
        del cfg['timeoutSec']
        self.assertEqual(
            validate_config(cfg, resolver=public_resolver)['timeoutSec'], 12
        )

    def test_base_url_length_and_cfg_type(self):
        for cfg in (None, [], 'x', public_cfg(baseUrl=''), public_cfg(baseUrl='abc'),
                    public_cfg(baseUrl='https://'),
                    public_cfg(baseUrl='https://' + 'a' * 290 + '.example.com/v1')):
            with self.subTest(cfg=repr(cfg)[:40]):
                with self.assertRaises(AIError):
                    validate_config(cfg, resolver=public_resolver)

    def test_unresolvable_domain_raises_aierror(self):
        def broken_resolver(host, port):
            raise OSError('DNS down')

        with self.assertRaises(AIError) as cm:
            validate_config(public_cfg(), resolver=broken_resolver)
        self.assertNotIn('DNS down', str(cm.exception))
        with self.assertRaises(AIError):
            validate_config(public_cfg(), resolver=lambda h, p: [])


class RealHttpTransportTests(ServerCase):
    def test_auth_header_and_no_secret_answer_note_source_in_request(self):
        port, state = self.start_server(
            reply='{"answers":[{"key":"q1","answer":"绝密口令XYZ987","seconds":8}]}'
        )
        q = {
            'type': '填空',
            'topic': '保密',
            'points': 10,
            'stem': '填写演练暗号（答案不公开）',
            'options': [],
            'answer': '绝密口令XYZ987',
            'note': '绝密提示NOTE456',
            'seconds': 30,
            'source': '内部机密来源SRC',
            'rubric': [{'label': 'x', 'points': 10, 'accept': ['RUBRICSECRET']}],
        }
        moves, meta = generate_moves(
            local_cfg(port), [q]
        )
        self.assertEqual(meta, {'requested': 1, 'answered': 1, 'fallback': 0, 'reason': ''})
        uid = hashlib.sha256(
            json.dumps(
                [q['type'], q['stem'], q['options'], q['answer'], q['source']],
                ensure_ascii=False,
            ).encode('utf-8')
        ).hexdigest()[:24]
        self.assertIn(uid, moves)
        self.assertEqual(moves[uid]['answer'], '绝密口令XYZ987')
        self.assertEqual(len(state['requests']), 1)
        req = state['requests'][0]
        self.assertEqual(req['headers'].get('Authorization'), 'Bearer sk-local-secret-987')
        self.assertIn('application/json', req['headers'].get('Content-Type', ''))
        self.assertEqual(req['path'], '/v1/chat/completions')
        text = req['raw'].decode('utf-8')
        for secret in ('绝密口令XYZ987', '绝密提示NOTE456', '内部机密来源SRC', 'RUBRICSECRET'):
            self.assertNotIn(secret, text)
        self.assertIn('填写演练暗号（答案不公开）', text)
        self.assertIn('local-model', text)
        self.assertNotIn('temperature', req['json'])
        self.assertNotIn('response_format', req['json'])
        self.assertIn('max_tokens', req['json'])

    def test_no_authorization_header_when_key_empty(self):
        port, state = self.start_server()
        generate_moves(local_cfg(port, apiKey=''), [q_single()])
        self.assertIsNone(state['requests'][0]['headers'].get('Authorization'))

    def test_answer_normalization_and_seconds(self):
        port, _ = self.start_server(
            reply=json.dumps(
                {
                    'answers': [
                        {'key': 'q1', 'answer': 'c', 'seconds': 12.5},
                        {'key': 'q2', 'answer': 'ca', 'seconds': 'fast'},
                        {'key': 'q3', 'answer': '正确', 'seconds': -2},
                        {'key': 'q4', 'answer': '  周五  ', 'seconds': True},
                    ]
                },
                ensure_ascii=False,
            )
        )
        qs = [
            q_single(answer='C'),
            {
                'type': '多选', 'stem': '选AC', 'options': ['甲', '乙', '丙'],
                'answer': 'AC', 'points': 10, 'partial': 4,
            },
            {'type': '判断', 'stem': '判断', 'options': ['对', '错'], 'answer': '对', 'points': 10},
            {'type': '填空', 'stem': '星期', 'options': [], 'answer': '五~周五', 'points': 10},
        ]
        moves, meta = generate_moves(local_cfg(port), qs)
        self.assertEqual(meta['answered'], 4)
        self.assertEqual(meta['fallback'], 0)
        vals = [moves[ai_bridge._q_uid(q)] for q in qs]
        self.assertEqual(vals[0], {'answer': 'C', 'seconds': 12.5})
        self.assertEqual(vals[1], {'answer': 'AC', 'seconds': None})
        self.assertEqual(vals[2], {'answer': '对', 'seconds': None})
        self.assertEqual(vals[3], {'answer': '周五', 'seconds': None})

    def test_partial_invalid_and_missing_counted(self):
        port, _ = self.start_server(
            reply=json.dumps(
                {
                    'answers': [
                        {'key': 'q1', 'answer': 'B'},
                        {'key': 'q2', 'answer': 'Z'},
                        {'key': 'q3', 'answer': '长' * 301},
                        {'key': 'q99', 'answer': 'A'},
                    ]
                },
                ensure_ascii=False,
            )
        )
        qs = [
            q_single(answer='B'),
            q_single('第二题', 'A'),
            {'type': '填空', 'stem': '第三题', 'options': [], 'answer': '甲', 'points': 10},
        ]
        moves, meta = generate_moves(local_cfg(port), qs)
        self.assertEqual(len(moves), 1)
        self.assertEqual(meta['requested'], 3)
        self.assertEqual(meta['answered'], 1)
        self.assertEqual(meta['fallback'], 2)
        self.assertTrue(meta['reason'])

    def test_duplicate_key_first_valid_wins(self):
        port, _ = self.start_server(
            reply='{"answers":[{"key":"q1","answer":"Z"},{"key":"q1","answer":"C"},'
                  '{"key":"q1","answer":"A"}]}'
        )
        q = q_single(answer='C')
        moves, meta = generate_moves(local_cfg(port), [q])
        self.assertEqual(moves[ai_bridge._q_uid(q)]['answer'], 'C')
        self.assertEqual(meta['answered'], 1)

    def test_markdown_fence_and_prose_json_extraction(self):
        port, _ = self.start_server(
            reply='好的！先给你参考 {示例}：\n```json\n{"answers":[{"key":"q1","answer":"B"}]}\n```\n祝好'
        )
        q = q_single(answer='B')
        moves, meta = generate_moves(local_cfg(port), [q])
        self.assertEqual(moves[ai_bridge._q_uid(q)]['answer'], 'B')
        self.assertEqual(meta['fallback'], 0)

    def test_no_valid_answers_json_raises_aierror(self):
        for text in ('我没有答案', '{"foo": 1}', '{"answers": "nope"}', '{broken'):
            with self.subTest(text=text):
                port, _ = self.start_server(reply=text)
                with self.assertRaises(AIError):
                    generate_moves(local_cfg(port), [q_single()])

    def test_http_status_mappings_and_key_never_leaks_from_body(self):
        key = 'sk-super-private-key-XYZ'
        cases = [
            (401, 'API 密钥或接口权限不正确'),
            (403, 'API 密钥或接口权限不正确'),
            (429, 'AI 请求过于频繁或额度不足'),
            (500, 'AI 服务返回 HTTP 500'),
            (502, 'AI 服务返回 HTTP 502'),
        ]
        for status, expected in cases:
            with self.subTest(status=status):
                body = json.dumps({'error': f'bad key {key}'}).encode('utf-8')
                port, _ = self.start_server(status=status, raw=body)
                with self.assertRaises(AIError) as cm:
                    generate_moves(local_cfg(port, apiKey=key), [q_single()])
                self.assertEqual(str(cm.exception), expected)
                self.assertNotIn(key, str(cm.exception))

    def test_redirect_302_not_followed(self):
        port, state = self.start_server(status=302, raw=b'moved')
        with self.assertRaises(AIError) as cm:
            generate_moves(local_cfg(port), [q_single()])
        self.assertIn('跳转', str(cm.exception))
        self.assertEqual(state['target_hits'], 0)

    def test_redirect_307_not_followed(self):
        port, state = self.start_server(status=307, raw=b'moved')
        with self.assertRaises(AIError) as cm:
            generate_moves(local_cfg(port), [q_single()])
        self.assertIn('跳转', str(cm.exception))
        self.assertEqual(state['target_hits'], 0)

    def test_ipv4_mapped_loopback_blocked_without_allow_local(self):
        with self.assertRaises(AIError):
            validate_config(
                public_cfg(baseUrl='https://mapped.example/v1'),
                resolver=lambda h, p: ['::ffff:127.0.0.1'],
            )

    def test_oversized_response_rejected(self):
        port, _ = self.start_server(raw=b'x' * 1_000_100)
        with self.assertRaises(AIError) as cm:
            generate_moves(local_cfg(port), [q_single()])
        self.assertIn('过大', str(cm.exception))

    def test_bad_outer_json_and_content_shapes(self):
        cases = [
            {'raw': b'not-json'},
            {'raw': b'[1,2,3]'},
            {'response': {'choices': []}},
            {'response': {'choices': [{'message': {'content': None}}]}},
            {'response': {'choices': [{'message': {}}]}},
        ]
        for behavior in cases:
            with self.subTest(behavior=str(behavior)[:30]):
                port, _ = self.start_server(**behavior)
                with self.assertRaises(AIError):
                    generate_moves(local_cfg(port), [q_single()])

    def test_content_list_parts_supported(self):
        port, _ = self.start_server(
            response={
                'choices': [
                    {'message': {'content': [{'type': 'text', 'text': '{"answers":['},
                                             {'type': 'text', 'text': '{"key":"q1","answer":"B"}]}'}]}}
                ]
            }
        )
        q = q_single(answer='B')
        moves, _ = generate_moves(local_cfg(port), [q])
        self.assertEqual(moves[ai_bridge._q_uid(q)]['answer'], 'B')

    def test_http_read_timeout_is_bounded_and_safe(self):
        port, _ = self.start_server(delay=1.0)
        start = time.monotonic()
        with self.assertRaises(AIError) as cm:
            ai_bridge._http_json(
                f'http://127.0.0.1:{port}/v1/chat/completions',
                {'Content-Type': 'application/json'},
                {'model': 'm', 'messages': [], 'max_tokens': 16},
                0.25,
                1_000_000,
            )
        elapsed = time.monotonic() - start
        self.assertIn('超时', str(cm.exception))
        self.assertLess(elapsed, 0.95)

    def test_generate_moves_timeout_with_validated_minimum_timeout(self):
        port, _ = self.start_server(delay=3.4)
        with self.assertRaises(AIError) as cm:
            generate_moves(local_cfg(port, timeoutSec=3), [q_single()])
        self.assertIn('超时', str(cm.exception))

    def test_connection_refused_raises_safe_aierror(self):
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
        sock.close()
        key = 'sk-refused-secret-123'
        with self.assertRaises(AIError) as cm:
            generate_moves(local_cfg(port, apiKey=key, timeoutSec=3), [q_single()])
        self.assertNotIn(key, str(cm.exception))
        self.assertIsInstance(cm.exception, ValueError)


class InjectedTransportAndFeatureTests(unittest.TestCase):
    def test_transport_protocol_and_payload_minimal_fields(self):
        calls = []

        def fake_transport(endpoint, headers, payload, timeout_sec, max_bytes):
            calls.append((endpoint, headers, payload, timeout_sec, max_bytes))
            return {
                'choices': [{'message': {'content': '{"answers":[{"key":"q1","answer":"B"}]}'}}]
            }

        q = q_single(answer='B')
        moves, meta = generate_moves(
            public_cfg(), [q], transport=fake_transport, resolver=public_resolver
        )
        self.assertEqual(len(calls), 1)
        endpoint, headers, payload, timeout_sec, max_bytes = calls[0]
        self.assertEqual(endpoint, 'https://api.example.com/v1/chat/completions')
        self.assertEqual(headers.get('Authorization'), 'Bearer sk-test-key')
        self.assertEqual(timeout_sec, 5)
        self.assertEqual(max_bytes, 1_000_000)
        self.assertEqual(set(payload), {'model', 'messages', 'max_tokens'})
        self.assertEqual(meta['answered'], 1)
        self.assertIn(ai_bridge._q_uid(q), moves)

    def test_transport_exceptions_redact_key_and_wrap_unexpected(self):
        key = 'sk-ultra-secret-key'

        def raises_ai(endpoint, headers, payload, timeout_sec, max_bytes):
            raise AIError(f'自定义错误包含 {key}')

        with self.assertRaises(AIError) as cm:
            generate_moves(
                public_cfg(apiKey=key),
                [q_single()],
                transport=raises_ai,
                resolver=public_resolver,
            )
        self.assertNotIn(key, str(cm.exception))
        self.assertIn('***', str(cm.exception))

        def raises_runtime(endpoint, headers, payload, timeout_sec, max_bytes):
            raise RuntimeError(f'crash with {key}')

        with self.assertRaises(AIError) as cm2:
            generate_moves(
                public_cfg(apiKey=key),
                [q_single()],
                transport=raises_runtime,
                resolver=public_resolver,
            )
        self.assertNotIn(key, str(cm2.exception))

    def test_test_connection_success_max_tokens_and_missing_content(self):
        calls = []

        def fake_transport(endpoint, headers, payload, timeout_sec, max_bytes):
            calls.append(payload)
            return {'choices': [{'message': {'content': '{"ok":true}'}}]}

        result = test_connection(
            public_cfg(), transport=fake_transport, resolver=public_resolver
        )
        self.assertTrue(result['ok'])
        self.assertEqual(result['model'], 'test-model')
        self.assertIsInstance(result['latencyMs'], int)
        self.assertGreaterEqual(result['latencyMs'], 0)
        self.assertEqual(calls[0]['max_tokens'], 16)

        def missing_content(endpoint, headers, payload, timeout_sec, max_bytes):
            return {'choices': [{'message': {}}]}

        with self.assertRaises(AIError):
            test_connection(
                public_cfg(), transport=missing_content, resolver=public_resolver
            )

    def test_explain_answer_sends_reference_and_truncates(self):
        captured = []

        def fake_transport(endpoint, headers, payload, timeout_sec, max_bytes):
            captured.append(payload)
            return {'choices': [{'message': {'content': '  因为题干限定双签，所以要先复核。  '}}]}

        q = {
            'type': '单选', 'stem': '双签后才能归档，下一步？',
            'options': ['归档', '复核', '销毁'], 'answer': 'B',
        }
        text = explain_answer(
            public_cfg(), q, 'A', transport=fake_transport, resolver=public_resolver
        )
        self.assertEqual(text, '因为题干限定双签，所以要先复核。')
        joined = json.dumps(captured[0], ensure_ascii=False)
        self.assertIn('双签后才能归档', joined)
        self.assertIn('复核', joined)
        self.assertEqual(captured[0]['max_tokens'], 400)

        def long_transport(endpoint, headers, payload, timeout_sec, max_bytes):
            return {'choices': [{'message': {'content': '讲' * 2000}}]}

        long_text = explain_answer(
            public_cfg(), q, 'A', transport=long_transport, resolver=public_resolver
        )
        self.assertEqual(len(long_text), 1200)

        def blank_transport(endpoint, headers, payload, timeout_sec, max_bytes):
            return {'choices': [{'message': {'content': '   '}}]}

        with self.assertRaises(AIError):
            explain_answer(
                public_cfg(), q, 'A', transport=blank_transport, resolver=public_resolver
            )

    def test_questions_length_validation(self):
        with self.assertRaises(AIError):
            generate_moves(
                public_cfg(), [], transport=lambda *a: {}, resolver=public_resolver
            )


if __name__ == '__main__':
    unittest.main()
