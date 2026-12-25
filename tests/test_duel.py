import copy
import json
import random
import unittest

from bank import clean_question, grade
import duel


def make_q(kind='单选', stem='演练题干', answer='B', options=None, points=10, seconds=30, **extra):
    if options is None:
        options = ['甲', '乙', '丙', '丁']
    row = {
        'type': kind,
        'topic': '演练考点',
        'points': points,
        'stem': stem,
        'options': options if kind in ('单选', '多选') else [],
        'answer': answer,
        'note': '先圈出必要条件和例外范围。',
        'seconds': seconds,
        'source': '单元测试自编规则',
        'partial': extra.pop('partial', 4),
    }
    q = clean_question(row)
    q.update(extra)
    return q


def make_rubric_q(stem='计算并验证', negation_unsafe=True):
    row = {
        'type': '简答',
        'topic': '目标利润',
        'points': 10,
        'stem': stem,
        'options': [],
        'answer': '单位贡献30元，销量100件。',
        'note': '写出单位贡献和销量关系。',
        'seconds': 90,
        'source': '自编评分细则题',
        'rubric': [
            {'label': '单位贡献', 'points': 5, 'accept': ['30元'], 'key': True},
            {'label': '销量', 'points': 5, 'accept': ['100件'], 'key': True},
        ],
    }
    return clean_question(row)


def deck(n=5, **kwargs):
    return [
        make_q(stem=f'第 {i + 1} 题：下列哪项符合演练规则？', answer='B', **kwargs)
        for i in range(n)
    ]


def ghost_empty():
    return duel.ghost_profile([])


def new_game(questions=None, **overrides):
    cfg = {
        'id': 'b1',
        'mode': 'story',
        'chapterId': 'ch1',
        'sourceLabel': '测试章节',
        'scopeLabel': '单据复核',
        'opponentMode': 'standard',
        'assist': 'standard',
        'difficulty': 'normal',
        'seed': 42,
    }
    cfg.update(overrides.pop('config', {}))
    cfg.update(overrides)
    qs = deck(5) if questions is None else questions
    return duel.new_battle(cfg, qs, ghost_empty(), 1_000_000)


class AnswerHelpersTests(unittest.TestCase):
    def test_canonical_and_display_fill_synonyms(self):
        q = make_q('填空', answer='五~周五~星期五', options=[])
        self.assertEqual(duel.canonical_answer(q), '五')
        self.assertEqual(duel.display_answer(q), '五 / 周五 / 星期五')
        self.assertEqual(duel.canonical_answer(make_q('单选', answer='b')), 'B')

    def test_standard_answer_always_grades_full_for_synonym_and_rubric(self):
        qs = [make_q('填空', answer='五~周五', options=[]), make_rubric_q()]
        for q in qs:
            ans = duel.standard_answer(q)
            self.assertIsInstance(ans, str)
            score, _ = grade(q, ans)
            self.assertEqual(score, q['points'])

    def test_standard_answer_rejects_unstable_rubric(self):
        synonym = make_q('填空', answer='密令甲~密令乙', options=[])
        self.assertEqual(duel.standard_answer(synonym), '密令甲')
        q2 = make_q('简答', stem='自由发挥', answer='参考答案', options=[])
        with self.assertRaises(ValueError):
            duel.standard_answer(dict(q2, answer=''))

    def test_standard_answer_real_bank_math_rubric(self):
        from bank import examples
        for q in examples('math'):
            ans = duel.standard_answer(q)
            self.assertEqual(grade(q, ans)[0], q['points'])
            self.assertEqual(duel.eligibility(q, allow_rubric=True), '')

    def test_eligibility_rules(self):
        self.assertEqual(duel.eligibility(make_q()), '')
        rub = make_rubric_q()
        self.assertTrue(duel.eligibility(rub))
        self.assertEqual(duel.eligibility(rub, allow_rubric=True, rated=False), '')
        self.assertTrue(duel.eligibility(rub, allow_rubric=False, rated=True))
        self.assertTrue(duel.eligibility(dict(make_q(), answer=''), rated=True))
        self.assertTrue(duel.eligibility({'type': '怪题', 'stem': 'x'}))

    def test_public_question_whitelist_and_opaque_flag(self):
        q = make_q(flag='0123456789ab', category='工会经费')
        q['uid'] = 'custom'
        pub = duel.public_question(q)
        self.assertEqual(pub['uid'], duel.question_uid(q))
        self.assertEqual(pub['category'], '工会经费')
        self.assertEqual(pub['flag'], '0123456789ab')
        for secret in ('answer', 'note', 'source', 'rubric'):
            self.assertNotIn(secret, pub)
        self.assertEqual(duel.public_question(make_q(flag='fr'))['flag'], '')

    def test_question_limit_bounds_and_assists(self):
        q = make_q(seconds=30)
        self.assertEqual(duel.question_limit_ms(q), 30000)
        self.assertEqual(duel.question_limit_ms(q, 'relaxed'), 48000)
        self.assertIsNone(duel.question_limit_ms(q, 'untimed'))
        self.assertEqual(duel.question_limit_ms(make_q(seconds=1), 'standard'), 10000)
        self.assertEqual(duel.question_limit_ms(make_q(seconds=500), 'standard'), 60000)
        self.assertEqual(duel.question_limit_ms(make_q(seconds=10), 'standard', 'easy'), 12000)
        with self.assertRaises(ValueError):
            duel.question_limit_ms(q, 'unknown')
        with self.assertRaises(ValueError):
            duel.question_limit_ms(q, 'standard', 'unknown')

    def test_wrong_answer_valid_and_below_full(self):
        rng = random.Random(7)
        qs = [
            make_q('单选', answer='B'),
            make_q('多选', answer='AC', partial=4),
            make_q('判断', answer='对', options=[]),
            make_q('填空', answer='复核~复审', options=[]),
            make_rubric_q(),
        ]
        for q in qs:
            for _ in range(20):
                ans = duel.wrong_answer(q, rng)
                score, _ = grade(q, ans)
                self.assertIsNotNone(score)
                self.assertLess(score, q['points'])

    def test_question_uid_stable(self):
        a = make_q()
        b = make_q()
        self.assertEqual(duel.question_uid(a), duel.question_uid(b))
        self.assertNotEqual(duel.question_uid(a), duel.question_uid(make_q(answer='C')))


