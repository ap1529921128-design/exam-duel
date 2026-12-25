import http.client
import json
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time
import unittest
import uuid

import ai_bridge
import bank
import question_packs
from explain import question_key
from server import Conflict, Store, serve


def write_rows(n):
    return '\n'.join(
        f'单选|测试分类{i % 2}|10|第{i}道测试题的选项是什么？|甲/乙/丙/丁|A|测试解析|20'
        for i in range(n)
    )


class DuelServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.db_path = self.work / 'game.db'
        self.legacy_path = self.work / 'legacy' / 'personal.db'
        self.now_ms = 1_800_000_000_000
        self.ai_handler = None
        self.store = self.make_store()

    def make_store(self, transport=None):
        def default_transport(endpoint, headers, payload, timeout_sec, max_bytes):
            raw = payload['messages'][-1]['content']
            keys = re.findall(r'"key"\s*:\s*"(q\d+)"', raw)
            keys = list(dict.fromkeys(keys))
            return {'choices': [{'message': {'content': json.dumps({
                'answers': [{'key': k, 'answer': 'A', 'seconds': 12} for k in keys]
            })}}]}

        def wrapper(*args):
            if self.ai_handler:
                return self.ai_handler(*args)
            return default_transport(*args)

        return Store(
            self.db_path, ai_transport=transport or wrapper, legacy_path=self.legacy_path
        )

    def call(self, action, now_ms=None, **fields):
        if action == 'duel_start' and 'key' not in fields:
            fields['key'] = uuid.uuid4().hex
        cmd = {'action': action, **fields}
        return self.store.call(cmd, now_ms=self.now_ms if now_ms is None else now_ms)

    def start(self, **overrides):
        cfg = dict(
            action='duel_start', mode='free', packIds=['accounting_finance'], count=5,
            opponentMode='standard', assist='standard', key=uuid.uuid4().hex,
        )
        cfg.update(overrides)
        return self.store.call(cfg, now_ms=self.now_ms)

    def db_state(self, battle_id):
        con = sqlite3.connect(self.db_path)
        try:
            row = con.execute('SELECT payload, revision FROM duel_battles WHERE id=?', (battle_id,)).fetchone()
            self.assertIsNotNone(row)
            return json.loads(row[0]), row[1]
        finally:
            con.close()

    def standard_for_current(self, battle_id):
        s, _ = self.db_state(battle_id)
        q = s['questions'][s['roundIndex']]
        if q.get('rubric'):
            return '。'.join(step['accept'][0] for step in q['rubric'])
        return q['answer'].split('~')[0] if q['type'] == '填空' else q['answer']

    def wrong_for_current(self, battle_id):
        s, _ = self.db_state(battle_id)
        q = s['questions'][s['roundIndex']]
        if q['type'] == '判断':
            return '对' if q['answer'] == '错' else '错'
        if q['type'] == '单选':
            return 'B' if q['answer'] != 'B' else 'A'
        if q['type'] == '多选':
            return 'A' if 'A' not in q['answer'] else 'B'
        return '绝对不可能的答案XYZ'

    def step_battle(self, battle_id, correct=True, advance=True, elapsed_ms=4000, answer=None):
        b = self.call('duel_load', id=battle_id)['battle']
        if b['phase'] == 'feedback':
            if not advance:
                return b
            return self.call(
                'duel_next', id=battle_id, rev=b['revision'], round=b['roundIndex']
            )['battle']
        self.assertEqual(b['phase'], 'question')
        self.now_ms += elapsed_ms
        value = (self.standard_for_current(battle_id) if correct else self.wrong_for_current(battle_id)) if answer is None else answer
        out = self.call(
            'duel_submit', id=battle_id, rev=b['revision'], round=b['roundIndex'],
            answer=value, now_ms=self.now_ms,
        )
        if advance and out['battle']['phase'] == 'feedback':
            out = self.call(
                'duel_next', id=battle_id, rev=out['battle']['revision'], round=out['battle']['roundIndex'],
                now_ms=self.now_ms + 100,
            )
        return out

    def finish_battle(self, battle_id, correct=True):
        cur = None
        for _ in range(40):
            cur = self.call('duel_load', id=battle_id)['battle']
            if cur['phase'] == 'finished':
                return cur
            self.step_battle(battle_id, correct=correct)
        self.fail('对战未在合理题数内结束')

    def test_bootstrap_profile_catalog_and_redaction(self):
        data = self.call('duel_bootstrap')
        self.assertEqual(data['profile']['rating'], 1200)
        self.assertEqual(data['profile']['nickname'], '小舟')
        self.assertIsNone(data['activeBattle'])
        self.assertEqual(sum(p['questionCount'] for p in data['packs']), 136)
        self.assertEqual(
            [p['id'] for p in data['packs']],
            ['accounting_finance', 'speed_logic', 'world_capital', 'world_flag', 'world_trivia'],
        )
        self.assertEqual(len(data['chapters']), 5)
        self.assertTrue(data['chapters'][0]['unlocked'])
        self.assertFalse(data['chapters'][1]['unlocked'])
        for pack in data['packs']:
            for key in ('answer', 'note', 'source', 'questions'):
                self.assertNotIn(key, pack)
        b = self.start()['battle']
        raw = json.dumps(b, ensure_ascii=False)
        self.assertNotIn('bossAnswer', raw)
        self.assertNotIn('answer', b['question'])
        self.assertNotIn('note', b['question'])

    def test_full_rated_battle_rewards_and_restart_persistence(self):
        bid = self.start()['battle']['id']
        done = self.finish_battle(bid, correct=True)
        self.assertEqual(done['phase'], 'finished')
        self.assertIn(done['result']['outcome'], ('win', 'draw'))
        self.assertTrue(done['rated'])
        out = self.call('duel_next', id=bid, rev=done['revision'], round=done['roundIndex'], key='after-finish')
        self.assertEqual(out['profile']['stats']['played'], 1)
        self.assertEqual(out['profile']['stats']['won'] + out['profile']['stats']['drawn'], 1)
        self.assertIn('first_win', out['profile']['badges'])
        reopened = Store(self.db_path, legacy_path=self.legacy_path)
        profile = reopened.call({'action': 'duel_bootstrap'}, now_ms=self.now_ms + 1000)['profile']
        self.assertEqual(profile['stats']['played'], out['profile']['stats']['played'])
        self.assertEqual(profile['rating'], out['profile']['rating'])
        self.assertIsNone(reopened.call({'action': 'duel_bootstrap'}, now_ms=self.now_ms)['activeBattle'])

    def test_idempotency_same_key_and_stale_round_no_double_apply(self):
        b = self.start()['battle']
        key = 'fixed-submit-key-123456'
        cmd = dict(
            action='duel_submit', id=b['id'], rev=b['revision'], round=0,
            answer='A', key=key,
        )
        first = self.store.call(cmd, now_ms=self.now_ms + 2000)
        second = self.store.call(cmd, now_ms=self.now_ms + 2000)
        self.assertEqual(first['battle']['revision'], second['battle']['revision'])
        self.assertEqual(len(second['battle']['history']), 1)
        with self.assertRaises(Conflict):
            self.store.call({**cmd, 'answer': 'B'}, now_ms=self.now_ms + 2000)
        with self.assertRaises(Conflict):
            self.store.call({**cmd, 'key': 'other-key-abcdef'}, now_ms=self.now_ms + 2000)
        if first['battle']['phase'] == 'feedback':
            nxt = self.call('duel_next', id=b['id'], rev=first['battle']['revision'], round=0)['battle']
            self.assertEqual(nxt['roundIndex'], 1)
            rev = nxt['revision']
            hp = (nxt['playerHp'], nxt['bossHp'])
            stale = self.call('duel_next', id=b['id'], rev=rev, round=0)
            self.assertEqual(stale['battle']['revision'], rev)
            self.assertEqual(stale['battle']['roundIndex'], 1)
            stale_submit = self.call('duel_submit', id=b['id'], rev=rev, round=0, answer='A')
            self.assertEqual(stale_submit['battle']['revision'], rev)
            self.assertEqual((stale_submit['battle']['playerHp'], stale_submit['battle']['bossHp']), hp)

    def test_pause_without_rev_idempotent_and_resume_keeps_remaining_time(self):
        b = self.start()['battle']
        self.now_ms += 5000
        p1 = self.store.call({'action': 'duel_pause', 'id': b['id']}, now_ms=self.now_ms)['battle']
        self.assertTrue(p1['paused'])
        p2 = self.store.call({'action': 'duel_pause', 'id': b['id']}, now_ms=self.now_ms + 10)['battle']
        self.assertEqual(p1['revision'], p2['revision'])
        remaining = p1['roundState']['remainingMs']
        self.now_ms += 120_000
        with self.assertRaises(ValueError):
            self.call('duel_submit', id=b['id'], rev=p1['revision'], answer='A', round=0)
        resumed = self.call('duel_resume', id=b['id'], rev=p1['revision'])['battle']
        self.assertFalse(resumed['paused'])
        self.assertLessEqual(abs(resumed['roundState']['remainingMs'] - remaining), 50)

    def test_interruption_recovery_after_heartbeat_gap(self):
        b = self.start()['battle']
        self.call('duel_ping', id=b['id'])
        self.now_ms += 11_000
        loaded = self.call('duel_load', id=b['id'])['battle']
        self.assertTrue(loaded['paused'])
        self.assertIn('中断', loaded['pauseReason'])
        self.assertGreater(loaded['roundState']['remainingMs'], 0)

    def test_active_battle_conflict_and_start_key_replay(self):
        key = 'start-idempotency-key-001'
        first = self.start(key=key)['battle']
        replay = self.start(key=key)['battle']
        self.assertEqual(first['id'], replay['id'])
        with self.assertRaises(Conflict) as ctx:
            self.start(key=uuid.uuid4().hex)
        self.assertEqual(ctx.exception.extra.get('battleId'), first['id'])
        ended = self.call('duel_concede', id=first['id'], rev=first['revision'])['battle']
        self.assertEqual(ended['phase'], 'finished')
        self.assertIsNone(self.call('duel_bootstrap')['activeBattle'])

    def test_story_progression_lock_and_unlock_all(self):
        with self.assertRaises(ValueError):
            self.start(mode='story', chapterId='ch2')
        self.start(mode='story', chapterId='ch1', opponentMode='standard')
        active = self.call('duel_bootstrap')['activeBattle']
        done = self.finish_battle(active['id'], correct=True)
        profile = self.call('duel_bootstrap')['profile']
        if done['result']['outcome'] == 'win':
            self.assertTrue(profile['story']['cleared'].get('ch1'))
            self.assertEqual(profile['story']['unlockedChapter'], 2)
        else:
            self.call('duel_concede', id=active['id'], rev=done['revision'])
        p = self.call('duel_update_profile', rev=profile['revision'], storyFlags={'unlockAll': True})['profile']
        self.assertTrue(p['story']['unlockAll'])
        chapters = self.call('duel_bootstrap')['chapters']
        self.assertTrue(all(c['unlocked'] for c in chapters))
        with self.assertRaises(Conflict):
            self.call('duel_update_profile', rev=profile['revision'], nickname='旧页面')

    def test_wrongbook_revenge_mastery_and_study_bridge(self):
        fresh = self.call('duel_bootstrap')
        self.assertEqual(fresh['profile']['unmasteredCount'], 0)
        with self.assertRaises(ValueError):
            self.start(mode='revenge')
        with self.assertRaises(ValueError):
            self.call('duel_sync_wrong_study')
        b = self.start(assist='untimed')['battle']
        for _ in range(5):
            cur = self.call('duel_load', id=b['id'])['battle']
            if cur['phase'] == 'finished':
                break
            self.step_battle(b['id'], correct=False, advance=True)
        profile = self.call('duel_bootstrap')['profile']
        self.assertGreater(profile['unmasteredCount'], 0)
        cur = self.call('duel_load', id=b['id'])['battle']
        if cur['phase'] != 'finished':
            self.call('duel_concede', id=b['id'], rev=cur['revision'])
        synced = self.call('duel_sync_wrong_study')
        again = self.call('duel_sync_wrong_study')
        self.assertEqual(synced['projectId'], again['projectId'])
        self.assertTrue(again['reused'])
        project = self.call('load', id=synced['projectId'])
        self.assertGreaterEqual(len(project['items']), 1)
        rv = self.start(mode='revenge', count=15)['battle']
        cur = None
        for _ in range(40):
            cur = self.call('duel_load', id=rv['id'])['battle']
            if cur['phase'] == 'finished':
                break
            self.step_battle(rv['id'], correct=True)
        self.assertEqual(cur['phase'], 'finished')

    def test_study_pack_and_project_questions_to_duel(self):
        made = self.call('duel_study_pack', packId='accounting_finance')
        again = self.call('duel_study_pack', packId='accounting_finance')
        self.assertTrue(again['reused'])
        study = self.call('load', id=made['projectId'])
        self.assertEqual(len(study['items']), 36)
        self.assertNotIn('answer', study['items'][0])
        boot = self.call('duel_bootstrap')
        pmeta = next(p for p in boot['projects'] if p['id'] == made['projectId'])
        self.assertGreater(pmeta['eligibleCount'], 10)
        b = self.start(projectId=made['projectId'], packIds=None, count=5)['battle']
        self.assertEqual(b['totalRounds'], 5)
        small = self.call('create', name='超小试卷', text=write_rows(4), limit=24, goal=34)
        with self.assertRaises(ValueError) as ctx:
            self.start(projectId=small['id'], packIds=None, count=5)
        self.assertIn('4', str(ctx.exception))

    def build_legacy_db(self):
        self.legacy_path.parent.mkdir(parents=True, exist_ok=True)
        legacy_store = Store(self.legacy_path)
        p1 = legacy_store.call(dict(action='create', sample='unit', name='单位旧卷', limit=60, goal=85), now=1000)
        legacy_store.call(dict(action='create', name='同名卷', text=write_rows(5), limit=30, goal=40), now=1001)
        legacy_store.call(dict(action='create', name='同名卷', text=write_rows(6), limit=36, goal=45), now=1002)
        legacy_store.call(dict(action='start', id=p1['id'], rev=0, mode='续卷', key='s'), now=1010)
        lib_dir = self.work / '资料库'
        folder = lib_dir / 'wiki'
        folder.mkdir(parents=True)
        (folder / 'index.md').write_text('# 测试', encoding='utf-8')
        con = sqlite3.connect(self.legacy_path)
        con.execute('PRAGMA journal_mode=WAL')
        con.execute('INSERT INTO libraries VALUES (?,?,?)', ('libtest1', '测试资料库', str(folder)))
        con.commit()
        q = bank.examples('unit')[0]
        sidecar = self.legacy_path.with_suffix('.explanations.json')
        sidecar.write_text(json.dumps({
            question_key(q): {'summary': '属于已导入试卷的讲解'},
            'unrelated-key': {'summary': '不该被合并的讲解'},
        }), encoding='utf-8')
        con.close()
        src_con = sqlite3.connect(self.legacy_path)
        src_con.execute('PRAGMA journal_mode=WAL')
        src_con.execute('CREATE TABLE IF NOT EXISTS wal_touch(x)')
        src_con.commit()
        src_con.execute('INSERT INTO wal_touch VALUES (1)')
        src_con.commit()
        return src_con

    def test_legacy_import_readonly_wal_idempotent_and_cards(self):
        src_con = self.build_legacy_db()
        self.addCleanup(src_con.close)
        before_bytes = self.legacy_path.read_bytes()
        before_mtime = self.legacy_path.stat().st_mtime_ns
        wal = Path(str(self.legacy_path) + '-wal')
        before_wal = wal.read_bytes() if wal.exists() else None
        out = self.call('legacy_import')
        self.assertTrue(out['sourceFound'])
        self.assertEqual(out['imported'], 3)
        self.assertGreaterEqual(out['renamed'], 1)
        self.assertEqual(out['librariesImported'], 1)
        self.assertEqual(out['cardsMerged'], 1)
        self.assertEqual(self.legacy_path.read_bytes(), before_bytes)
        self.assertEqual(self.legacy_path.stat().st_mtime_ns, before_mtime)
        self.assertEqual(wal.read_bytes() if wal.exists() else None, before_wal)
        projects = self.call('list')['projects']
        self.assertEqual(len(projects), 3)
        for p in projects:
            loaded = self.call('load', id=p['id'])
            self.assertIsNone(loaded['run'])
        cards = json.loads(self.db_path.with_suffix('.explanations.json').read_text(encoding='utf-8'))
        self.assertEqual(len(cards), 1)
        self.assertNotIn('unrelated-key', cards)
        again = self.call('legacy_import')
        self.assertEqual(again['imported'], 0)
        self.assertGreaterEqual(again['reused'], 3)
        self.assertEqual(len(self.call('list')['projects']), 3)

    def test_legacy_missing_and_self_rejected(self):
        self.store.legacy_path = self.work / 'not-exist.db'
        out = self.call('legacy_import')
        self.assertFalse(out['sourceFound'])
        self.store.legacy_path = self.db_path
        with self.assertRaises(ValueError):
            self.call('legacy_import')

    def test_ai_moves_real_grading_and_fallback_no_key_on_disk(self):
        secret_text = (
            '填空|机密测试|10|本场演练的隐秘口令是什么？||星河暗号9527|口令背诵|30\n'
            + write_rows(4)
        )
        proj = self.call('create', name='机密口令卷', text=secret_text, limit=30, goal=40)
        seen_bodies = []
        secret_key = 'sk-test-SUPERSECRETKEY-987654'

        def ai_ok(endpoint, headers, payload, timeout_sec, max_bytes):
            seen_bodies.append(json.dumps(payload, ensure_ascii=False))
            self.assertIn('Bearer ' + secret_key, headers.get('Authorization', ''))
            prompt_text = payload['messages'][-1]['content']
            keys = re.findall(r'"key"\s*:\s*"(q\d+)"', prompt_text)
            keys = list(dict.fromkeys(keys))
            answers = [
                {'key': k, 'answer': 'A', 'seconds': 10}
                for i, k in enumerate(keys) if i != 1
            ]
            answers.append({'key': 'unknown', 'answer': 'A'})
            return {'choices': [{'message': {'content': '```json\n' + json.dumps({'answers': answers}) + '\n```'}}]}

        self.ai_handler = ai_ok
        cfg = dict(baseUrl='http://127.0.0.1:12345/v1', model='mock-model', apiKey=secret_key, allowLocal=True)
        out = self.start(
            projectId=proj['id'], packIds=None, count=5, opponentMode='ai', aiConfig=cfg, assist='untimed'
        )
        bid = out['battle']['id']
        self.assertTrue(seen_bodies)
        self.assertFalse(any('星河暗号9527' in body for body in seen_bodies))
        self.assertFalse(any('口令背诵' in body for body in seen_bodies))
        self.assertIn('aiMeta', out)
        self.assertEqual(out['aiMeta']['answered'], 4)
        for _ in range(5):
            cur = self.call('duel_load', id=bid)['battle']
            if cur['phase'] == 'finished':
                break
            self.step_battle(bid, correct=False, advance=True, answer='B')
        cur = self.call('duel_load', id=bid)['battle']
        if cur['phase'] != 'finished':
            self.call('duel_concede', id=bid, rev=cur['revision'])
        self.assertNotIn(secret_key.encode(), self.db_path.read_bytes())
        exported = json.dumps(self.call('duel_export'), ensure_ascii=False)
        self.assertNotIn(secret_key, exported)
        self.store = self.make_store(transport=lambda *a: (_ for _ in ()).throw(ai_bridge.AIError('AI 响应超时')))
        fallback = self.start(opponentMode='ai', aiConfig=cfg, assist='untimed')
        self.assertEqual(fallback['aiMeta']['fallback'], fallback['battle']['totalRounds'])
        self.assertIn('超时', fallback['aiMeta']['reason'])
        self.assertNotIn(secret_key, json.dumps(fallback, ensure_ascii=False))
        self.assertFalse(fallback['battle']['rated'])

    def test_ai_network_does_not_block_study_reads(self):
        entered = Event()
        release = Event()

        def slow_transport(*args):
            entered.set()
            release.wait(3)
            return {'choices': [{'message': {'content': '{"answers":[]}'}}]}

        store = Store(self.db_path, ai_transport=slow_transport, legacy_path=self.legacy_path)
        self.store = store
        proj = self.call('create', name='自习读取卷', text=write_rows(4), limit=24, goal=34)
        result = {}

        def run_start():
            result['out'] = self.start(opponentMode='ai', aiConfig={
                'baseUrl': 'http://127.0.0.1:12345/v1', 'model': 'm', 'allowLocal': True,
            })

        t = Thread(target=run_start, daemon=True)
        t.start()
        self.assertTrue(entered.wait(2))
        t0 = time.monotonic()
        listed = self.call('list')
        loaded = self.call('load', id=proj['id'])
        elapsed = time.monotonic() - t0
        release.set()
        t.join(4)
        self.assertLess(elapsed, 0.8)
        self.assertTrue(listed['projects'])
        self.assertEqual(len(loaded['items']), 4)
        self.assertIn('out', result)

    def test_ai_explain_after_feedback_never_changes_score(self):
        b = self.start(assist='untimed')['battle']
        submitted = self.step_battle(b['id'], correct=True, advance=False)
        self.assertEqual(submitted['battle']['phase'], 'feedback')
        rev = self.db_state(b['id'])[1]

        def explain_transport(endpoint, headers, payload, timeout_sec, max_bytes):
            return {'choices': [{'message': {'content': '这是补充讲解：先核对题干条件，再对应选项。'}}]}

        self.ai_handler = explain_transport
        out = self.call('duel_ai_explain', id=b['id'], round=0, aiConfig={
            'baseUrl': 'http://127.0.0.1:12345/v1', 'model': 'm', 'allowLocal': True,
        })
        self.assertIn('补充讲解', out['text'])
        self.assertEqual(self.db_state(b['id'])[1], rev)

    def test_ai_explain_rejected_during_question(self):
        b = self.start(assist='untimed')['battle']
        with self.assertRaises(ValueError):
            self.call('duel_ai_explain', id=b['id'], round=0, aiConfig={
                'baseUrl': 'http://127.0.0.1:12345/v1', 'model': 'm', 'allowLocal': True,
            })

    def test_export_import_confirm_and_atomic_reject(self):
        before = self.call('duel_bootstrap')['profile']
        with self.assertRaises(ValueError):
            self.call('duel_import', payload={'app': 'wrong'}, mode='replace', confirm=True, rev=before['revision'])
        with self.assertRaises(ValueError):
            self.call('duel_import', payload={'app': 'exam-duel', 'version': 1, 'profile': {'nickname': '导入名'}}, mode='replace', confirm=False, rev=before['revision'])
        self.assertEqual(self.call('duel_bootstrap')['profile']['nickname'], '小舟')
        exp = self.call('duel_export')
        self.assertEqual(exp['app'], 'exam-duel')
        self.assertEqual(exp['version'], 1)
        exp['profile']['nickname'] = '导入的桃'
        done = self.call('duel_import', payload=exp, mode='replace', confirm=True, rev=before['revision'])
        self.assertEqual(done['profile']['nickname'], '导入的桃')
        with self.assertRaises(Conflict):
            self.call('duel_import', payload=exp, mode='replace', confirm=True, rev=before['revision'])

    def test_corrupt_profile_backup_and_field_repair(self):
        con = sqlite3.connect(self.db_path)
        con.execute('UPDATE duel_profile SET payload=? WHERE id=1', ('{"nickname":',))
        con.commit()
        con.close()
        profile = self.call('duel_bootstrap')['profile']
        self.assertTrue(profile.get('recovered'))
        backups = list(self.work.glob('game.profile-corrupt-*.bak'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding='utf-8'), '{"nickname":')
        con = sqlite3.connect(self.db_path)
        broken = dict(profile)
        for k in ('revision', 'rankTitle', 'dailyTasks', 'wrongList'):
            broken.pop(k, None)
        broken['rating'] = 999999
        broken['nickname'] = '修好名字'
        con.execute('UPDATE duel_profile SET payload=? WHERE id=1', (json.dumps(broken, ensure_ascii=False),))
        con.commit()
        con.close()
        fixed = self.call('duel_bootstrap')['profile']
        self.assertLessEqual(fixed['rating'], 4000)
        self.assertEqual(fixed['nickname'], '修好名字')

    def test_question_report_and_export_contents(self):
        packs = question_packs.get_questions(['accounting_finance'])
        uid = packs[0]['uid']
        self.assertEqual(len(uid), 24)
        self.call('duel_report', uid=uid, category='答案有误', detail='选项 B 与原文疑似不一致，请复核')
        with self.assertRaises(ValueError):
            self.call('duel_report', uid=uid, category='胡说', detail='x')
        with self.assertRaises(ValueError):
            self.call('duel_report', uid=uid, category='其他', detail='长' * 501)
        out = self.call('duel_export')
        self.assertEqual(len(out['questionReports']), 1)
        self.assertTrue(out['questionReports'][0]['stem'])
        self.assertTrue(out['questionReports'][0]['reference'])


class GameHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = TemporaryDirectory()
        cls.httpd = serve(0, Path(cls.tmp.name) / 'game.db')
        cls.thread = Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f'http://127.0.0.1:{cls.httpd.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.thread.join(3)
        cls.httpd.server_close()
        cls.tmp.cleanup()

    def get(self, path, origin=None):
        con = http.client.HTTPConnection('127.0.0.1', self.httpd.server_port, timeout=5)
        try:
            headers = {'Origin': origin} if origin is not None else {}
            con.request('GET', path, headers=headers)
            res = con.getresponse()
            return res.status, dict(res.getheaders()), res.read()
        finally:
            con.close()

    def post(self, cmd, origin=None):
        con = http.client.HTTPConnection('127.0.0.1', self.httpd.server_port, timeout=5)
        try:
            headers = {'Content-Type': 'application/json', 'Origin': origin or self.base_url}
            con.request('POST', '/api', json.dumps(cmd), headers)
            res = con.getresponse()
            body = json.loads(res.read())
            return res.status, body
        finally:
            con.close()

    def test_pages_assets_csp_and_security_headers(self):
        status, headers, body = self.get('/')
        self.assertEqual(status, 200)
        self.assertIn('做题王', body.decode('utf-8'))
        self.assertIn("frame-ancestors 'self'", headers['Content-Security-Policy'])
        self.assertNotIn("'unsafe-inline'", headers['Content-Security-Policy'])
        self.assertEqual(headers['X-Frame-Options'], 'SAMEORIGIN')
        self.assertEqual(self.get('/study.html')[0], 200)
        self.assertEqual(self.get('/duel.js')[0], 200)
        self.assertEqual(self.get('/duel.css')[0], 200)
        self.assertEqual(self.get('/assets/icon.svg')[0], 200)
        st, hd, raw = self.get('/assets/characters/hero-neutral.webp')
        self.assertEqual(st, 200)
        self.assertEqual(hd['Content-Type'], 'image/webp')
        self.assertTrue(raw.startswith(b'RIFF'))
        flag = question_packs.get_questions(['world_flag'])[0]['flag']
        st, hd, raw = self.get(f'/assets/flags/{flag}.svg')
        self.assertEqual(st, 200)
        self.assertEqual(hd['Content-Type'], 'image/svg+xml')

    def test_asset_traversal_mime_and_cross_origin_rejected(self):
        bad_paths = [
            '/assets/../bank.py', '/assets/%2e%2e/bank.py', '/assets/%2e%2e%2fbank.py',
            '/assets/..%5cbank.py', '/assets/sub/%2e%2e/%2e%2e/server.py',
            '/assets/flags/test.py', '/assets/flags/', '/assets/./icon.svg',
            '/assets/flags/%2e%2e%252ficon.svg', '/assets/C:/windows/win.ini',
        ]
        for path in bad_paths:
            with self.subTest(path=path):
                self.assertIn(self.get(path)[0], (400, 403, 404))
        self.assertEqual(self.get('/', origin='https://evil.example')[0], 404)
        self.assertEqual(self.get('/assets/icon.svg', origin='https://evil.example')[0], 404)
        self.assertEqual(self.post({'action': 'duel_bootstrap'}, origin='https://evil.example')[0], 403)

    def test_http_battle_conflicts_status_and_errors_redacted(self):
        st, data = self.post({'action': 'duel_start', 'key': uuid.uuid4().hex, 'mode': 'free', 'packIds': ['accounting_finance'], 'count': 5})
        self.assertEqual(st, 200, data)
        st, conflict = self.post({'action': 'duel_start', 'key': uuid.uuid4().hex, 'mode': 'free'})
        self.assertEqual(st, 409)
        self.assertEqual(conflict['battleId'], data['battle']['id'])
        bid = data['battle']['id']
        st, _ = self.post({'action': 'duel_submit', 'id': bid, 'rev': 99, 'key': 'stale', 'round': 0, 'answer': 'A'})
        self.assertEqual(st, 409)
        st, early = self.post({'action': 'duel_submit', 'id': bid, 'rev': data['battle']['revision'], 'key': 'early', 'round': 0, 'timeout': True})
        self.assertEqual(st, 400)
        key = 'sk-DO-NOT-LEAK-123456'
        st, err = self.post({'action': 'ai_test', 'aiConfig': {
            'baseUrl': 'http://169.254.169.254/v1', 'model': 'm', 'apiKey': key, 'allowLocal': True,
        }})
        self.assertEqual(st, 400)
        self.assertNotIn(key, json.dumps(err, ensure_ascii=False))
        self.post({'action': 'duel_pause', 'id': bid})
        self.post({'action': 'duel_resume', 'id': bid, 'rev': 2, 'key': 'resume1'})
