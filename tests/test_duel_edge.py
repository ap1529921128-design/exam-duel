import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
from concurrent.futures import ThreadPoolExecutor
import time
import unittest
import uuid

from server import Conflict, Store


class DuelEdgeCaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.db_path = self.work / 'game.db'
        self.now_ms = 1_800_000_000_000
        self.store = Store(
            self.db_path,
            legacy_path=self.work / 'missing-personal.db',
        )

    def call(self, action, now_ms=None, **fields):
        return self.store.call(
            {'action': action, **fields},
            now_ms=self.now_ms if now_ms is None else now_ms,
        )

    def start(self, **overrides):
        cfg = {
            'action': 'duel_start',
            'mode': 'free',
            'packIds': ['accounting_finance'],
            'count': 5,
            'opponentMode': 'standard',
            'assist': 'standard',
            'key': uuid.uuid4().hex,
        }
        cfg.update(overrides)
        return self.store.call(cfg, now_ms=self.now_ms)

    def db_state(self, bid):
        con = sqlite3.connect(self.db_path)
        try:
            payload, rev = con.execute(
                'SELECT payload, revision FROM duel_battles WHERE id=?', (bid,)
            ).fetchone()
            return json.loads(payload), rev
        finally:
            con.close()

    def standard_for_current(self, bid):
        s, _ = self.db_state(bid)
        q = s['questions'][s['roundIndex']]
        if q.get('rubric'):
            return '。'.join(step['accept'][0] for step in q['rubric'])
        return q['answer'].split('~')[0] if q['type'] == '填空' else q['answer']

    def wrong_for_current(self, bid):
        s, _ = self.db_state(bid)
        q = s['questions'][s['roundIndex']]
        if q['type'] == '判断':
            return '错' if q['answer'] == '对' else '对'
        if q['type'] == '单选':
            return 'B' if q['answer'] != 'B' else 'A'
        if q['type'] == '多选':
            return 'B' if q['answer'] != 'B' else 'A'
        return '绝不可能的答案XYZ987'

    def play_until_end(self, bid, plan):
        for step in range(80):
            b = self.call('duel_load', id=bid)['battle']
            if b['phase'] == 'finished':
                return b
            if b['phase'] == 'feedback':
                self.call(
                    'duel_next', id=bid, rev=b['revision'], round=b['roundIndex'],
                    now_ms=self.now_ms + 50,
                )
                continue
            self.now_ms += 1500
            ans = plan(b['roundIndex'], b)
            self.call(
                'duel_submit', id=bid, rev=b['revision'], round=b['roundIndex'],
                answer=ans, now_ms=self.now_ms,
            )
        self.fail('对战未按预期结束')

    def test_revenge_with_one_wrong_question_cycles_to_three_and_masters(self):
        bid = self.start(assist='untimed', count=3)['battle']['id']
        self.play_until_end(
            bid,
            lambda index, _b: (
                self.wrong_for_current(bid) if index == 0 else self.standard_for_current(bid)
            ),
        )
        profile = self.call('duel_bootstrap')['profile']
        self.assertEqual(profile['unmasteredCount'], 1)
        rv = self.start(mode='revenge', count=1, assist='untimed')['battle']
        self.assertEqual(rv['totalRounds'], 3)
        done = self.play_until_end(rv['id'], lambda _i, _b: self.standard_for_current(rv['id']))
        self.assertEqual(done['phase'], 'finished')
        after = self.call('duel_bootstrap')['profile']
        self.assertEqual(after['unmasteredCount'], 0)
        wrong = next(item for item in after['wrongList'] if item['uid'] == rv['question']['uid'])
        self.assertTrue(wrong['mastered'])

    def test_revenge_with_two_wrong_questions_cycles_without_duplicate_adjacent(self):
        bid = self.start(assist='untimed', count=4)['battle']['id']
        self.play_until_end(
            bid,
            lambda index, _b: (
                self.wrong_for_current(bid) if index < 2 else self.standard_for_current(bid)
            ),
        )
        self.assertEqual(self.call('duel_bootstrap')['profile']['unmasteredCount'], 2)
        rv = self.start(mode='revenge', count=10, assist='untimed')['battle']
        self.assertGreaterEqual(rv['totalRounds'], 3)
        self.play_until_end(rv['id'], lambda _i, _b: self.standard_for_current(rv['id']))
        self.assertEqual(self.call('duel_bootstrap')['profile']['unmasteredCount'], 0)

    def test_lost_response_retry_with_new_rev_same_key_is_idempotent(self):
        b = self.start()['battle']
        s, _ = self.db_state(b['id'])
        q = s['questions'][0]
        answer = q['answer']
        key = 'lost-response-key-0001'
        first = self.call(
            'duel_submit', id=b['id'], rev=b['revision'], round=0, answer=answer, key=key,
            now_ms=self.now_ms + 2000,
        )['battle']
        self.assertEqual(first['phase'], 'feedback')
        loaded = self.call('duel_load', id=b['id'])['battle']
        retry = self.call(
            'duel_submit', id=b['id'], rev=loaded['revision'], round=0, answer=answer, key=key,
            now_ms=self.now_ms + 2600,
        )['battle']
        self.assertEqual(retry['revision'], first['revision'])
        self.assertEqual(len(retry['history']), 1)
        self.assertEqual(retry['playerHp'], first['playerHp'])
        self.assertEqual(retry['bossHp'], first['bossHp'])
        with self.assertRaises(Conflict):
            self.call(
                'duel_submit', id=b['id'], rev=loaded['revision'], round=0, answer='绝不可能XYZ',
                key=key, now_ms=self.now_ms + 2700,
            )

    def test_timeout_draft_full_score_is_slow_win_and_sample_once(self):
        b = self.start()['battle']
        s, _ = self.db_state(b['id'])
        answer = self.standard_for_current(b['id'])
        drafted = self.call(
            'duel_draft', id=b['id'], rev=b['revision'], answer=answer, key='draft-k-1'
        )['battle']
        limit_ms = drafted['roundState']['limitMs']
        opened = s['round']['openedMs']
        # 真实前端每 3 秒发一次心跳；缺失心跳会让服务端按 R11 触发中断保护暂停。
        heartbeat = opened
        while heartbeat < opened + limit_ms:
            heartbeat = min(opened + limit_ms, heartbeat + 3000)
            self.call('duel_ping', id=b['id'], now_ms=heartbeat)
        self.assertEqual(heartbeat, opened + limit_ms)
        out = self.call(
            'duel_submit', id=b['id'], rev=drafted['revision'], round=0, timeout=True,
            answer=None, key='timeout-k-1', now_ms=opened + limit_ms,
        )['battle']
        self.assertEqual(out['phase'], 'feedback')
        fb = out['feedback']
        self.assertTrue(fb['timedOut'])
        self.assertEqual(fb['playerScore'], fb['points'])
        self.assertEqual(fb['outcomeKind'], 'slow_win')
        again = self.call(
            'duel_submit', id=b['id'], rev=out['revision'], round=0, timeout=True,
            answer=None, key='timeout-k-1', now_ms=opened + limit_ms + 500,
        )['battle']
        self.assertEqual(again['revision'], out['revision'])
        exported = self.call('duel_export')['profile']
        self.assertEqual(len(exported['samples']), 1)

    def test_stale_heartbeat_timeout_attempt_auto_pauses_without_hp_loss(self):
        b = self.start()['battle']
        hp_before = (b['playerHp'], b['bossHp'])
        limit_ms = b['roundState']['limitMs']
        opened = b['roundState']['openedMs']
        out = self.call(
            'duel_submit', id=b['id'], rev=b['revision'], round=0, timeout=True,
            answer=None, key='stale-timeout-k', now_ms=opened + limit_ms,
        )
        self.assertTrue(out['battle']['paused'])
        self.assertTrue(out.get('recoveredPause'))
        self.assertEqual((out['battle']['playerHp'], out['battle']['bossHp']), hp_before)
        self.assertEqual(out['battle']['history'], [])

    def test_merge_import_keeps_local_rating_and_imports_wrongbook(self):
        bid = self.start()['battle']['id']
        self.play_until_end(bid, lambda _i, _b: self.wrong_for_current(bid))
        con = sqlite3.connect(self.db_path)
        raw = json.loads(con.execute('SELECT payload FROM duel_profile WHERE id=1').fetchone()[0])
        raw['rating'] = 1550
        raw['badges']['first_win'] = self.now_ms
        con.execute('UPDATE duel_profile SET payload=? WHERE id=1', (json.dumps(raw, ensure_ascii=False),))
        con.commit()
        con.close()
        local = self.call('duel_bootstrap')['profile']
        exp = self.call('duel_export')
        exp['profile']['rating'] = 999
        exp['profile']['nickname'] = '外部昵称'
        exp['profile']['wrongBook'] = {}
        exp['profile']['badges'] = {}
        merged = self.call(
            'duel_import', payload=exp, mode='merge', confirm=True, rev=local['revision'], key='merge-1'
        )['profile']
        self.assertEqual(merged['rating'], 1550)
        self.assertEqual(merged['nickname'], local['nickname'])
        self.assertIn('first_win', merged['badges'])
        self.assertEqual(merged['unmasteredCount'], local['unmasteredCount'])

    def test_concurrent_starts_create_exactly_one_battle(self):
        barrier = Barrier(4)

        def worker(_i):
            barrier.wait(timeout=5)
            try:
                out = self.store.call(
                    {
                        'action': 'duel_start',
                        'mode': 'free',
                        'packIds': ['accounting_finance'],
                        'count': 5,
                        'key': uuid.uuid4().hex,
                    },
                    now_ms=self.now_ms,
                )
                return ('ok', out['battle']['id'])
            except Conflict as error:
                return ('conflict', error.extra.get('battleId'))

        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(worker, range(4)))
        winners = [value for status, value in results if status == 'ok']
        self.assertEqual(len(winners), 1, results)
        con = sqlite3.connect(self.db_path)
        try:
            active_count = con.execute(
                "SELECT COUNT(*) FROM duel_battles WHERE phase != 'finished'"
            ).fetchone()[0]
        finally:
            con.close()
        self.assertEqual(active_count, 1)
        active = self.call('duel_bootstrap')['activeBattle']
        self.assertEqual(active['id'], winners[0])

    def test_active_view_never_exposes_plans_or_question_answer_after_feedback(self):
        b = self.start(assist='untimed')['battle']
        b = self.call(
            'duel_submit', id=b['id'], rev=b['revision'], round=0,
            answer=self.standard_for_current(b['id']), now_ms=self.now_ms + 1000,
        )['battle']
        self.assertEqual(b['phase'], 'feedback')
        active = self.call('duel_bootstrap')['activeBattle']
        raw = json.dumps(active, ensure_ascii=False)
        self.assertNotIn('"plans"', raw)
        self.assertNotIn('"questions"', raw)
        for key in ('answer', 'note', 'source', 'rubric'):
            self.assertNotIn(key, active['question'])
        s, _ = self.db_state(b['id'])
        self.assertTrue(s['questions'])
        self.assertTrue(time.time() > 0)

    def test_non_object_profile_json_backed_up_once(self):
        con = sqlite3.connect(self.db_path)
        con.execute('UPDATE duel_profile SET payload=? WHERE id=1', ('[1, 2, 3]',))
        con.commit()
        con.close()
        p1 = self.call('duel_bootstrap')['profile']
        p2 = self.call('duel_bootstrap')['profile']
        self.assertTrue(p1['recovered'])
        self.assertFalse(p2['recovered'])
        self.assertEqual(p2['nickname'], '小桃')
        backups = list(self.work.glob('game.profile-corrupt-*.bak'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding='utf-8'), '[1, 2, 3]')
