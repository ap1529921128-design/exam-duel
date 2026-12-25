import json
import tempfile
import unittest
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bank import parse_paper, grade, examples
from engine import new_project, apply, report, recommend
from server import Store, Conflict, wiki_page

PAPER = """单选|流程|2|哪一步先做？|复核/入库|A|先查依据|30
多选|流程|4|要哪些信息？|日期/备注/编号|AC|逐项核对|90
判断|例外|1|是否允许代签？||错|本人复核|300
填空|术语|3|写出部门简称||总务处~总务|核对全称|60"""
START = 1_800_000_000


def task():
    return new_project('测试', parse_paper(PAPER), 6, 8)


def answer(s, i, text, confidence='很确定', now=START, mode='独立'):
    apply(s, dict(action='start', mode=mode, pick=i), now)
    apply(s, dict(action='submit', answer=text, confidence=confidence), now + 1)
    apply(s, dict(action='end'), now + 2)


class PaperTests(unittest.TestCase):
    def test_types_order_and_alternatives(self):
        items = parse_paper(PAPER)
        for item, reply in zip(items, ['a', 'CA', '错误', ' 总务 ']):
            self.assertEqual(grade(item, reply)[0], item['points'])
        self.assertEqual(grade(items[1], 'A')[0], 0)
        items[1]['partial'] = 1
        self.assertEqual(grade(items[1], 'C')[0], 1)
        self.assertEqual(grade(items[1], 'BC')[0], 0)
        self.assertEqual(grade(items[1], 'AAC')[0], 0)

    def test_import_is_checked(self):
        for bad in ['单选|流程|2|题目|一/二|D', '判断|流程|-1|题目||对', '填空|章|NaN|词||字']:
            with self.subTest(row=bad), self.assertRaisesRegex(ValueError, '2'):
                parse_paper(PAPER.splitlines()[0] + '\n' + bad)

    def test_ungraded_is_distinct(self):
        self.assertIsNone(grade(parse_paper('填空|流程|2|填入代号||')[0], 'X')[0])
        self.assertIsNone(grade(parse_paper('简答|流程|4|如何处理||先补交，再复核')[0], '补交')[0])

    def test_writing_evidence(self):
        q = examples('math')[-1]
        original = '每件能贡献 80 − 50 = 30 元。合计需要 36,000 + 9,000 = 45,000 元。至少卖 1,500 件。'
        self.assertEqual(grade(q, original)[0], 6)
        self.assertEqual(grade(q, '目标利润、贡献、销量')[0], 0)
        self.assertEqual(grade(q, '只是说 11500 件')[0], 0)
        self.assertEqual(grade(q, original + ' 45000/30=1500，1500*30-36000=9000。')[0], 10)
        self.assertEqual(grade(q, '(80-50)×q-36000=9000，q=1500件，1500×30-36000=9000')[0], 10)

    def test_paste_json_roundtrip(self):
        for name in ['unit', 'math']:
            qs = examples(name)
            self.assertEqual(qs, parse_paper(json.dumps(qs, ensure_ascii=False)))
            for q in qs:
                if q['answer']:
                    response = q['answer'].split('~')[0] if q['type'] == '填空' else q['answer']
                    self.assertEqual(grade(q, response)[0], q['points'], q['stem'])

    def test_step_boundaries_and_contradictions(self):
        q = examples('math')[0]
        lines = '60-40=20\n20000+4000=24000\n24000/20=1200\n1200件\n1200×20-20000=4000'
        self.assertEqual(grade(q, lines)[0], 10)
        for invalid in ['60-40=20+1', '160-40=20', '60-40=20.5', '-1200件', '60-40=20%']:
            with self.subTest(answer=invalid):
                self.assertEqual(grade(q, invalid)[0], 0)
        for doubtful in ['答案不是1200件', '1200件是错误的', '1200件，最终为1300件']:
            self.assertIsNone(grade(q, doubtful)[0])

    def test_missing_answer_even_when_blank(self):
        q = parse_paper('简答|材料|4|如何处理||')[0]
        self.assertIsNone(grade(q, '')[0])

    def test_delimiters_in_quoted_text_and_empty_tsv_answer(self):
        for sep in [',', '|', '\t']:
            q = parse_paper(sep.join(['填空', '自编', '1', '"材料,编号|审查\t移交"', '', '复核']))[0]
            self.assertEqual(q['stem'], '材料,编号|审查\t移交')
        q = parse_paper('判断\t流程\t1\t题设规定\t\t')[0]
        self.assertEqual(q['answer'], '')