class GhostProfileTests(unittest.TestCase):
    def sample(self, uid, answer='A', seconds=10, score=10, points=10, at=1, assisted=False):
        return dict(uid=uid, answer=answer, seconds=seconds, score=score, points=points, atMs=at, assisted=assisted)

    def test_empty_profile(self):
        g = duel.ghost_profile([])
        self.assertFalse(g['ready'])
        self.assertEqual(g['sampleCount'], 0)
        self.assertIsNone(g['medianSeconds'])
        self.assertEqual(g['byQuestion'], {})

    def test_median_smoothing_and_assisted_exclusion(self):
        samples = [
            self.sample('a', seconds=10, score=10),
            self.sample('b', seconds=20, score=0),
            self.sample('c', seconds=30, score=10),
            self.sample('d', seconds=999, score=10, assisted=True),
        ]
        g = duel.ghost_profile(samples)
        self.assertEqual(g['sampleCount'], 3)
        self.assertEqual(g['medianSeconds'], 20)
        self.assertEqual(g['accuracySamples'], 3)
        self.assertAlmostEqual(g['accuracy'], 3 / 5)
        self.assertTrue(g['ready'])
        self.assertNotIn('d', g['byQuestion'])

    def test_latest_by_question_and_ready_threshold(self):
        samples = [
            self.sample('a', answer='C', seconds=12, at=10),
            self.sample('a', answer='B', seconds=8, at=20),
            self.sample('b', answer='D', seconds=None, at=15),
        ]
        g = duel.ghost_profile(samples)
        self.assertEqual(g['byQuestion']['a']['answer'], 'B')
        self.assertEqual(g['byQuestion']['a']['seconds'], 8)
        self.assertEqual(g['sampleCount'], 2)
        self.assertFalse(g['ready'])
        samples.append(self.sample('c', answer='A', seconds=10, at=30))
        self.assertTrue(duel.ghost_profile(samples)['ready'])
        same_uid = [self.sample('z', seconds=5 + i, at=i) for i in range(3)]
        self.assertEqual(len(duel.ghost_profile(same_uid)['byQuestion']), 1)
        self.assertTrue(duel.ghost_profile(same_uid)['ready'])


