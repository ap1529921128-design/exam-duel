"""独立审计 6 项缺陷的回归测试（Store/引擎层，不触网、不读写原助手真实库）。"""

import json
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import uuid

import duel
import question_packs
from duel_service import _day_str
from server import Store


class AuditBase(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.db_path = self.work / 'game.db'
        self.legacy_path = self.work / 'legacy' / 'personal.db'
        self.now_ms = 1_800_000_000_000
        self.store = Store(self.db_path, legacy_path=self.legacy_path)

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

    def play_until_end(self, bid, plan):
        for _step in range(80):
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
            self.call(
                'duel_submit', id=bid, rev=b['revision'], round=b['roundIndex'],
                answer=plan(b['roundIndex'], b), now_ms=self.now_ms,
            )
        self.fail('对战未按预期结束')

    def write_profile(self, mutate):
        con = sqlite3.connect(self.db_path)
        try:
            raw = json.loads(con.execute('SELECT payload FROM duel_profile WHERE id=1').fetchone()[0])
            mutate(raw)
            con.execute(
                'UPDATE duel_profile SET payload=? WHERE id=1',
                (json.dumps(raw, ensure_ascii=False),),
            )
            con.commit()
        finally:
            con.close()

    def read_profile(self):
        con = sqlite3.connect(self.db_path)
        try:
            return json.loads(con.execute('SELECT payload FROM duel_profile WHERE id=1').fetchone()[0])
        finally:
            con.close()

    def build_legacy(self, mutate):
        self.legacy_path.parent.mkdir(parents=True, exist_ok=True)
        legacy = Store(self.legacy_path)
        created = legacy.call(
            {'action': 'create', 'sample': 'unit', 'name': '旧卷', 'limit': 60, 'goal': 85},
            now=1000,
        )
        con = sqlite3.connect(self.legacy_path)
        try:
            payload = json.loads(
                con.execute('SELECT payload FROM projects WHERE id=?', (created['id'],)).fetchone()[0]
            )
            mutate(payload)
            con.execute(
                'UPDATE projects SET payload=? WHERE id=?',
                (json.dumps(payload, ensure_ascii=False), created['id']),
            )
            con.commit()
        finally:
            con.close()

    @staticmethod
    def good_attempt(q, at, **over):
        record = {
            'id': 0,
            'mode': '独立',
            'at': at,
            'answer': q['answer'],
            'confidence': '很确定',
            'original': q['points'],
            'score': q['points'],
            'hits': [],
            'skip': False,
            'valid': True,
            'correction': False,
            'step': None,
            'timeout': False,
            'changes': [],
            'seconds': 12,
            'cause': '',
            'index': 0,
        }
        record.update(over)
        return record


class HeartbeatProtectionTests(AuditBase):
    """高 1：ping 不得掩盖过期心跳；迟到的 pause 必须在最后心跳时刻冻结。"""

    def test_normal_ping_keeps_contract_without_bumping_revision(self):
        b = self.start()['battle']
        out = self.call('duel_ping', id=b['id'], now_ms=self.now_ms + 3000)
        self.assertEqual(out['ok'], True)
        self.assertEqual(out['serverNowMs'], self.now_ms + 3000)
        loaded = self.call('duel_load', id=b['id'], now_ms=self.now_ms + 6000)['battle']
        self.assertFalse(loaded['paused'])
        self.assertEqual(loaded['revision'], b['revision'])
        self.assertEqual(loaded['roundState']['elapsedMs'], 6000)

    def test_ping_after_long_gap_pauses_at_last_heartbeat_instead_of_masking(self):
        b = self.start()['battle']
        opened = b['roundState']['openedMs']
        self.call('duel_ping', id=b['id'], now_ms=self.now_ms + 3000)
        out = self.call('duel_ping', id=b['id'], now_ms=self.now_ms + 63_000)
        self.assertEqual(out['ok'], True)
        loaded = self.call('duel_load', id=b['id'], now_ms=self.now_ms + 63_050)['battle']
        self.assertTrue(loaded['paused'])
        self.assertIn('中断', loaded['pauseReason'])
        self.assertEqual(loaded['pausedAtMs'], opened + 3000)
        self.assertEqual(loaded['roundState']['elapsedMs'], 3000)
        self.assertGreater(loaded['roundState']['remainingMs'], 0)

    def test_late_pause_freezes_at_last_heartbeat_not_arrival_time(self):
        b = self.start()['battle']
        bid = b['id']
        opened = b['roundState']['openedMs']
        self.call('duel_ping', id=bid, now_ms=self.now_ms + 2000)
        paused = self.call(
            'duel_pause', id=bid, reason='切后台自动暂停保护', now_ms=self.now_ms + 62_000
        )['battle']
        self.assertTrue(paused['paused'])
        self.assertEqual(paused['pausedAtMs'], opened + 2000)
        self.assertEqual(paused['roundState']['elapsedMs'], 2000)
        self.assertIn('中断', paused['pauseReason'])
        resumed = self.call(
            'duel_resume', id=bid, rev=paused['revision'], key='resume-1',
            now_ms=self.now_ms + 63_000,
        )['battle']
        self.assertFalse(resumed['paused'])
        self.assertEqual(resumed['roundState']['elapsedMs'], 2000)
        out = self.call(
            'duel_submit', id=bid, rev=resumed['revision'], round=0,
            answer=self.standard_for_current(bid), key='sub-1', now_ms=self.now_ms + 63_500,
        )
        self.assertEqual(out['battle']['phase'], 'feedback')
        self.assertFalse(out['battle']['feedback']['timedOut'])

    def test_pause_within_heartbeat_window_still_freezes_at_arrival(self):
        b = self.start()['battle']
        paused = self.call('duel_pause', id=b['id'], now_ms=self.now_ms + 5000)['battle']
        self.assertEqual(paused['pausedAtMs'], b['roundState']['openedMs'] + 5000)
        self.assertNotIn('中断', paused['pauseReason'])

    def test_ping_while_paused_never_unpauses_or_bumps(self):
        b = self.start()['battle']
        paused = self.call('duel_pause', id=b['id'], now_ms=self.now_ms + 1000)['battle']
        self.call('duel_ping', id=b['id'], now_ms=self.now_ms + 60_000)
        loaded = self.call('duel_load', id=b['id'], now_ms=self.now_ms + 60_100)['battle']
        self.assertTrue(loaded['paused'])
        self.assertEqual(loaded['revision'], paused['revision'])
        self.assertEqual(loaded['roundState']['elapsedMs'], 1000)


class RecoveredPauseReceiptTests(AuditBase):
    """高 2：保护性暂停分支不得为未执行的请求写幂等回执。"""

    def _draft_then_stale_submit(self, b, key, answer):
        bid = b['id']
        drafted = self.call('duel_draft', id=bid, rev=b['revision'], answer=answer, key='draft-1')['battle']
        first = self.call(
            'duel_submit', id=bid, rev=drafted['revision'], round=0, answer=answer,
            key=key, now_ms=self.now_ms + 12_000,
        )
        self.assertTrue(first.get('recoveredPause'))
        self.assertTrue(first['battle']['paused'])
        self.assertEqual(first['battle']['history'], [])
        resumed = self.call(
            'duel_resume', id=bid, rev=first['battle']['revision'], key='resume-1',
            now_ms=self.now_ms + 12_500,
        )['battle']
        return resumed

    def test_same_key_retry_after_recovered_pause_still_settles(self):
        b = self.start()['battle']
        answer = self.standard_for_current(b['id'])
        bid = b['id']
        resumed = self._draft_then_stale_submit(b, 'submit-k', answer)
        retry = self.call(
            'duel_submit', id=bid, rev=resumed['revision'], round=0, answer=answer,
            key='submit-k', now_ms=self.now_ms + 13_000,
        )
        self.assertIsNone(retry.get('recoveredPause'))
        self.assertEqual(retry['battle']['phase'], 'feedback')
        self.assertEqual(len(retry['battle']['history']), 1)

    def test_same_key_new_answer_after_recovered_pause_is_not_rejected_as_reused(self):
        b = self.start()['battle']
        bid = b['id']
        s, _ = self.db_state(bid)
        q = s['questions'][0]
        if q['type'] == '判断':
            wrong = '错' if q['answer'] == '对' else '对'
        elif q['type'] in ('单选', '多选'):
            wrong = 'B' if q['answer'] != 'B' else 'A'
        else:
            wrong = '绝不可能的答案XYZ987'
        resumed = self._draft_then_stale_submit(b, 'submit-k', self.standard_for_current(bid))
        retry = self.call(
            'duel_submit', id=bid, rev=resumed['revision'], round=0, answer=wrong,
            key='submit-k', now_ms=self.now_ms + 13_000,
        )
        self.assertEqual(retry['battle']['phase'], 'feedback')
        self.assertEqual(len(retry['battle']['history']), 1)
        self.assertNotEqual(retry['battle']['feedback']['playerScore'], retry['battle']['feedback']['points'])


class LegacyImportAuditTests(AuditBase):
    """中 1：脏 attempts/脏字段不得让大厅、开局与自习页崩溃；低 1：坏源库必须报错。"""

    def test_dirty_attempts_do_not_break_lobby_or_start_and_are_dropped(self):
        def tamper(payload):
            good = self.good_attempt(payload['items'][0], 1_700_000_000)
            good['index'] = 7
            payload['attempts'] = [
                {'id': 0, 'answer': 'A', 'score': 10, 'at': 'not-a-number'},
                {'id': 1, 'answer': 'A', 'score': 10, 'at': [1, 2]},
                {'id': 0, 'answer': 'A', 'score': 10, 'at': float('inf')},
                {'id': 0, 'answer': 'A', 'score': 10, 'at': 1e308},
                {'id': 999, 'answer': 'A', 'score': 10, 'at': 1_700_000_000},
                'not-a-dict',
                good,
            ]

        self.build_legacy(tamper)
        out = self.call('legacy_import')
        self.assertEqual(out['imported'], 1)
        self.assertEqual(out['attemptsDropped'], 6)
        boot = self.call('duel_bootstrap')
        self.assertEqual(len(boot['projects']), 1)
        started = self.start()
        self.assertEqual(started['battle']['phase'], 'question')
        loaded = self.call('load', id=self.call('list')['projects'][0]['id'])
        self.assertEqual(len(loaded['attempts']), 1)
        self.assertEqual(loaded['attempts'][0]['index'], 0)

    def test_dropping_attempts_rewrites_position_indices(self):
        def tamper(payload):
            q0 = payload['items'][0]
            first = self.good_attempt(q0, 1_700_000_000)
            third = self.good_attempt(
                q0, 1_700_000_100, mode='订正', valid=False, correction=True, retry_of=0,
            )
            third['index'] = 2
            payload['attempts'] = [first, {'id': 0, 'at': 'bad'}, third]
            payload['exams'] = [
                {'at': 1_700_000_200, 'indices': [0, 1, 2], 'timeout': False},
                {'at': 'x', 'indices': [0]},
            ]

        self.build_legacy(tamper)
        out = self.call('legacy_import')
        self.assertEqual(out['attemptsDropped'], 1)
        self.assertEqual(out['examsDropped'], 1)
        loaded = self.call('load', id=self.call('list')['projects'][0]['id'])
        self.assertEqual([a['index'] for a in loaded['attempts']], [0, 1])
        self.assertEqual(loaded['attempts'][1]['retry_of'], 0)
        self.assertEqual(loaded['exams'][0]['indices'], [0, 1])

    def test_retry_of_dropped_attempt_loses_reference(self):
        def tamper(payload):
            q0 = payload['items'][0]
            retry = self.good_attempt(q0, 1_700_000_100, mode='订正', valid=False, correction=True, retry_of=0)
            retry['index'] = 1
            payload['attempts'] = [{'id': 0, 'at': 'bad'}, retry]

        self.build_legacy(tamper)
        self.call('legacy_import')
        loaded = self.call('load', id=self.call('list')['projects'][0]['id'])
        self.assertEqual(len(loaded['attempts']), 1)
        self.assertNotIn('retry_of', loaded['attempts'][0])
        self.assertEqual(loaded['attempts'][0]['index'], 0)

    def test_dirty_top_level_fields_are_normalized(self):
        def tamper(payload):
            payload['scope'] = 123
            payload['limit'] = 'abc'
            payload['goal'] = None
            payload['exam'] = 'not-a-date'
            payload['done'] = 'x'
            payload['actual'] = 'y'
            payload['exposure'] = {'0': 'z', 'zz': 1}
            payload['attempts'] = {'not': 'a list'}
            payload['exams'] = 'nope'

        self.build_legacy(tamper)
        out = self.call('legacy_import')
        self.assertEqual(out['imported'], 1)
        loaded = self.call('load', id=self.call('list')['projects'][0]['id'])
        total = sum(q['points'] for q in loaded['items'])
        topics = list(dict.fromkeys(q['topic'] for q in loaded['items']))
        self.assertEqual(loaded['scope'], topics)
        self.assertEqual(loaded['limit'], total)
        self.assertEqual(loaded['goal'], total)
        self.assertEqual(loaded['exam'], '')
        self.assertEqual(loaded['done'], 0)
        self.assertIsNone(loaded['actual'])
        self.assertEqual(loaded['attempts'], [])
        self.assertEqual(loaded['exams'], [])

    def test_in_db_dirty_attempts_do_not_break_ghost(self):
        created = self.store.call(
            {'action': 'create', 'sample': 'unit', 'name': '本库脏卷', 'limit': 60, 'goal': 85},
            now=1000,
        )
        con = sqlite3.connect(self.db_path)
        try:
            payload = json.loads(
                con.execute('SELECT payload FROM projects WHERE id=?', (created['id'],)).fetchone()[0]
            )
            payload['attempts'] = [
                {'id': 0, 'answer': 'A', 'score': 10, 'at': 'not-a-number'},
                {'id': 0, 'answer': 'A', 'score': 10, 'at': [1, 2]},
                {'id': 0, 'answer': 'A', 'score': 10, 'at': 1e308},
                self.good_attempt(payload['items'][0], 1_700_000_000),
            ]
            con.execute(
                'UPDATE projects SET payload=? WHERE id=?',
                (json.dumps(payload, ensure_ascii=False), created['id']),
            )
            con.commit()
        finally:
            con.close()
        boot = self.call('duel_bootstrap')
        self.assertEqual(len(boot['projects']), 1)
        started = self.start()
        self.assertEqual(started['battle']['phase'], 'question')

    def test_unreadable_or_incompatible_legacy_source_is_rejected(self):
        self.legacy_path.parent.mkdir(parents=True, exist_ok=True)
        garbage = self.legacy_path.parent / 'garbage.db'
        garbage.write_text('这不是 SQLite 数据库文件', encoding='utf-8')
        self.store.legacy_path = garbage
        with self.assertRaises(ValueError) as ctx:
            self.call('legacy_import')
        self.assertIn('无法读取', str(ctx.exception))
        self.assertEqual(self.call('list')['projects'], [])

        incompatible = self.legacy_path.parent / 'incompatible.db'
        con = sqlite3.connect(incompatible)
        con.execute('CREATE TABLE unrelated(x)')
        con.execute('INSERT INTO unrelated VALUES (1)')
        con.commit()
        con.close()
        self.store.legacy_path = incompatible
        with self.assertRaises(ValueError):
            self.call('legacy_import')
        self.assertEqual(self.call('list')['projects'], [])

        empty = self.legacy_path.parent / 'empty.db'
        con = sqlite3.connect(empty)
        con.execute(
            'CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT, fingerprint TEXT UNIQUE, '
            'revision INTEGER, last_key TEXT, payload TEXT, updated INTEGER)'
        )
        con.commit()
        con.close()
        self.store.legacy_path = empty
        out = self.call('legacy_import')
        self.assertTrue(out['sourceFound'])
        self.assertEqual(out['imported'], 0)


class WrongBookAuditTests(AuditBase):
    """中 2：错题 uid 必须由题目推导；同 uid 保留最新；合并不得用另一题顶掉本机错题。"""

    def setUp(self):
        super().setUp()
        self.q1, self.q2 = question_packs.get_questions(['accounting_finance'])[:2]
        self.u1 = duel.question_uid(self.q1)
        self.u2 = duel.question_uid(self.q2)
        self.assertNotEqual(self.u1, self.u2)

    @staticmethod
    def entry(uid, q, last_at, **over):
        item = {
            'uid': uid, 'q': q, 'origin': {}, 'wrongCount': 1, 'lastAnswer': 'A',
            'lastAt': last_at, 'lastBattleId': '', 'mastered': False, 'masteredAt': None,
        }
        item.update(over)
        return item

    def test_forged_inner_uid_is_replaced_by_question_uid(self):
        self.write_profile(
            lambda raw: raw.__setitem__(
                'wrongBook', {'outer-key-1': self.entry('fake-inner-uid', self.q1, self.now_ms - 5000)}
            )
        )
        profile = self.call('duel_bootstrap')['profile']
        self.assertEqual(len(profile['wrongList']), 1)
        self.assertEqual(profile['wrongList'][0]['uid'], self.u1)
        self.assertEqual(profile['wrongList'][0]['question']['uid'], self.u1)
        self.assertEqual(list(self.read_profile()['wrongBook']), [self.u1])

    def test_forged_uid_entry_can_still_be_mastered_across_battles(self):
        self.write_profile(
            lambda raw: raw.__setitem__(
                'wrongBook', {'outer-key-1': self.entry('fake-inner-uid', self.q1, self.now_ms - 5000)}
            )
        )
        rv = self.start(mode='revenge', count=1)['battle']
        self.play_until_end(rv['id'], lambda _i, _b: self.standard_for_current(rv['id']))
        profile = self.call('duel_bootstrap')['profile']
        wrong = next(item for item in profile['wrongList'] if item['uid'] == self.u1)
        self.assertTrue(wrong['mastered'])
        self.assertEqual(profile['unmasteredCount'], 0)

    def test_duplicate_uid_keeps_newest_record(self):
        def mutate(raw):
            raw['wrongBook'] = {
                'a': self.entry('same-inner', self.q1, self.now_ms - 5000, wrongCount=1),
                'b': self.entry('same-inner', self.q1, self.now_ms, wrongCount=3),
            }

        self.write_profile(mutate)
        profile = self.call('duel_bootstrap')['profile']
        self.assertEqual(len(profile['wrongList']), 1)
        self.assertEqual(profile['wrongList'][0]['lastAt'], self.now_ms)
        self.assertEqual(profile['wrongList'][0]['wrongCount'], 3)

    def test_same_forged_uid_on_two_questions_keeps_both(self):
        def mutate(raw):
            raw['wrongBook'] = {
                'a': self.entry('same-inner', self.q1, self.now_ms - 5000),
                'b': self.entry('same-inner', self.q2, self.now_ms),
            }

        self.write_profile(mutate)
        profile = self.call('duel_bootstrap')['profile']
        self.assertEqual({item['uid'] for item in profile['wrongList']}, {self.u1, self.u2})

    def test_merge_cannot_overwrite_local_entry_with_another_question(self):
        self.write_profile(
            lambda raw: raw.__setitem__(
                'wrongBook', {self.u1: self.entry(self.u1, self.q1, self.now_ms - 5000)}
            )
        )
        local = self.call('duel_bootstrap')['profile']
        exp = self.call('duel_export')
        exp['profile']['wrongBook'] = {
            'imported-key': self.entry(self.u1, self.q2, self.now_ms, wrongCount=2)
        }
        merged = self.call(
            'duel_import', payload=exp, mode='merge', confirm=True,
            rev=local['revision'], key='merge-uid',
        )['profile']
        pairs = {item['uid']: item['question']['uid'] for item in merged['wrongList']}
        self.assertEqual(pairs, {self.u1: self.u1, self.u2: self.u2})


class DailyTaskAuditTests(AuditBase):
    """中 3：辅助满分不计入「满分答对」「3 秒内满分」每日任务。"""

    def day_with_tasks(self, wanted=('correct', 'speed')):
        for offset in range(0, 400):
            ms = self.now_ms + offset * 86_400_000
            ids = {t['id'] for t in duel.daily_tasks([], _day_str(ms))}
            if set(wanted) <= ids:
                return ms
        self.fail('找不到包含指定任务的日期')

    def test_daily_tasks_ignore_assisted_full_scores(self):
        day = '2026-12-25'
        for offset in range(0, 400):
            if {t['id'] for t in duel.daily_tasks([], day)} >= {'correct', 'speed'}:
                break
            day = _day_str(1_800_000_000_000 + offset * 86_400_000)
        else:
            self.fail('找不到包含 correct/speed 的日期')
        events = [
            {'date': day, 'kind': 'submit', 'full': True, 'elapsedMs': 1500, 'assisted': True}
            for _ in range(5)
        ] + [{'date': day, 'kind': 'submit', 'full': True, 'elapsedMs': 1500, 'assisted': False}]
        tasks = {t['id']: t for t in duel.daily_tasks(events, day)}
        self.assertEqual(tasks['correct']['progress'], 1)
        self.assertEqual(tasks['speed']['progress'], 1)

    def test_hint_assisted_fast_full_score_does_not_advance_daily_tasks(self):
        self.now_ms = self.day_with_tasks()
        b = self.start()['battle']
        bid = b['id']
        hinted = self.call(
            'duel_skill', id=bid, rev=b['revision'], skill='hint', key='hint-1',
            now_ms=self.now_ms + 500,
        )['battle']
        out = self.call(
            'duel_submit', id=bid, rev=hinted['revision'], round=0,
            answer=self.standard_for_current(bid), key='sub-1', now_ms=self.now_ms + 1500,
        )
        self.assertEqual(out['battle']['feedback']['outcomeKind'], 'assisted_win')
        tasks = {t['id']: t for t in out['profile']['dailyTasks']}
        self.assertEqual(tasks['correct']['progress'], 0)
        self.assertEqual(tasks['speed']['progress'], 0)


if __name__ == '__main__':
    unittest.main()