class CoachingTests(unittest.TestCase):
    def test_blank_confidence_and_selected_answers(self):
        for confidence in ('没把握', '纯蒙的'):
            for q in [*task()['items'], examples('math')[0]]:
                with self.subTest(confidence=confidence, kind=q['type']):
                    s = new_project('空答', [q], 1, 1)
                    answer(s, 0, '  \n', confidence)
                    a = s['attempts'][0]
                    self.assertEqual((a['answer'], a['score'], a['cause']), ('', 0, '记忆缺口'))
                    self.assertEqual(a['confidence'], confidence)
                    self.assertFalse(a['skip'])
            s = task()
            answer(s, 1, 'AC', confidence)
            self.assertEqual(s['attempts'][0]['score'], 4)
            self.assertEqual(report(s, START + 2)['weak'][0]['cause'], '拿不准')
        s = new_project('待核', parse_paper('简答|流程|2|应如何处理||'), 1, 2)
        answer(s, 0, '', '没把握')
        self.assertEqual(report(s, START + 5)['weak'][0]['cause'], '待复核')
        for confidence in ('很确定', '未填'):
            with self.assertRaises(ValueError):
                answer(task(), 0, '', confidence)
        with self.assertRaises(ValueError):
            answer(task(), 0, 'D', '纯蒙的')

    def test_retry_keeps_position_and_first_score(self):
        s = task()
        apply(s, dict(action='start', mode='续卷'), START)
        apply(s, dict(action='submit', confidence='没把握'), START + 1)
        for index, value in enumerate(('B', 'A')):
            apply(s, dict(action='retry', index=index), START + 2 + index * 2)
            run = s['run']
            self.assertEqual((run['pos'], run['draft'], run['feedback']), (0, '', None))
            self.assertEqual(run['ids'], [0, 1, 2])
            apply(s, dict(action='submit', answer=value, confidence='很确定'), START + 3 + index * 2)
            self.assertEqual(s['attempts'][-1]['retry_of'], index)
        self.assertEqual([a['score'] for a in s['attempts']], [0, 0, 2])
        r = report(s, START + 6)
        self.assertEqual((r['corrected'], r['earned'], r['verified']), (1, 0, 0))
        apply(s, dict(action='next'), START + 6)
        self.assertEqual(s['run']['pos'], 1)
        apply(s, dict(action='submit', answer='AC', confidence='很确定'), START + 7)
        self.assertTrue(s['attempts'][-1]['valid'])
        self.assertNotIn('retry_of', s['attempts'][-1])
        apply(s, dict(action='end'), START + 8)
        answer(s, 0, 'A', now=START + 6 * 3600 + 5)
        self.assertEqual(report(s, START + 86400)['regained'], 2)

    def test_retry_from_history_preserves_unfinished_draft(self):
        s = task()
        apply(s, dict(action='start', mode='续卷'), START)
        apply(s, dict(action='skip'), START + 1)
        apply(s, dict(action='next'), START + 2)
        apply(s, dict(action='draft', answer='AC'), START + 3)
        with self.assertRaises(ValueError):
            apply(s, dict(action='retry', index=0), START + 4)
        apply(s, dict(action='reveal', index=0), START + 5)
        apply(s, dict(action='retry', index=0), START + 6)
        self.assertEqual(s['run']['ids'], [0])
        apply(s, dict(action='submit', answer='A', confidence='很确定'), START + 7)
        apply(s, dict(action='next'), START + 8)
        self.assertEqual(s['last_round'], [0])
        self.assertEqual((s['run']['mode'], s['run']['pos'], s['run']['draft']), ('续卷', 1, 'AC'))
        self.assertTrue(s['attempts'][0]['skip'])
        self.assertTrue(s['attempts'][1]['correction'])
        self.assertEqual(report(s, START + 9)['first_n'], 0)

    def test_retry_step_retains_scope_and_score(self):
        s = new_project('计算', examples('math'), 6, 9)
        apply(s, dict(action='start', mode='快练', seconds=180), START)
        apply(s, dict(action='submit', answer='', confidence='纯蒙的'), START + 1)
        apply(s, dict(action='retry', index=0), START + 2)
        apply(s, dict(action='submit', answer='60-40=20', confidence='很确定'), START + 3)
        self.assertEqual(s['attempts'][-1]['step'], 0)
        self.assertEqual(s['attempts'][-1]['score'], 2)
        self.assertFalse(s['attempts'][-1]['valid'])
        self.assertEqual(report(s, START + 4)['first_n'], 0)

    def test_old_skip_retest_clock_starts_when_revealed(self):
        s = task()
        apply(s, dict(action='start', mode='独立', pick=0), START)
        apply(s, dict(action='skip'), START + 1)
        apply(s, dict(action='end'), START + 2)
        del s['exposure']
        shown = START + 86400
        apply(s, dict(action='reveal', index=0), shown)
        ready = shown + 6 * 3600
        weak = report(s, shown)['weak'][0]
        self.assertEqual((weak['due'], weak['independent_at']), (ready, ready))
        self.assertNotIn(0, recommend(s, ready - 1))
        self.assertIn(0, recommend(s, ready))
        answer(s, 0, 'A', now=ready - 2)
        self.assertTrue(s['attempts'][-1]['correction'])
        self.assertEqual(report(s, ready)['verified'], 0)
        answer(s, 0, 'A', now=ready + 6 * 3600)
        self.assertEqual(report(s, ready + 86400)['verified'], 1)

    def test_scope_and_time(self):
        s = task()
        s['scope'] = ['流程', '例外']
        self.assertEqual(recommend(s, START, seconds=31), [0])
        self.assertEqual(recommend(s, START, seconds=20), [])
        self.assertNotIn(3, recommend(s, START))
        self.assertLess(recommend(s, START).index(0), recommend(s, START).index(2))
        with self.assertRaises(ValueError):
            apply(s, dict(action='start', mode='独立', pick=3), START)

    def test_three_questions_and_resume(self):
        s = task()
        s['done'] = 1
        apply(s, dict(action='start', mode='续卷'), START)
        self.assertEqual(s['run']['ids'], [1, 2, 3])
        apply(s, dict(action='draft', answer='AC'), START)
        self.assertEqual(s['run']['draft'], 'AC')
        apply(s, dict(action='submit', answer='AC', confidence='很确定'), START + 3)
        apply(s, dict(action='next'), START + 4)
        self.assertEqual(s['run']['ids'][s['run']['pos']], 2)

    def test_guess_does_not_verify(self):
        s = task()
        answer(s, 0, 'A', '纯蒙的')
        r = report(s, START + 5)
        self.assertEqual(r['earned'], 2)
        self.assertEqual(r['verified'], 0)
        self.assertEqual(r['weak'][0]['id'], 0)
        self.assertEqual(r['weak'][0]['lost'], 0)
        self.assertEqual((r['low'], r['high']), (2, 10))

    def test_error_correction_independent_retest(self):
        s = task()
        answer(s, 1, 'A')
        self.assertEqual(report(s, START + 5)['weak'][0]['cause'], '多选漏项')
        answer(s, 1, 'A', now=START + 5)
        answer(s, 1, 'AC', now=START + 30)
        r = report(s, START + 40)
        self.assertEqual(len(r['weak']), 1)
        self.assertEqual(r['weak'][0]['lost'], 4)
        self.assertEqual(r['earned'], 0)
        self.assertEqual(r['corrected'], 1)
        answer(s, 1, 'AC', now=START + 86400)
        r = report(s, START + 86405)
        self.assertEqual(r['regained'], 4)
        self.assertEqual(r['weak'], [])
        self.assertEqual(r['first_correct'], 0)
        self.assertEqual(r['verified'], 1)

    def test_retest_interval_and_adaptive_priority(self):
        s = task()
        answer(s, 0, 'B')
        due = report(s, START + 5)['weak'][0]['due']
        self.assertGreater(due, START)
        self.assertLess(due, START + 86400)
        self.assertEqual(recommend(s, due + 1)[0], 0)
        answer(s, 0, 'A', now=START + 86400)
        self.assertNotIn(0, recommend(s, START + 86402))
        self.assertIn(0, recommend(s, START + 86400 * 10))

    def test_estimate_by_type(self):
        s = new_project(
            '样卷',
            parse_paper('单选|测试|60|一|甲/乙|A\n填空|测试|20|二||乙\n简答|测试|20|三||丙'),
            60,
            85,
        )
        for i, n in enumerate([48, 12, 12]):
            answer(s, i, 'A', now=START + i * 5)
            apply(s, dict(action='regrade', index=i, score=n, reason='指定卷面细则'), START + 20)
        r = report(s, START + 30)
        self.assertEqual((r['low'], r['high'], r['gap']), (72, 72, 13))
        self.assertEqual(s['attempts'][0]['original'], 60)
        self.assertEqual(len(s['attempts']), 3)
        with self.assertRaises(ValueError):
            apply(s, dict(action='regrade', index=2, score=21, reason='超出分值'), START + 40)

    def test_real_pass_does_not_require_all_topics(self):
        s = task()
        self.assertIsNone(report(s, START)['passed'])
        apply(s, dict(action='result', score=6), START)
        r = report(s, START)
        self.assertTrue(r['passed'])
        self.assertEqual(r['verified'], 0)

    def test_guidance_skip_and_later_independent(self):
        s = new_project('计算', examples('math'), 6, 9)
        answer(s, 0, s['items'][0]['answer'], mode='拆题')
        apply(s, dict(action='start', mode='独立', pick=1), START + 4)
        apply(s, dict(action='skip'), START + 5)
        apply(s, dict(action='end'), START + 6)
        self.assertEqual(report(s, START + 7)['verified'], 0)
        answer(s, 1, s['items'][1]['answer'], now=START + 10)
        self.assertEqual(report(s, START + 15)['verified'], 1)

    def test_exam_time_and_no_early_feedback(self):
        s = task()
        apply(s, dict(action='start', mode='模考', seconds=120), START)
        apply(s, dict(action='submit', answer='A', confidence='很确定'), START + 10)
        self.assertEqual(s['attempts'], [])
        apply(s, dict(action='draft', answer='AC'), START + 11)
        apply(s, dict(action='load'), START + 121)
        self.assertEqual(len(s['attempts']), 4)
        self.assertEqual(sum(a['score'] for a in s['attempts']), 6)
        apply(s, dict(action='load'), START + 130)
        self.assertEqual(len(s['attempts']), 4)

    def test_manual_full_mark_confirms_all_key_steps(self):
        s = new_project('计算', examples('math'), 6, 9)
        answer(s, 1, '45000/30=1500件，每件30元，倒推后月利润为9000元')
        apply(s, dict(action='regrade', index=0, score=10, reason='人工逐步复核等价解法'), START + 4)
        self.assertEqual(report(s, START + 5)['verified'], 1)
        apply(s, dict(action='regrade', index=0, score=8, reason='验算缺失'), START + 6)
        self.assertEqual(report(s, START + 7)['verified'], 0)

    def test_exposed_question_cannot_become_independent_by_quitting_hints(self):
        s = task()
        apply(s, dict(action='start', mode='拆题', pick=0), START)
        apply(s, dict(action='end'), START + 2)
        answer(s, 0, 'A', now=START + 20)
        self.assertTrue(s['attempts'][0]['correction'])
        self.assertEqual(report(s, START + 30)['verified'], 0)

    def test_automatic_practice_waits_after_correction(self):
        s = task()
        answer(s, 1, 'A')
        self.assertNotIn(1, recommend(s, START + 30))
        self.assertIn(1, recommend(s, START + 601))
        answer(s, 1, 'AC', now=START + 720)
        self.assertNotIn(1, recommend(s, START + 1800))
        self.assertIn(1, recommend(s, START + 7 * 3600))
        self.assertEqual(report(s, START + 1800)['weak'][0]['lost'], 4)

    def test_last_point_cannot_outrank_larger_loss_for_same_time(self):
        s = new_project(
            '分值',
            parse_paper('多选|章|20|范围|甲/乙/丙|AC||60||19\n单选|章|5|原则|甲/乙|A||60'),
            10,
            20,
        )
        answer(s, 0, 'A')
        answer(s, 1, 'B')
        self.assertEqual(recommend(s, START + 86401), [1, 0])

    def test_repeated_loss_is_prioritized_and_deduplicated(self):
        s = new_project('专项', parse_paper('判断|章|1|一||对\n判断|章|1|二||对'), 1, 2)
        answer(s, 0, '错')
        answer(s, 1, '错')
        answer(s, 1, '错', now=START + 86400)
        t = START + 90000
        self.assertEqual(recommend(s, t), [1, 0])
        r = report(s, t)
        self.assertEqual(sum(w['lost'] for w in r['weak']), 2)
        self.assertEqual(r['weak'][1]['misses'], 2)

    def test_partial_choice_does_not_verify_and_retest_needs_no_guess(self):
        s = task()
        s['items'][1]['partial'] = 3.5
        answer(s, 1, 'A')
        self.assertEqual(report(s, START + 5)['verified'], 0)
        answer(s, 1, 'AC', '纯蒙的', now=START + 86400)
        r = report(s, START + 86405)
        self.assertEqual(r['earned'], 4)
        self.assertEqual(r['verified'], 0)
        self.assertEqual(r['weak'][0]['cause'], '拿不准')

    def test_short_budget_uses_one_step_without_claiming_exam_points(self):
        s = new_project('计算', examples('math'), 6, 9)
        apply(s, dict(action='start', mode='快练', seconds=180), START)
        self.assertEqual(s['run']['mode'], '拆题')
        self.assertEqual(s['run']['step'], 0)
        apply(s, dict(action='submit', answer='60-40=20', confidence='很确定'), START + 3)
        self.assertEqual(s['attempts'][0]['score'], 2)
        self.assertEqual(report(s, START + 5)['first_n'], 0)
        self.assertEqual(report(s, START + 5)['weak'][0]['cause'], '待独立验证')
        with self.assertRaises(ValueError):
            apply(s, dict(action='regrade', index=0, score=10, reason='超出分步分值'), START + 6)

    def test_budget_too_short_reports_minimum(self):
        s = task()
        with self.assertRaisesRegex(ValueError, '30 秒'):
            apply(s, dict(action='start', mode='快练', seconds=20), START)

    def test_pending_answer_does_not_inherit_score_of_same_type(self):
        s = new_project('短答', parse_paper('简答|章|5|甲||回答甲\n简答|章|5|乙||回答乙'), 6, 8)
        answer(s, 0, '回答甲')
        answer(s, 1, '待确认')
        r = report(s, START + 5)
        self.assertEqual((r['low'], r['high']), (5, 10))
        self.assertEqual(r['weak'][0]['cause'], '待复核')
        apply(s, dict(action='regrade', index=1, score=2, reason='命中一项'), START + 6)
        r = report(s, START + 7)
        self.assertEqual((r['low'], r['high']), (7, 7))

    def test_compress_review_before_exam_without_looping(self):
        s = task()
        exam = START + 12 * 3600
        apply(
            s,
            dict(action='config', exam=datetime.fromtimestamp(exam).isoformat(timespec='minutes')),
            START,
        )
        answer(s, 0, 'A')
        due = report(s, START + 3)['next_due']
        self.assertGreaterEqual(due, START + 6 * 3600)
        self.assertLess(due + 30, exam)
        self.assertIn(0, recommend(s, due))
        answer(s, 0, 'A', now=due)
        self.assertIsNone(report(s, due + 3)['next_due'])
        with self.assertRaisesRegex(ValueError, '开考'):
            apply(s, dict(action='start', mode='快练'), exam + 1)

    def test_retest_can_focus_on_missing_relationship(self):
        s = new_project('计算', examples('math'), 6, 9)
        answer(s, 1, '80-50=30，36000+9000=45000，1500件')
        apply(s, dict(action='start', mode='专项', cause='步骤缺失', seconds=240), START + 5)
        self.assertEqual(s['run']['step'], 2)
        apply(s, dict(action='submit', answer='45000/30=1500', confidence='很确定'), START + 8)
        apply(s, dict(action='end'), START + 9)
        self.assertEqual(report(s, START + 10)['regained'], 0)
        apply(s, dict(action='start', mode='专项', cause='步骤缺失', seconds=240), START + 11)
        self.assertEqual(s['run']['step'], 4)

    def test_fresh_independent_answer_after_correction_updates_history(self):
        s = task()
        answer(s, 0, 'B')
        answer(s, 0, 'A', now=START + 601)
        self.assertEqual(report(s, START + 800)['regained'], 0)
        answer(s, 0, 'A', now=START + 86400)
        r = report(s, START + 86404)
        self.assertEqual(r['regained'], 2)
        self.assertEqual(r['verified'], 1)
        self.assertEqual(len(s['attempts']), 3)


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / 'practice.db')
        self.create = dict(action='create', name='综合', text=PAPER, limit=6, goal=8)
        self.data = self.store.call(self.create, START)

    def test_reimport_and_draft(self):
        self.assertEqual(self.store.call(self.create, START)['id'], self.data['id'])
        d = self.data
        for command in [dict(action='start', mode='快练'), dict(action='draft', answer='B')]:
            d = self.store.call(dict(**command, id=d['id'], rev=d['rev'], key=command['action']), START)
        reopened = Store(self.store.path).call(dict(action='load', id=d['id']), START)
        self.assertEqual(reopened['run']['draft'], 'B')
        self.assertNotIn('answer', reopened['items'][0])

    def test_unit_paper_recovers_six_points_only_after_next_day(self):
        data = self.store.call(
            dict(action='create', sample='unit', name='单位考核', limit=60, goal=85, prior='2|A|没把握'),
            START,
        )
        self.assertEqual(data['summary']['weak'][0]['lost'], 6)
        for day in (0, 1):
            now = START + day * 86400 + 60
            start = (
                dict(action='start', mode='专项', cause='多选漏项')
                if not day
                else dict(action='start', mode='独立', pick=1)
            )
            for cmd in [
                start,
                dict(action='submit', answer='ACD', confidence='很确定'),
                dict(action='next'),
            ]:
                data = Store(self.store.path).call(
                    {**cmd, 'id': data['id'], 'rev': data['rev'], 'key': str(data['rev'])}, now
                )
            self.assertEqual(data['summary']['regained'], 6 if day else 0)
            self.assertEqual(data['summary']['corrected'], 1)
            self.assertEqual(data['attempts'][-1]['delta'], 6 if day else None)
        self.assertEqual(data['summary']['verified'], 1)
        self.assertEqual(data['summary']['weak'], [])
        self.assertEqual([a['score'] for a in data['attempts']], [4, 10, 10])

    def test_retries_and_conflicts(self):
        d = self.data
        d = self.store.call(
            dict(action='start', mode='快练', key='start', rev=d['rev'], id=d['id']), START
        )
        req = dict(
            action='submit', key='choice', rev=d['rev'], id=d['id'], answer='A', confidence='很确定'
        )
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda _: self.store.call(req, START + 1), range(2)))
        self.assertEqual(replies[0]['rev'], replies[1]['rev'])
        self.assertEqual(len(replies[0]['attempts']), 1)
        with self.assertRaises(Conflict):
            self.store.call({**req, 'key': 'other-tab'}, START + 2)
        self.assertEqual(len(self.store.call(dict(action='load', id=d['id']), START + 3)['attempts']), 1)

    def test_wiki_read_scope(self):
        with self.assertRaises(ValueError):
            wiki_page('../AGENTS.md')
        with self.assertRaises(ValueError):
            wiki_page('C:/Windows/win.ini')

    def test_rename_follows_current_name_and_preserves_progress(self):
        d = self.data
        self.store.call(dict(action='config', name='新名称', id=d['id'], key='edit', rev=0), START + 1)
        self.assertEqual(self.store.call({**self.create, 'name': '新名称'}, START + 2)['id'], d['id'])
        old = self.store.call(self.create, START + 3)
        self.assertNotEqual(old['id'], d['id'])
        with self.assertRaises(ValueError):
            self.store.call(
                dict(action='config', name='新名称', id=old['id'], key='edit', rev=0), START + 4
            )

    def test_retry_after_progress_and_reuse_of_key(self):
        d = self.data
        first = dict(action='start', mode='续卷', id=d['id'], key='open', rev=0)
        self.store.call(first, START)
        self.store.call(dict(action='draft', answer='B', id=d['id'], key='write', rev=1), START + 1)
        self.assertEqual(self.store.call(first, START + 2)['run']['draft'], 'B')
        with self.assertRaises(Conflict):
            self.store.call({**first, 'mode': '模考'}, START + 3)

    def test_import_previously_answered_paper(self):
        options = {
            **self.create,
            'name': '旧卷',
            'done': 1,
            'prior': '1|B|很确定\n2|AC|纯蒙的\n3|错|已看解析',
        }
        d = self.store.call(options, START)
        self.assertEqual(d['summary']['first_n'], 2)
        self.assertEqual(d['summary']['earned'], 4)
        self.assertEqual(d['summary']['verified'], 0)
        self.assertEqual(
            [w['cause'] for w in d['summary']['weak']], ['判断偏差', '拿不准', '待独立验证']
        )
        resumed = self.store.call(
            dict(action='start', mode='续卷', id=d['id'], rev=0, key='begin'), START + 1
        )
        self.assertEqual(resumed['run']['ids'], [3])
        self.assertEqual(len(self.store.call(options, START + 3)['attempts']), 3)

    def test_bad_previous_answers_are_rejected_atomically(self):
        for prior in ['1|B\n1|A', '1|D', '2|AA', '3|不知道', '0|A', '1.5|A', '1|B|随便']:
            with self.subTest(prior=prior), self.assertRaisesRegex(ValueError, '已有作答'):
                self.store.call({**self.create, 'name': '坏卷', 'prior': prior}, START)
        self.assertEqual(len(self.store.call(dict(action='list'))['projects']), 1)