class InitAndViewTests(unittest.TestCase):
    def test_initial_state_and_determinism(self):
        a = new_game()
        b = new_game()
        self.assertEqual(a, b)
        self.assertTrue(a['rated'])
        self.assertEqual(a['unratedReason'], '')
        self.assertEqual(a['playerHp'], 100)
        self.assertEqual(a['focus'], 2)
        self.assertEqual(a['phase'], 'question')
        self.assertEqual(len(a['plans']), 5)
        for plan, q in zip(a['plans'], a['questions']):
            self.assertEqual(plan['source'], 'standard')
            self.assertEqual(grade(q, plan['answer'])[0], q['points'])

    def test_new_battle_validates_inputs_without_side_effects(self):
        with self.assertRaises(ValueError):
            new_game(questions=deck(2))
        with self.assertRaises(ValueError):
            new_game(config={'mode': 'bad'})
        with self.assertRaises(ValueError):
            new_game(config={'assist': 'bad'})
        with self.assertRaises(ValueError):
            new_game(questions=[make_q(answer=''), *deck(4)])

    def test_rated_conditions_and_reasons(self):
        self.assertFalse(new_game(deck(3))['rated'])
        self.assertIn('5', new_game(deck(3))['unratedReason'])
        self.assertFalse(new_game(config={'assist': 'relaxed'})['rated'])
        self.assertFalse(new_game(config={'assist': 'untimed'})['rated'])
        self.assertFalse(new_game(config={'mode': 'revenge'})['rated'])
        self.assertFalse(new_game(config={'opponentMode': 'ghost'})['rated'])
        g_ready = duel.ghost_profile([
            {'uid': 'x', 'answer': 'B', 'seconds': 5, 'score': 10, 'points': 10, 'atMs': 1, 'assisted': False},
            {'uid': 'y', 'answer': 'B', 'seconds': 6, 'score': 10, 'points': 10, 'atMs': 2, 'assisted': False},
            {'uid': 'z', 'answer': 'B', 'seconds': 7, 'score': 10, 'points': 10, 'atMs': 3, 'assisted': False},
        ])
        cfg = dict(mode='free', opponentMode='ghost', assist='standard')
        rated_ghost = duel.new_battle(cfg, deck(5), g_ready, 1000)
        self.assertTrue(rated_ghost['rated'])

    def test_rated_candidate_rejects_rubric_and_allows_unrated_rubric(self):
        qs = deck(4) + [make_rubric_q()]
        with self.assertRaises(ValueError):
            new_game(qs)
        s = new_game(qs, mode='free', assist='relaxed', allowRubric=True)
        self.assertFalse(s['rated'])

    def test_view_does_not_leak_unresolved_secrets_or_mutate_state(self):
        secret = '绝密口令甲乙丙'
        qs = deck(5)
        qs[0] = make_q('填空', stem='输入本场暗号', answer=f'{secret}~暗号二', options=[])
        cfg = {'opponentMode': 'ai'}
        moves = {duel.question_uid(q): {'answer': secret, 'seconds': 5} for q in qs[:1]}
        for q in qs[1:]:
            moves[duel.question_uid(q)] = {'answer': 'B', 'seconds': 10}
        s = duel.new_battle(dict(id='ai-leak', mode='free', **cfg), qs, ghost_empty(), 1000, moves)
        snap = duel.view(s, 2000)
        blob = json.dumps(snap, ensure_ascii=False)
        self.assertNotIn(secret, blob)
        self.assertNotIn('bossAnswer', blob)
        self.assertNotIn('plans', blob)
        self.assertNotIn('note', snap['question'])
        self.assertNotIn('answer', snap['question'])
        snap['question']['options'].append('篡改')
        snap['question']['stem'] = '篡改题干'
        snap['roundState']['hidden'].append(3)
        self.assertEqual(s['questions'][0]['options'], [])
        self.assertEqual(s['questions'][0]['stem'], '输入本场暗号')
        self.assertEqual(s['round']['hidden'], [])

    def test_opponent_modes_plans(self):
        qs = deck(4)
        ghost = duel.ghost_profile([
            {'uid': duel.question_uid(qs[0]), 'answer': 'D', 'seconds': 15, 'score': 0, 'points': 10, 'atMs': 10, 'assisted': False},
            {'uid': 'u2', 'answer': 'B', 'seconds': 8, 'score': 10, 'points': 10, 'atMs': 11, 'assisted': False},
            {'uid': 'u3', 'answer': 'A', 'seconds': 9, 'score': 10, 'points': 10, 'atMs': 12, 'assisted': False},
        ])
        s = duel.new_battle(
            dict(id='g', mode='free', opponentMode='ghost', assist='relaxed'), qs, ghost, 1000
        )
        self.assertEqual(s['plans'][0]['source'], 'ghost-replay')
        self.assertEqual(s['plans'][0]['answer'], 'D')
        self.assertAlmostEqual(s['plans'][0]['seconds'], 15)
        self.assertEqual(grade(qs[0], s['plans'][0]['answer'])[0], 0)
        self.assertEqual(s['plans'][1]['source'], 'ghost-pace')
        ai_moves = {
            duel.question_uid(qs[0]): {'answer': 'A', 'seconds': 5},
            duel.question_uid(qs[1]): {'answer': 'ZZZ', 'seconds': 4},
            # qs[2] 缺失
            duel.question_uid(qs[3]): {'answer': 'C', 'seconds': None},
        }
        ai_s = duel.new_battle(
            dict(id='a', mode='free', opponentMode='ai', assist='relaxed'), qs, ghost_empty(), 1000, ai_moves
        )
        self.assertEqual(ai_s['plans'][0]['source'], 'ai')
        self.assertEqual(ai_s['plans'][0]['answer'], 'A')
        self.assertEqual(ai_s['plans'][3]['answer'], 'C')
        self.assertEqual(ai_s['plans'][1]['source'], 'ai-fallback')
        self.assertTrue(ai_s['plans'][1]['aiFallback'])
        self.assertEqual(ai_s['plans'][2]['source'], 'ai-fallback')


