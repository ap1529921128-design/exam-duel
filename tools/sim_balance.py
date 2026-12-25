# 做题王数值平衡模拟：固定种子、纯本地规则，不访问数据库或网络。
# 用法：py -3.12 -B -X utf8 tools/sim_balance.py [每档场数，默认 300]

import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import duel
import question_packs

TIERS = {
    'low': {'acc': 0.45, 'ratio': 0.85},
    'mid': {'acc': 0.65, 'ratio': 0.70},
    'high': {'acc': 0.85, 'ratio': 0.45},
}


def simulate(difficulty, tier_key, games, count, seed_base):
    profile = TIERS[tier_key]
    pool = [
        q for q in question_packs.get_questions(None)
        if not duel.eligibility(q, allow_rubric=False, rated=True)
    ]
    wins = draws = losses = 0
    rounds_sum = 0
    for g in range(games):
        rng = random.Random(seed_base + g)
        picked = rng.sample(pool, count)
        cfg = {
            'mode': 'free',
            'count': count,
            'opponentMode': 'standard',
            'assist': 'standard',
            'difficulty': difficulty,
            'seed': seed_base * 31 + g,
            'rating': 1200,
        }
        s = duel.new_battle(cfg, picked, {'ready': False}, 1_700_000_000_000)
        now = 1_700_000_000_000
        guard = 0
        while s['phase'] != 'finished' and guard < 100:
            guard += 1
            if s['phase'] == 'feedback':
                s = duel.advance(s, now)
                continue
            r = s['round']
            q = s['questions'][s['roundIndex']]
            limit = r['limitMs'] or 20000
            elapsed = int(limit * profile['ratio'] * rng.uniform(0.85, 1.15))
            now = r['openedMs'] + elapsed
            if rng.random() < profile['acc']:
                ans = duel.standard_answer(q)
            else:
                ans = duel.wrong_answer(q, rng)
            s = duel.submit(s, answer=ans, now_ms=now, expected_round=s['roundIndex'])
        duel.judge_outcome(s)
        outcome = s['outcome']
        if outcome == 'win':
            wins += 1
        elif outcome == 'lose':
            losses += 1
        else:
            draws += 1
        rounds_sum += len(s['history'])
    return {
        'difficulty': difficulty,
        'count': count,
        'tier': tier_key,
        'games': games,
        'winRate': round(wins / games, 4),
        'drawRate': round(draws / games, 4),
        'loseRate': round(losses / games, 4),
        'avgRounds': round(rounds_sum / games, 2),
    }


def main():
    games = int(sys.argv[1]) if len(sys.argv) > 1 else 300
    rows = []
    for count in (5, 10):
        for difficulty in ('easy', 'normal', 'hard', 'expert'):
            for tier_key in ('low', 'mid', 'high'):
                rows.append(simulate(difficulty, tier_key, games, count, 20261225 + count * 100))
    print(json.dumps(rows, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
