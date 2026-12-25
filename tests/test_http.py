import http.client
import json
import socket
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

import server
from server import serve
from tests.test_word import docx


class BrowserEntry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.httpd = serve(0, Path(tmp.name) / 'local.db')
        cls.addClassCleanup(cls.httpd.server_close)
        cls.addClassCleanup(cls.httpd.shutdown)
        Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.url = f'http://127.0.0.1:{cls.httpd.server_port}'

    def request(self, cmd, expected=200, origin=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.httpd.server_port, timeout=3)
        try:
            conn.request(
                'POST',
                '/api',
                json.dumps(cmd),
                {'Content-Type': 'application/json', 'Origin': origin or self.url},
            )
            response = conn.getresponse()
            payload = json.loads(response.read())
            self.assertEqual(response.status, expected, payload.get('error'))
            return payload
        finally:
            conn.close()

    def test_entry(self):
        for route in ('/', '/study.html', '/style.css', '/app.js', '/duel.js', '/duel.css'):
            with urlopen(self.url + route, timeout=4) as response:
                self.assertTrue(response.read().strip())

    def test_html_connection_check_has_no_personal_data(self):
        conn = http.client.HTTPConnection('127.0.0.1', self.httpd.server_port, timeout=3)
        self.addCleanup(conn.close)
        conn.request('GET', '/health', headers={'Origin': 'null'})
        response = conn.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader('Access-Control-Allow-Origin'), 'null')
        self.assertEqual(json.loads(response.read()), {'service': 'ExamDuel'})
        for route, origin in (('/health', 'https://example.com'), ('/app.js', 'null')):
            conn.request('GET', route, headers={'Origin': origin})
            response = conn.getresponse()
            self.assertEqual(response.status, 404)
            self.assertIsNone(response.getheader('Access-Control-Allow-Origin'))
            response.read()
        self.request({'action': 'list'}, 403, 'null')

    def test_repeated_launch_reuses_database_and_opens_practice(self):
        with patch('server.webbrowser.open') as browser:
            server.launch(self.httpd.server_port, self.httpd.store.path, open_browser=True)
            browser.assert_called_once_with(self.url + '/#home')
            browser.reset_mock()
            server.launch(self.httpd.server_port, self.httpd.store.path, open_browser=False)
            browser.assert_not_called()

    def test_fallback_port_and_separate_database(self):
        with TemporaryDirectory() as tmp:
            db = Path(tmp) / '其他题库.db'
            primary = self.httpd.server_port
            instance, port = server.listen(primary, db)
            self.assertNotEqual(port, primary)
            with instance:
                thread = Thread(target=instance.serve_forever, daemon=True)
                thread.start()
                try:
                    self.assertEqual(server.listen(primary, db), (None, port))
                    self.assertEqual(instance.store.call({'action': 'list'})['projects'], [])
                finally:
                    instance.shutdown()
                    thread.join()
            with socket.socket() as busy:
                busy.bind(('127.0.0.1', 0))
                occupied = busy.getsockname()[1]
                instance, port = server.listen(occupied, db)
                with instance:
                    self.assertNotEqual(occupied, port)

    def test_automatic_port_is_browser_friendly(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / '自动端口.db'
            with patch('server.serve', wraps=serve) as bind:
                instance, port = server.listen(0, path)
            with instance:
                self.assertGreaterEqual(bind.call_args.args[0], 49152)
                self.assertEqual(instance.server_port, port)
                self.assertLessEqual(port, 65535)

    def test_simultaneous_launch_when_primary_is_busy(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / '同时打开.db'
            primary = self.httpd.server_port
            probe = server.running
            together = Barrier(2, timeout=5)

            def check_port(port, db):
                if port == primary:
                    together.wait()
                return probe(port, db)

            def start():
                instance, active = server.listen(primary, path)
                if instance:
                    Thread(target=instance.serve_forever, daemon=True).start()
                return instance, active

            with patch('server.running', side_effect=check_port), ThreadPoolExecutor(2) as pool:
                jobs = [pool.submit(start) for _ in range(2)]
                results = [job.result() for job in jobs]
            servers = [instance for instance, _ in results if instance]
            try:
                self.assertEqual(len(servers), 1)
                self.assertEqual(results[0][1], results[1][1])
                self.assertTrue(probe(results[0][1], path))
            finally:
                for instance in servers:
                    instance.shutdown()
                    instance.server_close()

    def test_open_on_fallback_after_primary_is_released(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / '练习.db'
            with serve(0, Path(tmp) / '另一份.db') as occupied:
                primary = occupied.server_port
                Thread(target=occupied.serve_forever, daemon=True).start()
                try:
                    instance, active = server.listen(primary, path)
                finally:
                    occupied.shutdown()
            with instance:
                Thread(target=instance.serve_forever, daemon=True).start()
                try:
                    existing, port = server.listen(primary, path)
                    if existing:
                        existing.server_close()
                    self.assertIsNone(existing)
                    self.assertEqual(port, active)
                finally:
                    instance.shutdown()

    def test_optional_explanation_is_local_by_default_and_obeys_visibility(self):
        result = self.request(dict(action='create', name='补充讲解', sample='unit', limit=60, goal=85))
        project = result['id']
        query = dict(action='ai_explain', id=project, index=0)
        self.request(query, 400)
        self.request(dict(action='start', id=project, rev=0, key='open', mode='续卷'))
        self.request(dict(action='skip', id=project, rev=1, key='skip'))
        self.request(query, 400)
        shown = self.request(dict(action='reveal', id=project, rev=2, key='show', index=0))
        self.assertEqual(self.request(query), dict(available=False, explanation=''))
        with patch.object(self.httpd.store, 'ai_explainer', return_value='补充说明') as provider:
            self.request(dict(action='explain', id=project, index=0))
            provider.assert_not_called()
            self.assertEqual(self.request(query), dict(available=True, explanation='补充说明'))
            provider.assert_called_once()
            self.assertEqual(provider.call_args.args[0]['answer'], 'B')
            self.assertNotIn('attempts', provider.call_args.args[0])
            self.assertEqual(self.request(dict(action='load', id=project))['rev'], shown['rev'])
            self.request(dict(action='end', id=project, rev=3, key='end'))
            self.request(dict(action='start', id=project, rev=4, key='mock', mode='模考'))
            self.request(query, 400)
            provider.assert_called_once()

    def test_skip_reveal_retry_and_mock_isolation(self):
        data = self.request(dict(action='create', name='跳过再练', sample='unit', limit=60, goal=85))
        project = data['id']
        self.request(dict(action='start', mode='续卷', id=project, rev=0, key='first'))
        skipped = self.request(dict(action='skip', id=project, rev=1, key='skip'))
        self.assertNotIn('reference', skipped['attempts'][0])
        query = dict(action='explain', id=project, index=0)
        self.request(query, 400)
        reveal = dict(action='reveal', id=project, index=0, rev=2, key='show')
        for index in (-1, True, '0', 1):
            self.request({**reveal, 'index': index}, 400)
        shown = self.request(reveal)
        self.assertEqual(self.request(reveal)['rev'], shown['rev'])
        self.request({**reveal, 'key': 'old-tab'}, 409)
        self.assertEqual(len(shown['attempts']), 1)
        a = shown['attempts'][0]
        self.assertTrue(a['skip'])
        self.assertIsNone(a['score'])
        self.assertEqual(a['reference'], 'B')
        self.assertEqual(shown['summary']['weak'][0]['independent_at'], a['revealed_at'] + 21600)
        self.assertIn('explanation', self.request(query))
        self.request(dict(action='regrade', id=project, index=0, score=10, reason='跳过', rev=3, key='grade'), 400)
        retry = dict(action='retry', id=project, index=0, rev=3, key='retry')
        self.request(retry)
        self.assertEqual(self.request(retry)['rev'], 4)
        self.request(dict(action='end', id=project, rev=4, key='leave'))
        mock = self.request(dict(action='start', id=project, mode='模考', rev=5, key='test'))
        self.assertEqual(mock['attempts'], [])
        self.request(query, 400)
        for action in ('reveal', 'retry'):
            self.request(dict(action=action, id=project, index=0, rev=6, key='blocked'), 400)
        saved = self.request(dict(action='submit', id=project, confidence='纯蒙的', answer='', rev=6, key='blank'))
        self.assertEqual(saved['attempts'], [])
        result = self.request(dict(action='end', id=project, rev=7, key='finish'))
        self.assertEqual(result['attempts'][1]['reference'], 'B')
        self.assertEqual(result['attempts'][1]['score'], 0)

    def test_open_only_registered_original_pdf(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / '教材'
            folder.mkdir()
            original = folder / '例题.pdf'
            original.write_bytes(b'%PDF-1.5\nsample')
            with patch('wiki_builder.pdf_pages', return_value=[(1, '题目', 'text')]):
                library = self.request(dict(action='wiki_create', path=str(folder)))['id']
            files = self.request(dict(action='wiki', library=library))['files']
            file = next(f for f in files if f.startswith('sources/'))

            def get_pdf(entry):
                return urlopen(self.url + '/wiki-pdf?' + urlencode(dict(library=library, file=entry)))

            with get_pdf(file) as response:
                self.assertEqual(response.headers.get_content_type(), 'application/pdf')
                self.assertEqual(response.read(), original.read_bytes())
            for bad in ['../例题.pdf', 'index.md', 'sources/其他.md']:
                with self.assertRaises(HTTPError) as caught:
                    get_pdf(bad)
                self.assertEqual(caught.exception.code, 404)
            manifest = folder / 'wiki' / '.wiki-cache.json'
            data = json.loads(manifest.read_text('utf8'))
            data['files'][0]['path'] = '../越界.pdf'
            manifest.write_text(json.dumps(data), 'utf8')
            (folder.parent / '越界.pdf').write_bytes(original.read_bytes())
            with self.assertRaises(HTTPError) as caught:
                get_pdf(file)
            self.assertEqual(caught.exception.code, 404)

    def test_word_preview_is_local_and_read_only(self):
        before = self.request({'action': 'list'})
        for body, origin, expected in [
            (docx(), 'https://invalid.example', 403),
            (b'broken', self.url, 400),
            (docx(), self.url, 200),
        ]:
            with self.subTest(expected=expected):
                conn = http.client.HTTPConnection('127.0.0.1', self.httpd.server_port, timeout=3)
                try:
                    headers = {'Content-Type': 'application/octet-stream', 'Origin': origin}
                    conn.request('POST', '/api/docx', body, headers)
                    res = conn.getresponse()
                    data = json.loads(res.read())
                    self.assertEqual(res.status, expected)
                    if expected == 200:
                        self.assertEqual(data['total'], 5)
                        self.assertIn('5|2%', data['prior'])
                finally:
                    conn.close()
        self.assertEqual(self.request({'action': 'list'}), before)

    def test_second_process_cannot_bind_active_port(self):
        with TemporaryDirectory() as tmp, self.assertRaises(OSError):
            with serve(self.httpd.server_port, Path(tmp) / 'other.db'):
                pass

    def test_brief_draft_and_exam_redaction(self):
        data = self.request(
            dict(action='create', sample='unit', name='考前短练', goal=85, limit=60, prior='1|B|很确定')
        )
        data = self.request(dict(action='start', mode='模考', id=data['id'], rev=0, key='mock'))
        self.assertEqual(data['attempts'], [])
        self.assertNotIn('answers', data['run'])
        draft = self.request(
            dict(action='draft', id=data['id'], answer='A', rev=1, key='draft', brief=True)
        )
        self.assertEqual(draft, {'rev': 2, 'draft': 'A'})
        data = self.request(dict(action='end', id=data['id'], rev=2, key='end'))
        self.assertTrue(data['attempts'][1]['correction'])
        self.assertEqual(data['attempts'][1]['score'], 0)
        self.assertEqual(data['summary']['earned'], 10)
        self.assertEqual(len(data['exams']), 1)

    def test_local_only_and_invalid_inputs(self):
        self.request({'action': 'list'}, 403, 'https://invalid.example')
        self.request({'action': 'preview', 'text': '题目不完整'}, 400)
        self.request({'action': 'wiki', 'file': '../raw/notes.md'}, 400)

    def test_preview_and_paper_submission(self):
        preview = self.request(dict(action='preview', sample='unit'))
        self.assertEqual(preview['total'], 100)
        data = self.request(dict(action='create', sample='unit', name='单位样卷', goal=85, limit=60))
        for n, change in enumerate(
            [dict(action='start', mode='续卷'), dict(action='submit', answer='B', confidence='纯蒙的')]
        ):
            data = self.request(dict(**change, id=data['id'], rev=data['rev'], key=str(n)))
        self.assertEqual(data['summary']['earned'], 10)
        self.assertEqual(data['summary']['verified'], 0)
        self.assertEqual(data['attempts'][0]['cause'], '拿不准')
        self.assertNotIn('answer', data['items'][1])

    def test_one_thousand_questions(self):
        text = '\n'.join(f'判断|流程|1|第 {i} 条是否有效||对' for i in range(1000))
        data = self.request(dict(action='create', name='大题库', text=text, limit=600, goal=700))
        data = self.request(
            dict(action='start', mode='快练', seconds=300, id=data['id'], key='start', rev=data['rev'])
        )
        self.assertEqual(len(data['run']['ids']), 3)
        data = self.request(
            dict(
                action='submit',
                answer='对',
                confidence='很确定',
                id=data['id'],
                key='ans',
                rev=data['rev'],
            )
        )
        self.assertEqual(data['summary']['first_correct'], 1)