class ExchangeMatrixTests(unittest.TestCase):
    def test_fast_win_damage_focus_combo_under3s(self):
        s = new_game()
        hp_boss = s['bossHp']
        duel.submit(s, 'B', now_ms=1_000_000 + 2500)
        fb = s['feedback']
        limit_ms = s['round']['limitMs']
        speed_bonus = round(8 * max(0, 1 - 2500 / limit_ms))
        expected = round((20 + speed_bonus) * 1.0)
        self.assertEqual(fb['outcomeKind'], 'fast_win')
        self.assertEqual(fb['elapsedMs'], 2500)
        self.assertEqual(fb['damageToBoss'], expected)
        self.assertEqual(fb['damageToPlayer'], 0)
        self.assertEqual(s['bossHp'], max(0, hp_boss - expected))
        self.assertEqual(s['combo'], 1)
        self.assertEqual(s['focus'], 3)
        self.assertEqual(s['phase'], 'feedback')
        self.assertEqual(s['stats']['under3s'], 1)
        self.assertEqual(len(s['history']), 1)

        boundary = new_game()
        duel.submit(boundary, 'B', now_ms=1_000_000 + 3000)
        self.assertEqual(boundary['stats']['under3s'], 0)

    def test_slow_win_and_untimed(self):
        s = new_game()
        plan_sec = duel.effective_boss_seconds(s)
        late_ms = int(plan_sec * 1000) + 1200
        duel.submit(s, 'B', now_ms=1_000_000 + late_ms)
        fb = s['feedback']
        self.assertEqual(fb['outcomeKind'], 'slow_win')
        self.assertEqual(fb['damageToBoss'], 14)
        self.assertEqual(fb['damageToPlayer'], max(3, round(s['bossPower'] * 0.35)))
        self.assertEqual(s['combo'], 1)

        u = new_game(config={'assist': 'untimed'})
        duel.submit(u, 'B', now_ms=1_000_000 + 120000)
        self.assertEqual(u['feedback']['outcomeKind'], 'slow_win')
        self.assertEqual(u['feedback']['damageToPlayer'], 0)
        self.assertIsNone(u['round']['limitMs'])

    def test_assisted_win_and_partial_and_wrong(self):
        s = new_game()
        s['focus'] = 3
        duel.skill(s, 'hint', 1_000_100)
        duel.submit(s, 'B', 1_000_500)
        self.assertEqual(s['feedback']['outcomeKind'], 'assisted_win')
        self.assertEqual(s['feedback']['damageToBoss'], 12)
        self.assertEqual(s['feedback']['damageToPlayer'], 0)
        self.assertEqual(s['stats']['assisted'], 1)

        m = make_q('多选', answer='ACD', partial=4, options=['一', '二', '三', '四'])
        p = new_game([m] + deck(4), mode='free', assist='relaxed', allowRubric=True)
        duel.submit(p, 'AC', 1_001_000)
        self.assertEqual(p['feedback']['outcomeKind'], 'partial')
        self.assertEqual(p['feedback']['playerScore'], 4)
        self.assertEqual(p['feedback']['damageToBoss'], round(12 * 0.4))
        self.assertEqual(p['combo'], 0)

        p2 = new_game([m] + deck(4), mode='free', assist='relaxed')
        duel.submit(p2, 'AB', 1_001_000)  # 错选 B，不得 partial
        self.assertEqual(p2['feedback']['playerScore'], 0)
        self.assertIn(p2['feedback']['outcomeKind'], ('wrong', 'both_wrong'))
        self.assertEqual(p2['bossStreak'], 1)

    def test_wrong_streak_escalation_and_reset(self):
        s = new_game()
        base_power = s['bossPower']
        damages = []
        for i in range(3):
            opened = s['round']['openedMs']
            duel.submit(s, 'A', opened + 2000)
            damages.append(s['feedback']['damageToPlayer'])
            self.assertEqual(s['combo'], 0)
            duel.advance(s, opened + 3000, expected_round=i)
        self.assertEqual(damages[0], base_power)
        self.assertEqual(damages[1], base_power + 2)
        self.assertEqual(damages[2], base_power + 4)
        duel.submit(s, 'B', s['round']['openedMs'] + 2000)
        self.assertEqual(s['combo'], 1)
        self.assertEqual(s['bossStreak'], 0)

    def test_both_wrong_reduces_damage(self):
        q = make_q()
        ai_moves = {duel.question_uid(x): {'answer': 'A', 'seconds': 8} for x in deck(5)}
        s = duel.new_battle(dict(id='ab', mode='free', opponentMode='ai', assist='relaxed'), deck(5), ghost_empty(), 0, ai_moves)
        duel.submit(s, 'C', now_ms=1000)
        self.assertEqual(s['feedback']['outcomeKind'], 'both_wrong')
        self.assertEqual(s['feedback']['damageToBoss'], 0)
        self.assertEqual(s['feedback']['damageToPlayer'], round(s['bossPower'] * 0.5))

    def test_ungraded_is_neutral(self):
        rub = make_rubric_q()
        s = new_game([rub] + deck(4), mode='free', assist='relaxed', allowRubric=True)
        hp = (s['playerHp'], s['bossHp'])
        duel.submit(s, '不是30元，应该是100件', now_ms=1_005_000)
        self.assertEqual(s['feedback']['outcomeKind'], 'ungraded')
        self.assertIsNone(s['feedback']['playerScore'])
        self.assertEqual(s['feedback']['damageToBoss'], 0)
        self.assertEqual(s['feedback']['damageToPlayer'], 0)
        self.assertEqual((s['playerHp'], s['bossHp']), hp)
        self.assertEqual(s['stats']['ungraded'], 1)
        self.assertEqual(s['combo'], 0)
        self.assertTrue(s['feedback']['note'])
        self.assertTrue(s['feedback']['reference'])

    def test_flow_multiplier_and_next_round_reset(self):
        s = new_game()
        s['focus'] = 5
        base_sec = s['plans'][0]['seconds']
        duel.skill(s, 'flow', 1_000_000)
        self.assertEqual(s['focus'], 2)
        self.assertAlmostEqual(duel.effective_boss_seconds(s), base_sec * 1.3)
        duel.submit(s, 'B', now_ms=1_002_000)
        self.assertTrue(s['feedback']['flowActive'])
        expected = round((20 + round(8 * (1 - 2000 / s['round']['limitMs']))) * 1.25)
        self.assertEqual(s['feedback']['damageToBoss'], expected)
        duel.advance(s, 1_003_000, expected_round=0)
        self.assertFalse(s['round']['flowActive'])
        self.assertAlmostEqual(duel.effective_boss_seconds(s), s['plans'][1]['seconds'])


class TimingAndPauseTests(unittest.TestCase):
    def test_timeout_boundaries_and_draft(self):
        q = make_q('填空', stem='填写词', answer='复核~复审', options=[], seconds=20)
        s = new_game([q] + deck(4), config={'assist': 'standard'})
        # 填空 normal limit = max(15, 20) = 20s
        limit = s['round']['limitMs']
        self.assertFalse(duel.is_timed_out(s, s['round']['openedMs'] + limit - 1))
        self.assertTrue(duel.is_timed_out(s, s['round']['openedMs'] + limit))
        duel.draft(s, '复审', s['round']['openedMs'] + 100)
        duel.submit(s, timeout=True, now_ms=s['round']['openedMs'] + limit)
        self.assertTrue(s['feedback']['timedOut'])
        self.assertEqual(s['feedback']['playerAnswer'], '复审')
        self.assertEqual(s['feedback']['playerScore'], q['points'])  # 超时草稿按真实答案判分
        self.assertEqual(s['feedback']['outcomeKind'], 'slow_win')  # 不享先手速度加成
        self.assertEqual(s['stats']['timeout'], 1)

    def test_timeout_partial_draft_counts_partial_and_timeout(self):
        q = make_q('多选', answer='ACD', partial=4, options=['一', '二', '三', '四'])
        s = new_game([q] + deck(4), config={'assist': 'standard'})
        limit = s['round']['limitMs']
        duel.draft(s, 'AC', s['round']['openedMs'] + 500)
        duel.submit(s, timeout=True, now_ms=s['round']['openedMs'] + limit)
        self.assertTrue(s['feedback']['timedOut'])
        self.assertEqual(s['feedback']['playerScore'], 4)
        self.assertEqual(s['feedback']['outcomeKind'], 'partial')
        self.assertEqual(s['stats']['partial'], 1)
        self.assertEqual(s['stats']['timeout'], 1)
        self.assertEqual(s['stats']['wrong'], 0)

    def test_blank_timeout_penalty_uses_timeout_multiplier(self):
        s = new_game()
        limit = s['round']['limitMs']
        duel.submit(s, timeout=True, now_ms=s['round']['openedMs'] + limit)
        self.assertTrue(s['feedback']['timedOut'])
        self.assertEqual(s['feedback']['playerScore'], 0)
        self.assertEqual(s['feedback']['outcomeKind'], 'timeout')
        self.assertEqual(s['feedback']['damageToPlayer'], round(s['bossPower'] * 1.25))
        self.assertEqual(s['stats']['timeout'], 1)
        self.assertEqual(s['stats']['wrong'], 1)

    def test_timeout_submit_before_due_rejected_atomically(self):
        s = new_game()
        before = copy.deepcopy(s)
        with self.assertRaises(ValueError):
            duel.submit(s, timeout=True, now_ms=s['round']['openedMs'] + 1000)
        self.assertEqual(s, before)

    def test_late_normal_submit_uses_draft_after_grace(self):
        s = new_game()
        limit = s['round']['limitMs']
        duel.draft(s, 'A', s['round']['openedMs'] + 100)
        duel.submit(s, 'B', now_ms=s['round']['openedMs'] + limit + 1501)
        self.assertTrue(s['feedback']['timedOut'])
        self.assertEqual(s['feedback']['playerAnswer'], 'A')
        self.assertEqual(s['feedback']['playerScore'], 0)

    def test_network_grace_accepts_click_before_deadline(self):
        s = new_game()
        limit = s['round']['limitMs']
        duel.submit(s, 'B', now_ms=s['round']['openedMs'] + limit + 1200, client_elapsed_ms=limit - 50)
        self.assertFalse(s['feedback']['timedOut'])
        self.assertEqual(s['feedback']['playerScore'], 10)
        self.assertEqual(s['feedback']['elapsedMs'], limit)

    def test_draft_rules_and_late_draft_noop(self):
        m = make_q('多选', answer='AC', options=['一', '二', '三'])
        s = new_game([m] + deck(4), assist='relaxed')
        duel.draft(s, 'c, a', 1_000_100)
        self.assertEqual(s['round']['draft'], 'AC')
        before = copy.deepcopy(s)
        with self.assertRaises(ValueError):
            duel.draft(s, 'AZ', 1_000_200)
        self.assertEqual(s, before)
        single = new_game()
        with self.assertRaises(ValueError):
            duel.draft(single, 'AB', 1_000_100)
        duel.submit(s, 'AC', 1_000_300)
        after_submit = copy.deepcopy(s)
        duel.draft(s, 'B', 1_000_400)
        self.assertEqual(s, after_submit)

    def test_pause_resume_and_submit_while_paused(self):
        s = new_game()
        opened = s['round']['openedMs']
        duel.pause(s, opened + 5000, '切后台')
        self.assertEqual(duel.effective_elapsed_ms(s, opened + 600000), 5000)
        before = copy.deepcopy(s)
        with self.assertRaises(ValueError):
            duel.submit(s, 'B', opened + 6000)
        self.assertEqual(s, before)
        duel.resume(s, opened + 600000)
        self.assertIsNone(s['pausedAtMs'])
        self.assertEqual(duel.effective_elapsed_ms(s, opened + 600000), 5000)
        self.assertFalse(duel.is_timed_out(s, opened + 600000))
        # feedback 状态 pause 幂等不报错
        duel.submit(s, 'B', opened + 601000)
        duel.pause(s, opened + 602000)
        self.assertIsNone(s['pausedAtMs'])

    def test_recover_interruption_freezes_at_last_heartbeat(self):
        s = new_game()
        opened = s['round']['openedMs']
        self.assertFalse(duel.recover_interruption(s, opened + 8000, opened))
        self.assertTrue(duel.recover_interruption(s, opened + 3000 + 8001, opened + 3000))
        self.assertEqual(s['pausedAtMs'], opened + 3000)
        self.assertEqual(duel.effective_elapsed_ms(s, opened + 999999), 3000)
        self.assertFalse(duel.recover_interruption(s, opened + 999999, opened + 4000))
        # 心跳晚于 now 或早于 opened 都不会倒退/超限时
        s2 = new_game()
        opened2 = s2['round']['openedMs']
        duel.recover_interruption(s2, opened2 + 50000, opened2 - 500)
        self.assertEqual(s2['pausedAtMs'], opened2)

    def test_skills_rules_and_atomic_errors(self):
        s = new_game()
        options_before = list(s['question_options'] if 'question_options' in s else s['questions'][0]['options'])
        duel.skill(s, 'hint', 1_000_000)
        self.assertEqual(s['focus'], 1)
        self.assertEqual(len(s['round']['hidden']), 2)
        for idx in s['round']['hidden']:
            self.assertNotEqual(s['questions'][0]['options'][idx], s['questions'][0]['options'][1])
        self.assertTrue(s['round']['assisted'])
        self.assertEqual(s['questions'][0]['options'], options_before)
        before = copy.deepcopy(s)
        with self.assertRaises(ValueError):
            duel.skill(s, 'hint', 1_001_000)
        with self.assertRaises(ValueError):
            duel.skill(s, 'flow', 1_001_000)  # 灵感不足 3
        with self.assertRaises(ValueError):
            duel.skill(s, 'unknown', 1_001_000)
        self.assertEqual(s, before)

    def test_rewind_skill(self):
        s = new_game()
        opened = s['round']['openedMs']
        duel.skill(s, 'rewind', opened + 2000)
        self.assertEqual(duel.effective_elapsed_ms(s, opened + 2000), 0)  # 最多回退 6 秒，不足则归零
        self.assertEqual(s['focus'], 1)
        before = copy.deepcopy(s)
        with self.assertRaises(ValueError):
            duel.skill(s, 'rewind', opened + 3000)
        self.assertEqual(s, before)

        s2 = new_game()
        op2 = s2['round']['openedMs']
        duel.skill(s2, 'rewind', op2 + 10000)
        self.assertEqual(duel.effective_elapsed_ms(s2, op2 + 10000), 4000)
        u = new_game(assist='untimed')
        before_u = copy.deepcopy(u)
        with self.assertRaises(ValueError):
            duel.skill(u, 'rewind', 1000)
        self.assertEqual(u, before_u)


class StateMachineAndResultTests(unittest.TestCase):
    def test_expected_round_guards_double_submit_and_double_next(self):
        s = new_game()
        duel.submit(s, 'B', 1_001_000, expected_round=0)
        hp_after_first = (s['playerHp'], s['bossHp'])
        hist_len = len(s['history'])
        # 连点：第一次已进 feedback，第二个不同 key 的同 round submit 幂等
        duel.submit(s, 'C', 1_001_100, expected_round=0)
        self.assertEqual((s['playerHp'], s['bossHp']), hp_after_first)
        self.assertEqual(len(s['history']), hist_len)
        # 推进到第 2 题后，迟到的第 1 题提交绝不能污染第 2 题
        duel.advance(s, 1_001_200, expected_round=0)
        self.assertEqual(s['roundIndex'], 1)
        self.assertEqual(s['phase'], 'question')
        hp_round2 = (s['playerHp'], s['bossHp'])
        duel.submit(s, 'A', 1_001_300, expected_round=0)
        self.assertEqual(s['phase'], 'question')
        self.assertEqual((s['playerHp'], s['bossHp']), hp_round2)
        # 双击下一题：第二次带旧 round=1 或旧 expected_round=0 都不会跳两题
        duel.submit(s, 'B', 1_002_000, expected_round=1)
        duel.advance(s, 1_002_100, expected_round=1)
        duel.advance(s, 1_002_150, expected_round=1)
        self.assertEqual(s['roundIndex'], 2)

    def test_advance_during_question_rejected_atomically(self):
        s = new_game()
        before = copy.deepcopy(s)
        with self.assertRaises(ValueError):
            duel.advance(s, 1_001_000)
        self.assertEqual(s, before)

    def test_ko_flow_and_perfect(self):
        cfg = dict(id='ko', mode='free', boss={'name': '做题王', 'hp': 20, 'power': 14, 'speedRatio': 1.0, 'rating': 1200})
        s = new_game(config=cfg)
        duel.submit(s, 'B', now_ms=s['round']['openedMs'] + 1000)
        self.assertEqual(s['bossHp'], 0)
        self.assertTrue(s['feedback']['willEnd'])
        self.assertEqual(s['phase'], 'feedback')
        duel.advance(s, 1_010_000, expected_round=0)
        self.assertEqual(s['phase'], 'finished')
        self.assertEqual(s['result']['outcome'], 'win')
        self.assertFalse(s['result']['perfect'])  # 只答了 1 题，其余未答不算满分
        self.assertIn('答对', s['result']['shareText'])

    def test_perfect_not_hardcoded_five(self):
        for n in (3, 8):
            s = new_game(deck(n), config={'mode': 'free', 'assist': 'relaxed', 'boss': {'hp': 10000}})
            for i in range(n):
                duel.submit(s, 'B', now_ms=1_000_000 + i * 20000, expected_round=i)
                duel.advance(s, now_ms=1_005_000 + i * 20000, expected_round=i)
            self.assertEqual(s['phase'], 'finished')
            self.assertTrue(s['result']['perfect'], n)

    def test_outcome_matrix_ko_both_zero_and_hp_ratio(self):
        s = new_game()
        s['playerHp'] = 0
        s['bossHp'] = 0
        self.assertEqual(duel.judge_outcome(s), 'draw')
        s['playerHp'] = 10
        self.assertEqual(duel.judge_outcome(s), 'win')
        s['playerHp'] = 0
        s['bossHp'] = 1
        self.assertEqual(duel.judge_outcome(s), 'lose')
        # 双方都存活，题组耗尽比剩余 HP 比例
        s['playerHp'], s['playerHpMax'] = 50, 100
        s['bossHp'], s['bossHpMax'] = 60, 100
        self.assertEqual(duel.judge_outcome(s), 'lose')
        s['bossHpMax'] = 120  # 60/120 == 50/100
        self.assertEqual(duel.judge_outcome(s), 'draw')
        s['bossHp'] = 50  # 50/120 < 0.5
        self.assertEqual(duel.judge_outcome(s), 'win')

    def test_concede_rules(self):
        r = new_game()
        duel.concede(r, 1_050_000)
        duel.concede(r, 1_060_000)
        self.assertEqual(r['phase'], 'finished')
        self.assertEqual(r['result']['outcome'], 'lose')
        self.assertTrue(r['result']['forfeit'])
        u = new_game(assist='relaxed')
        duel.concede(u, 1_050_000)
        self.assertEqual(u['result']['outcome'], 'retreat')

    def test_elo_and_rank(self):
        self.assertEqual(duel.elo_delta(1200, 1200, 'win', 0), 20)
        self.assertEqual(duel.elo_delta(1200, 1200, 'win', 25), 8)
        up = duel.elo_delta(1100, 1500, 'win', 0)
        fav = duel.elo_delta(1500, 1100, 'win', 0)
        self.assertGreater(up, fav)
        self.assertLess(duel.elo_delta(1200, 1200, 'lose', 0), 0)
        self.assertGreaterEqual(duel.elo_delta(1500, 1100, 'win', 5), 1)
        self.assertEqual(duel.rank_title(1099), '错题新手')
        self.assertEqual(duel.rank_title(1100), '自习起步')
        self.assertEqual(duel.rank_title(1250), '规则熟手')
        self.assertEqual(duel.rank_title(1400), '解题强手')
        self.assertEqual(duel.rank_title(1550), '抢答专家')
        self.assertEqual(duel.rank_title(1700), '做题王挑战者')

    def test_apply_rating_syncs_result_and_share(self):
        s = new_game()
        duel.concede(s, 1_050_000)
        duel.apply_rating(s, 1200, 1168)
        self.assertEqual(s['result']['ratingBefore'], 1200)
        self.assertEqual(s['result']['ratingAfter'], 1168)
        self.assertEqual(s['result']['ratingDelta'], -32)
        self.assertIn('-32', s['result']['shareText'])
        self.assertIn('答对 0/', s['result']['shareText'])

    def test_daily_tasks_deterministic_and_progress(self):
        events = [
            {'date': '2026-12-25', 'kind': 'submit', 'full': True, 'elapsedMs': 2000, 'assisted': False},
            {'date': '2026-12-25', 'kind': 'submit', 'full': True, 'elapsedMs': 9000, 'assisted': False},
            {'date': '2026-12-25', 'kind': 'finish', 'outcome': 'win'},
            {'date': '2026-12-25', 'kind': 'skill'},
            {'date': '2026-12-24', 'kind': 'win'},
        ]
        a = duel.daily_tasks(events, '2026-12-25', {'study': 1})
        b = duel.daily_tasks(events, '2026-12-25', {'study': 1})
        self.assertEqual(a, b)
        self.assertEqual(len(a), 3)
        self.assertEqual(len({t['id'] for t in a}), 3)
        for t in a:
            self.assertGreaterEqual(t['progress'], 0)
            self.assertLessEqual(t['progress'], t['target'])
            self.assertEqual(t['done'], t['progress'] >= t['target'])
        with self.assertRaises(ValueError):
            duel.daily_tasks(events, 'not-a-date')

    def test_full_match_history_and_feedback_complete(self):
        s = new_game(config={'boss': {'hp': 500}})
        for i in range(5):
            duel.submit(s, 'B' if i % 2 == 0 else 'A', now_ms=1_000_000 + i * 40000 + 2000, expected_round=i)
            fb = s['feedback']
            for key in ('bossAnswer', 'playerAnswer', 'reference', 'note', 'source', 'rubric', 'hits', 'headline'):
                self.assertIn(key, fb)
            duel.advance(s, now_ms=1_003_000 + i * 40000, expected_round=i)
        self.assertEqual(s['phase'], 'finished')
        self.assertEqual(len(s['history']), 5)
        self.assertIn(s['result']['outcome'], ('win', 'lose', 'draw'))
        self.assertTrue(s['result']['advice'])


if __name__ == '__main__':
    unittest.main()
