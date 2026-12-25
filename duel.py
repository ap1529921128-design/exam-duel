"""纯函数对战引擎。所有时间由调用者以 Unix 毫秒传入，不读写数据库、不访问网络。"""

import copy
from datetime import date
import hashlib
import json
import math
import random
import re
import statistics

from bank import LABELS, checked_choice, choice, grade, normalize

VERSION = 1
OPPONENT_MODES = ('standard', 'ai', 'ghost')
ASSIST_MODES = ('standard', 'relaxed', 'untimed')
DIFFICULTIES = ('easy', 'normal', 'hard', 'expert')
SKILLS = ('hint', 'rewind', 'flow')
KINDS = ('单选', '多选', '判断', '填空', '简答')
FLAG_RE = re.compile(r'^[0-9a-f]{12}$')
DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')

DIFF_META = {
    'easy': dict(label='轻松', timeFactor=1.2, bossRatio=0.88, bossPower=12, oppRating=1080, bossHp=85),
    'normal': dict(label='标准', timeFactor=1.0, bossRatio=0.78, bossPower=14, oppRating=1220, bossHp=100),
    'hard': dict(label='高手', timeFactor=0.86, bossRatio=0.68, bossPower=16, oppRating=1380, bossHp=110),
    'expert': dict(label='巅峰', timeFactor=0.74, bossRatio=0.58, bossPower=18, oppRating=1540, bossHp=120),
}

LIMIT_BOUNDS = {
    '单选': (10, 60),
    '判断': (10, 60),
    '多选': (14, 70),
    '填空': (15, 60),
    '简答': (45, 120),
}

TASK_TEMPLATES = (
    ('play', '完成 2 场对战', 2),
    ('correct', '满分答对 5 道题', 5),
    ('win', '赢下 1 场对战', 1),
    ('speed', '3 秒内满分答对 3 次', 3),
    ('study', '自习教室完成 3 题', 3),
    ('skill', '使用 2 次对战技能', 2),
)


def _is_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except (OverflowError, ValueError):
        return False


def _num(value, default=None):
    return float(value) if _is_number(value) else default


def _clamp(value, low, high):
    return max(low, min(high, value))


def _is_full_score(score, points):
    return score is not None and _is_number(score) and math.isclose(score, points, abs_tol=1e-8)


def _ms(value):
    if not _is_number(value):
        raise ValueError('时间参数无效')
    return int(value)


def question_uid(q):
    values = [
        q.get('type', ''),
        q.get('stem', ''),
        list(q.get('options') or []),
        q.get('answer', ''),
        q.get('source', ''),
    ]
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode('utf-8')).hexdigest()[:24]


def canonical_answer(q):
    answer = str(q.get('answer') or '')
    if q.get('type') == '填空':
        return answer.split('~')[0].strip()
    return answer


def display_answer(q):
    answer = str(q.get('answer') or '')
    if q.get('type') == '填空':
        return ' / '.join(part.strip() for part in answer.split('~') if part.strip())
    return answer


def standard_answer(q):
    """返回经 bank.grade 验证必得满分的答案字符串，否则抛 ValueError。"""
    if not isinstance(q, dict) or not _is_number(q.get('points')) or q['points'] <= 0:
        raise ValueError('题目分值无效，无法确定标准答案')
    candidates = []
    rubric = q.get('rubric')
    if isinstance(rubric, list) and rubric:
        if all(
            isinstance(step, dict) and isinstance(step.get('accept'), list) and step['accept']
            for step in rubric
        ):
            candidates.append('。'.join(str(step['accept'][0]).strip() for step in rubric))
        candidates.append(str(q.get('answer') or ''))
    else:
        candidates.append(canonical_answer(q))
    for candidate in candidates:
        if not candidate.strip():
            continue
        try:
            score, _ = grade(q, candidate)
        except (KeyError, TypeError, ValueError):
            continue
        if _is_full_score(score, q['points']):
            return candidate
    raise ValueError('本题标准答案无法稳定获得满分')


def eligibility(q, allow_rubric=False, rated=False):
    """返回空字符串表示可入池，否则返回中文原因。"""
    if not isinstance(q, dict):
        return '题目格式无效'
    kind = q.get('type')
    if kind not in KINDS:
        return '题型不支持对战'
    if not isinstance(q.get('stem'), str) or not q['stem'].strip():
        return '题干为空'
    if not _is_number(q.get('points')) or q['points'] <= 0:
        return '题目分值无效'
    if kind in ('单选', '多选', '判断'):
        options = q.get('options')
        if (
            not isinstance(options, list)
            or not 2 <= len(options) <= len(LABELS)
            or not all(isinstance(option, str) and option.strip() for option in options)
        ):
            return '选择题选项格式无效'
    if kind == '简答':
        if rated or not allow_rubric:
            return '简答题仅在允许评分细则简答的非排位练习局中开放'
        if not isinstance(q.get('rubric'), list) or not q['rubric']:
            return '简答题缺少评分细则'
    if not isinstance(q.get('answer'), str) or not q['answer'].strip():
        return '题目缺少参考答案'
    if kind in ('单选', '多选', '判断'):
        try:
            checked_choice(canonical_answer(q), kind, len(q['options']))
        except ValueError:
            return '参考答案与选项不匹配'
    try:
        standard_answer(q)
    except ValueError as error:
        return str(error)
    return ''


def public_question(q):
    flag = q.get('flag')
    return {
        'uid': question_uid(q),
        'type': q.get('type', ''),
        'topic': q.get('topic', ''),
        'category': q.get('category') or q.get('topic') or '未分类',
        'points': q.get('points', 0),
        'stem': q.get('stem', ''),
        'options': list(q.get('options') or []),
        'partial': q.get('partial', 0),
        'seconds': q.get('seconds', 30),
        'flag': flag if isinstance(flag, str) and FLAG_RE.match(flag) else '',
    }


def question_limit_ms(q, assist='standard', difficulty='normal'):
    if assist not in ASSIST_MODES:
        raise ValueError('未知限时辅助方式')
    if difficulty not in DIFFICULTIES:
        raise ValueError('未知难度')
    if assist == 'untimed':
        return None
    low, high = LIMIT_BOUNDS.get(q.get('type'), (10, 60))
    seconds = _num(q.get('seconds'), 30.0)
    if seconds <= 0:
        seconds = 30.0
    bounded = _clamp(seconds * DIFF_META[difficulty]['timeFactor'], low, high)
    if assist == 'relaxed':
        bounded *= 1.6
    return max(1000, int(bounded * 1000))


def wrong_answer(q, rng):
    """生成一个格式合法、且经 bank.grade 判定严格低于满分的答案。"""
    kind = q['type']
    points = q['points']
    candidates = []
    if kind == '判断':
        key = choice(canonical_answer(q), '判断')
        candidates = ['错' if key == '对' else '对', '错' if key == '错' else '对']
        candidates = list(dict.fromkeys(candidates))
    elif kind == '单选':
        key = set(choice(canonical_answer(q), '单选'))
        candidates = [
            LABELS[i] for i in range(len(q['options'])) if LABELS[i] not in key
        ]
        rng.shuffle(candidates)
    elif kind == '多选':
        count = len(q['options'])
        labels = LABELS[:count]
        key = set(choice(canonical_answer(q), '多选'))
        with_wrong, strict_subsets, others = [], [], []
        for mask in range(1, 1 << count):
            letters = ''.join(labels[i] for i in range(count) if mask & (1 << i))
            letter_set = set(letters)
            if letter_set - key:
                with_wrong.append(letters)
            elif len(letter_set) < len(key):
                strict_subsets.append(letters)
            else:
                others.append(letters)
        rng.shuffle(with_wrong)
        rng.shuffle(strict_subsets)
        rng.shuffle(others)
        candidates = with_wrong + strict_subsets + others
    elif kind == '填空':
        candidates = ['暂不确定', '待核对', '不知道', '无对应项', '__待核对__', '以上皆非']
        rng.shuffle(candidates)
    else:
        candidates = ['暂不确定', '没有思路', '__待核对__', '0', '无关表述']
        rng.shuffle(candidates)
    for candidate in candidates:
        try:
            if kind in ('单选', '多选', '判断'):
                normalized = checked_choice(candidate, kind, len(q['options']))
            else:
                normalized = candidate
            score, _ = grade(q, normalized)
        except (KeyError, TypeError, ValueError):
            continue
        if score is not None and _is_number(score) and score < points - 1e-9:
            return normalized
    raise ValueError('无法为本题生成有效的非满分作答')


def ghost_profile(samples):
    speed_values = []
    accuracy_n = 0
    full_n = 0
    by_question = {}
    for sample in samples or []:
        if not isinstance(sample, dict) or sample.get('assisted'):
            continue
        uid = sample.get('uid')
        at_ms = _num(sample.get('atMs'), 0)
        answer = sample.get('answer')
        if isinstance(uid, str) and uid and isinstance(answer, str):
            previous = by_question.get(uid)
            if previous is None or at_ms >= previous['atMs']:
                sec = sample.get('seconds')
                by_question[uid] = {
                    'answer': answer,
                    'seconds': float(sec) if _is_number(sec) and sec > 0 else None,
                    'atMs': int(at_ms),
                }
        seconds = sample.get('seconds')
        if _is_number(seconds) and 1 <= seconds <= 600:
            speed_values.append(float(seconds))
        score = sample.get('score')
        points = sample.get('points')
        if _is_number(score) and _is_number(points) and points > 0:
            accuracy_n += 1
            if math.isclose(score, points, abs_tol=1e-8):
                full_n += 1
    median_seconds = float(statistics.median(speed_values)) if speed_values else None
    accuracy = _clamp((full_n + 1) / (accuracy_n + 2), 0.3, 0.95) if accuracy_n else 0.65
    return {
        'sampleCount': len(speed_values),
        'accuracySamples': accuracy_n,
        'medianSeconds': median_seconds,
        'accuracy': round(accuracy, 4),
        'byQuestion': by_question,
        'ready': len(by_question) >= 3 or len(speed_values) >= 3,
    }


def _validated_move(q, raw, allow_blank=False):
    if not isinstance(raw, str) or len(raw) > 1000:
        return None
    value = raw.strip()
    if not value:
        if not allow_blank:
            return None
        value = ''
    elif q['type'] in ('单选', '多选', '判断'):
        try:
            value = checked_choice(value, q['type'], len(q['options']))
        except ValueError:
            return None
    try:
        score, _ = grade(q, value)
    except (KeyError, TypeError, ValueError):
        return None
    if score is None or not _is_number(score):
        return None
    return value, score


def _fresh_round(q, assist, difficulty, opened_ms):
    return {
        'openedMs': int(opened_ms),
        'limitMs': question_limit_ms(q, assist, difficulty),
        'draft': '',
        'hidden': [],
        'hintText': '',
        'assisted': False,
        'hintUsed': False,
        'rewindUsed': False,
        'flowActive': False,
    }


def _rated_reason(mode, opponent_mode, assist, count, ghost_ready):
    if mode == 'revenge':
        return '错题复仇为针对性训练，不计积分'
    if opponent_mode == 'ghost' and not ghost_ready:
        return '历史影子样本不足 3 条，本局不计积分'
    if assist == 'relaxed':
        return '宽松限时练习局，不计积分'
    if assist == 'untimed':
        return '无压练习局，不计积分'
    if mode not in ('story', 'free'):
        return '当前模式不计积分'
    if count < 5:
        return '题数不足 5 题，本局不计积分'
    return '练习局不计积分'


def new_battle(config, questions, ghost, now_ms, ai_moves=None):
    if not isinstance(config, dict) or not isinstance(questions, list):
        raise ValueError('对战参数格式无效')
    count = len(questions)
    if not 3 <= count <= 20:
        raise ValueError('一场对战需要 3 到 20 题')
    mode = config.get('mode', 'free')
    if mode not in ('story', 'free', 'revenge'):
        raise ValueError('未知对战模式')
    opponent_mode = config.get('opponentMode', 'standard')
    if opponent_mode not in OPPONENT_MODES:
        raise ValueError('未知做题王模式')
    assist = config.get('assist', 'standard')
    if assist not in ASSIST_MODES:
        raise ValueError('未知限时辅助方式')
    difficulty = config.get('difficulty', 'normal')
    if difficulty not in DIFFICULTIES:
        raise ValueError('未知难度')
    now = _ms(now_ms)
    seed = config.get('seed', 1)
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError('随机种子须为整数')
    allow_rubric = bool(config.get('allowRubric', False))
    ghost = ghost if isinstance(ghost, dict) else {}
    ghost_ready = bool(ghost.get('ready'))
    rated_candidate = (
        assist == 'standard'
        and mode in ('story', 'free')
        and count >= 5
        and (opponent_mode != 'ghost' or ghost_ready)
    )
    for index, q in enumerate(questions, 1):
        reason = (
            eligibility(q, allow_rubric=False, rated=True)
            if rated_candidate
            else eligibility(q, allow_rubric=allow_rubric, rated=False)
        )
        if reason:
            raise ValueError(f'第 {index} 题不可进入本场对战：{reason}')
    rated = rated_candidate
    unrated_reason = '' if rated else _rated_reason(mode, opponent_mode, assist, count, ghost_ready)

    meta = DIFF_META[difficulty]
    boss_cfg = config.get('boss') if isinstance(config.get('boss'), dict) else {}
    boss_name = str(boss_cfg.get('name') or '做题王').strip()[:30] or '做题王'
    boss_hp_max = int(round(_clamp(_num(boss_cfg.get('hp'), meta['bossHp']), 20, 500)))
    boss_power = round(_clamp(_num(boss_cfg.get('power'), meta['bossPower']), 1, 60), 2)
    boss_speed_ratio = _clamp(_num(boss_cfg.get('speedRatio'), 1.0), 0.6, 1.4)
    default_rating = meta['oppRating']
    if 'rating' not in boss_cfg and opponent_mode == 'ghost' and ghost_ready:
        default_rating += round((_clamp(_num(ghost.get('accuracy'), 0.65), 0, 1) - 0.65) * 200)
    opponent_rating = int(round(_clamp(_num(boss_cfg.get('rating'), default_rating), 100, 4000)))
    rating_before = int(round(_clamp(_num(config.get('rating'), 1200), 100, 4000)))

    rng = random.Random(seed)
    plans = []
    by_question = ghost.get('byQuestion') if isinstance(ghost.get('byQuestion'), dict) else {}
    median_seconds = _num(ghost.get('medianSeconds'))
    ghost_accuracy = _clamp(_num(ghost.get('accuracy'), 0.65), 0.0, 1.0)
    ai_moves = ai_moves if isinstance(ai_moves, dict) else {}

    for q in questions:
        uid = question_uid(q)
        limit_ms = question_limit_ms(q, assist, difficulty)
        q_seconds = _num(q.get('seconds'), 30.0)
        if q_seconds <= 0:
            q_seconds = 30.0
        limit_sec = (limit_ms if limit_ms is not None else int(_clamp(q_seconds, 10, 60) * 1000)) / 1000.0

        if opponent_mode == 'standard':
            plan = {
                'answer': standard_answer(q),
                'seconds': limit_sec * boss_speed_ratio * meta['bossRatio'],
                'source': 'standard',
                'label': '标准答案化身',
                'aiFallback': False,
            }
        elif opponent_mode == 'ai':
            move = ai_moves.get(uid) if isinstance(ai_moves.get(uid), dict) else {}
            checked = _validated_move(q, move.get('answer'), allow_blank=False)
            if checked is not None:
                move_sec = _num(move.get('seconds'))
                seconds = (
                    _clamp(move_sec, limit_sec * 0.3, limit_sec * 0.95)
                    if move_sec is not None and move_sec > 0
                    else limit_sec * 0.8
                )
                plan = {
                    'answer': checked[0],
                    'seconds': seconds,
                    'source': 'ai',
                    'label': 'AI 作答',
                    'aiFallback': False,
                }
            else:
                answer = standard_answer(q) if rng.random() < 0.68 else wrong_answer(q, rng)
                seconds = _clamp(
                    limit_sec * 0.85 * rng.uniform(0.9, 1.1), limit_sec * 0.3, limit_sec * 0.95
                )
                plan = {
                    'answer': answer,
                    'seconds': seconds,
                    'source': 'ai-fallback',
                    'label': 'AI 回退基准替身',
                    'aiFallback': True,
                }
        else:
            record = by_question.get(uid) if isinstance(by_question.get(uid), dict) else None
            checked = (
                _validated_move(q, record.get('answer'), allow_blank=True) if record else None
            )
            if checked is not None:
                rec_sec = _num(record.get('seconds'))
                fallback_sec = median_seconds or limit_sec * 0.85
                seconds = (
                    _clamp(rec_sec, limit_sec * 0.2, limit_sec * 0.98)
                    if rec_sec is not None and rec_sec > 0
                    else _clamp(fallback_sec, limit_sec * 0.2, limit_sec * 0.98)
                )
                plan = {
                    'answer': checked[0],
                    'seconds': seconds,
                    'source': 'ghost-replay',
                    'label': '复现你的历史作答',
                    'aiFallback': False,
                }
            elif ghost_ready:
                answer = standard_answer(q) if rng.random() < ghost_accuracy else wrong_answer(q, rng)
                base_sec = median_seconds if median_seconds and median_seconds > 0 else limit_sec * 0.85
                seconds = _clamp(
                    base_sec * rng.uniform(0.85, 1.15), limit_sec * 0.3, limit_sec * 0.98
                )
                plan = {
                    'answer': answer,
                    'seconds': seconds,
                    'source': 'ghost-pace',
                    'label': '按你的历史均速推演',
                    'aiFallback': False,
                }
            else:
                answer = standard_answer(q) if rng.random() < 0.65 else wrong_answer(q, rng)
                plan = {
                    'answer': answer,
                    'seconds': limit_sec * 0.88,
                    'source': 'baseline-shadow',
                    'label': '新手基准影子（样本不足）',
                    'aiFallback': False,
                }
        plan['seconds'] = round(max(0.5, float(plan['seconds'])), 3)
        plans.append(plan)

    ai_meta = config.get('aiMeta')
    if isinstance(ai_meta, dict):
        ai_meta = copy.deepcopy(ai_meta)
    elif opponent_mode == 'ai':
        answered = sum(1 for plan in plans if plan['source'] == 'ai')
        ai_meta = {
            'requested': count,
            'answered': answered,
            'fallback': count - answered,
            'reason': '',
        }
    else:
        ai_meta = {}

    state = {
        'version': VERSION,
        'id': str(config.get('id') or 'battle'),
        'mode': mode,
        'chapterId': str(config.get('chapterId') or ''),
        'chapterTitle': str(config.get('chapterTitle') or ''),
        'sourceLabel': str(config.get('sourceLabel') or '自由挑战'),
        'scopeLabel': str(config.get('scopeLabel') or '综合'),
        'origin': copy.deepcopy(config.get('origin') or {}),
        'origins': copy.deepcopy(config.get('origins') or {}),
        'allowRubric': allow_rubric,
        'opponentMode': opponent_mode,
        'assist': assist,
        'difficulty': difficulty,
        'rated': rated,
        'unratedReason': unrated_reason,
        'opponentRating': opponent_rating,
        'ratingBefore': rating_before,
        'ratingAfter': rating_before,
        'ratingDelta': 0,
        'seed': seed,
        'questions': copy.deepcopy(list(questions)),
        'plans': plans,
        'roundIndex': 0,
        'round': _fresh_round(questions[0], assist, difficulty, now),
        'playerHp': 100,
        'playerHpMax': 100,
        'bossHp': boss_hp_max,
        'bossHpMax': boss_hp_max,
        'bossName': boss_name,
        'bossPower': boss_power,
        'bossSpeedRatio': boss_speed_ratio,
        'focus': 2,
        'maxFocus': 5,
        'combo': 0,
        'maxCombo': 0,
        'bossStreak': 0,
        'phase': 'question',
        'pausedAtMs': None,
        'pauseReason': '',
        'feedback': None,
        'history': [],
        'stats': {
            'correctFull': 0,
            'assisted': 0,
            'partial': 0,
            'wrong': 0,
            'timeout': 0,
            'ungraded': 0,
            'fastWins': 0,
            'under3s': 0,
        },
        'log': [f'对战开始：{count} 题挑战，对手策略「{plans[0]["label"]}」已就位。'],
        'rewardsApplied': False,
        'aiMeta': ai_meta,
        'result': None,
        'outcome': None,
        'startedAtMs': now,
        'finishedAtMs': None,
        'forfeit': False,
    }
    return state


def effective_boss_seconds(s):
    seconds = float(s['plans'][s['roundIndex']]['seconds'])
    if s['round'].get('flowActive'):
        seconds *= 1.3
    return round(seconds, 6)


def effective_elapsed_ms(s, now_ms):
    now = _ms(now_ms)
    reference = s['pausedAtMs'] if s.get('pausedAtMs') is not None else now
    return max(0, int(reference) - int(s['round']['openedMs']))


def is_timed_out(s, now_ms):
    limit = s['round']['limitMs']
    return (
        s['phase'] == 'question'
        and s.get('pausedAtMs') is None
        and limit is not None
        and effective_elapsed_ms(s, now_ms) >= limit
    )


def view(s, now_ms):
    now = _ms(now_ms)
    phase = s['phase']
    paused = s.get('pausedAtMs') is not None and phase == 'question'
    can_act = phase == 'question' and not paused
    r = s['round']
    limit = r['limitMs']
    if phase == 'question':
        elapsed = effective_elapsed_ms(s, now)
    elif s.get('feedback') and _is_number(s['feedback'].get('elapsedMs')):
        elapsed = int(s['feedback']['elapsedMs'])
    else:
        elapsed = 0
    remaining = max(0, limit - elapsed) if limit is not None else None
    deadline = r['openedMs'] + limit if limit is not None else None
    boss_seconds = effective_boss_seconds(s)
    boss_progress = min(1.0, max(0.0, elapsed / (boss_seconds * 1000))) if boss_seconds > 0 else 1.0
    plan = s['plans'][s['roundIndex']]
    question = public_question(s['questions'][s['roundIndex']])
    round_state = {
        'openedMs': r['openedMs'],
        'limitMs': limit,
        'elapsedMs': elapsed,
        'remainingMs': remaining,
        'deadlineMs': deadline,
        'bossSeconds': boss_seconds,
        'bossProgress': boss_progress,
        'draft': r['draft'],
        'hidden': list(r['hidden']),
        'hintText': r['hintText'],
        'assisted': bool(r['assisted']),
        'hintUsed': bool(r['hintUsed']),
        'rewindUsed': bool(r['rewindUsed']),
        'flowActive': bool(r['flowActive']),
        'bossSource': plan['source'],
        'bossSourceLabel': plan['label'],
        'aiFallback': bool(plan['aiFallback']),
        'canHint': bool(can_act and s['focus'] >= 1 and not r['hintUsed']),
        'canRewind': bool(can_act and limit is not None and s['focus'] >= 1 and not r['rewindUsed']),
        'canFlow': bool(can_act and s['focus'] >= 3 and not r['flowActive']),
        'canAct': bool(can_act),
    }
    return {
        'version': s['version'],
        'id': s['id'],
        'phase': phase,
        'outcome': s.get('outcome'),
        'paused': paused,
        'pausedAtMs': s.get('pausedAtMs') if paused else None,
        'pauseReason': s.get('pauseReason', '') if paused else '',
        'serverNowMs': now,
        'mode': s['mode'],
        'chapterId': s['chapterId'],
        'chapterTitle': s['chapterTitle'],
        'sourceLabel': s['sourceLabel'],
        'scopeLabel': s['scopeLabel'],
        'opponentMode': s['opponentMode'],
        'assist': s['assist'],
        'difficulty': s['difficulty'],
        'rated': s['rated'],
        'unratedReason': s['unratedReason'],
        'opponentRating': s['opponentRating'],
        'ratingBefore': s['ratingBefore'],
        'ratingAfter': s['ratingAfter'],
        'ratingDelta': s['ratingDelta'],
        'aiMeta': copy.deepcopy(s.get('aiMeta') or {}),
        'playerHp': s['playerHp'],
        'playerHpMax': s['playerHpMax'],
        'bossHp': s['bossHp'],
        'bossHpMax': s['bossHpMax'],
        'bossName': s['bossName'],
        'focus': s['focus'],
        'maxFocus': s['maxFocus'],
        'combo': s['combo'],
        'maxCombo': s['maxCombo'],
        'bossStreak': s['bossStreak'],
        'roundIndex': s['roundIndex'],
        'totalRounds': len(s['questions']),
        'question': question,
        'roundState': round_state,
        'feedback': copy.deepcopy(s.get('feedback')),
        'history': copy.deepcopy(s['history']),
        'log': list(s['log'][-8:]),
        'result': copy.deepcopy(s.get('result')),
    }


def _check_draft_value(q, answer):
    if not isinstance(answer, str) or len(answer) > 1000:
        raise ValueError('草稿答案须为 1000 字以内的文本')
    if not answer.strip():
        return ''
    kind = q['type']
    if kind in ('单选', '判断'):
        return checked_choice(answer, kind, len(q['options']))
    if kind == '多选':
        letters = choice(answer, '多选')
        allowed = set(LABELS[: len(q['options'])])
        if not letters or set(letters) - allowed or len(set(letters)) != len(letters):
            raise ValueError('多选草稿选项无效')
        return letters
    return answer


def draft(s, answer, now_ms):
    if s['phase'] != 'question':
        return s
    if s.get('pausedAtMs') is not None:
        raise ValueError('对战已暂停，请先继续')
    _ms(now_ms)
    value = _check_draft_value(s['questions'][s['roundIndex']], answer)
    s['round']['draft'] = value
    return s


def submit(s, answer=None, now_ms=0, timeout=False, client_elapsed_ms=None, expected_round=None):
    if expected_round is not None and expected_round != s['roundIndex']:
        return s
    if s['phase'] == 'finished':
        return s
    if s['phase'] == 'feedback':
        if expected_round is not None and expected_round == s['roundIndex']:
            return s
        raise ValueError('本题已交卷，请进入下一题')
    if s['phase'] != 'question':
        raise ValueError('当前不在作答阶段')
    if s.get('pausedAtMs') is not None:
        raise ValueError('对战已暂停，请先继续')
    now = _ms(now_ms)
    r = s['round']
    limit = r['limitMs']
    elapsed = max(0, now - r['openedMs'])
    timed_out = False
    if timeout:
        if limit is None:
            raise ValueError('无压练习不限时')
        if elapsed < limit:
            raise ValueError('尚未到本题时限')
        timed_out = True
        raw_value = r['draft'] if answer is None else answer
        elapsed_ms = limit
    elif limit is not None and elapsed > limit + 1500:
        timed_out = True
        raw_value = r['draft']
        elapsed_ms = limit
    else:
        raw_value = r['draft'] if answer is None else answer
        elapsed_ms = min(elapsed, limit) if limit is not None else elapsed

    if not isinstance(raw_value, str) or len(raw_value) > 1000:
        raise ValueError('答案须为 1000 字以内的文本')
    value = raw_value.strip()
    q = s['questions'][s['roundIndex']]
    if value and q['type'] in ('单选', '多选', '判断'):
        value = checked_choice(value, q['type'], len(q['options']))
    score, hits = grade(q, value)

    plan = s['plans'][s['roundIndex']]
    boss_answer = plan['answer']
    boss_score, _ = grade(q, boss_answer)
    if boss_score is None or not _is_number(boss_score):
        boss_answer = standard_answer(q)
        boss_score, _ = grade(q, boss_answer)

    points = q['points']
    points_num = float(points)
    boss_full = _is_full_score(boss_score, points_num)
    full = _is_full_score(score, points_num)
    partial = score is not None and _is_number(score) and score > 0 and not full
    assisted = bool(r['assisted'])
    flow = bool(r['flowActive'])
    mult = 1.25 if flow else 1.0
    boss_ms = effective_boss_seconds(s) * 1000

    combo_before = s['combo']
    focus_before = s['focus']
    streak_before = s['bossStreak']
    stats = dict(s['stats'])
    if assisted:
        stats['assisted'] += 1
    if timed_out:
        stats['timeout'] += 1

    fast_win = False
    if score is None:
        kind = 'ungraded'
        damage_boss = 0
        damage_player = 0
        combo_new, focus_new, streak_new = combo_before, focus_before, streak_before
        stats['ungraded'] += 1
        headline = '触发人工复核 · 本回合平局不伤血'
    elif full:
        stats['correctFull'] += 1
        if not assisted and elapsed_ms < 3000:
            stats['under3s'] += 1
        combo_new = combo_before + 1
        focus_new = min(s['maxFocus'], focus_before + 1)
        streak_new = 0
        if assisted:
            kind = 'assisted_win'
            damage_boss = round(12 * mult)
            damage_player = 0
            headline = '借力破防 · 辅助作答也算得分'
        elif s['assist'] != 'untimed' and elapsed_ms <= boss_ms:
            kind = 'fast_win'
            speed_bonus = round(8 * max(0.0, 1 - elapsed_ms / limit))
            damage_boss = round((20 + min(combo_before, 5) * 2 + speed_bonus) * mult)
            damage_player = 0
            fast_win = True
            stats['fastWins'] += 1
            headline = '先手破防！你比做题王先落笔'
        else:
            kind = 'slow_win'
            damage_boss = round(14 * mult)
            slower = s['assist'] != 'untimed' and elapsed_ms > boss_ms
            damage_player = max(3, round(s['bossPower'] * 0.35)) if slower else 0
            headline = '后手同解 · 稳稳破防'
    elif partial:
        kind = 'partial'
        damage_boss = round(12 * (score / points_num) * mult)
        damage_player = max(5, round(s['bossPower'] * 0.5)) if boss_full else 4
        combo_new, focus_new, streak_new = 0, focus_before, 0
        stats['partial'] += 1
        headline = '漏选小成 · 部分破防'
    else:
        kind = 'timeout' if timed_out else ('both_wrong' if not boss_full else 'wrong')
        raw_damage = s['bossPower'] * (1.25 if timed_out else 1.0) + min(streak_before, 4) * 2
        if not boss_full:
            raw_damage *= 0.5
        damage_boss = 0
        damage_player = round(raw_damage)
        combo_new, focus_new, streak_new = 0, focus_before, streak_before + 1
        stats['wrong'] += 1
        headline = {
            'timeout': '落笔超时 · 露出破绽',
            'both_wrong': '双双失误 · 一起复盘这道坑题',
            'wrong': '破绽受击 · 看看标准答案',
        }[kind]

    hp_p_before = s['playerHp']
    hp_boss_before = s['bossHp']
    hp_p_after = max(0, min(s['playerHpMax'], hp_p_before - damage_player))
    hp_boss_after = max(0, min(s['bossHpMax'], hp_boss_before - damage_boss))
    will_end = hp_p_after <= 0 or hp_boss_after <= 0 or s['roundIndex'] + 1 >= len(s['questions'])
    effective_seconds = round(effective_boss_seconds(s), 3)

    feedback = {
        'questionUid': question_uid(q),
        'playerAnswer': value,
        'playerScore': score,
        'points': points,
        'timedOut': timed_out,
        'assisted': assisted,
        'elapsedMs': elapsed_ms,
        'bossAnswer': boss_answer,
        'bossScore': boss_score,
        'bossFull': boss_full,
        'bossSeconds': effective_seconds,
        'bossSource': plan['source'],
        'bossSourceLabel': plan['label'],
        'outcomeKind': kind,
        'headline': headline,
        'damageToBoss': damage_boss,
        'damageToPlayer': damage_player,
        'playerHpBefore': hp_p_before,
        'playerHpAfter': hp_p_after,
        'bossHpBefore': hp_boss_before,
        'bossHpAfter': hp_boss_after,
        'combo': combo_new,
        'focus': focus_new,
        'flowActive': flow,
        'fastWin': fast_win,
        'reference': display_answer(q),
        'note': q.get('note', ''),
        'source': q.get('source', ''),
        'rubric': copy.deepcopy(q.get('rubric') or []),
        'hits': list(hits or []),
        'willEnd': will_end,
    }
    history_entry = {
        'round': s['roundIndex'] + 1,
        'uid': question_uid(q),
        'type': q['type'],
        'topic': q.get('topic', ''),
        'category': q.get('category') or q.get('topic', ''),
        'question': public_question(q),
        'playerAnswer': value,
        'playerScore': score,
        'points': points,
        'bossAnswer': boss_answer,
        'bossScore': boss_score,
        'elapsedMs': elapsed_ms,
        'bossSeconds': effective_seconds,
        'timedOut': timed_out,
        'assisted': assisted,
        'outcomeKind': kind,
        'damageToBoss': damage_boss,
        'damageToPlayer': damage_player,
        'fastWin': fast_win,
        'reference': display_answer(q),
        'note': q.get('note', ''),
        'source': q.get('source', ''),
        'atMs': now,
    }
    log_line = f"第 {s['roundIndex'] + 1} 题 · {headline}"
    if timed_out and kind != 'timeout':
        log_line += '（到时自动交卷）'

    s['playerHp'] = hp_p_after
    s['bossHp'] = hp_boss_after
    s['combo'] = combo_new
    s['maxCombo'] = max(s['maxCombo'], combo_new)
    s['focus'] = max(0, min(s['maxFocus'], focus_new))
    s['bossStreak'] = streak_new
    s['stats'] = stats
    s['feedback'] = feedback
    s['history'].append(history_entry)
    s['log'] = (s['log'] + [log_line])[-60:]
    s['round']['draft'] = ''
    s['phase'] = 'feedback'
    s['pausedAtMs'] = None
    s['pauseReason'] = ''
    return s


def skill(s, name, now_ms):
    if name not in SKILLS:
        raise ValueError('未知对战技能')
    if s['phase'] != 'question':
        raise ValueError('只能在作答阶段使用技能')
    if s.get('pausedAtMs') is not None:
        raise ValueError('对战已暂停，请先继续')
    now = _ms(now_ms)
    r = s['round']
    q = s['questions'][s['roundIndex']]

    if name == 'hint':
        if r['hintUsed'] or s['focus'] < 1:
            raise ValueError('本题已用过提示或灵感不足')
        kind = q['type']
        options = q['options']
        hidden = []
        if kind in ('单选', '多选'):
            correct_letters = set(choice(canonical_answer(q), kind))
            wrong_indices = [
                i for i in range(len(options)) if LABELS[i] not in correct_letters
            ]
            if kind == '单选' and len(options) > 2:
                hidden = sorted(wrong_indices[:2])
            elif kind == '多选' and wrong_indices:
                hidden = [wrong_indices[0]]
        if hidden:
            hint_text = f'已排除 {len(hidden)} 个干扰项（选项位置不变），本题按辅助作答计。'
        else:
            note = q.get('note') or '回看题干中的时间、对象和例外条件。'
            hint_text = f'审题线索：{note}'
        s['focus'] -= 1
        r['hintUsed'] = True
        r['assisted'] = True
        r['hidden'] = hidden
        r['hintText'] = hint_text
        log_line = '使用技能「排除/提示」：本题记为辅助作答'
    elif name == 'rewind':
        if r['limitMs'] is None:
            raise ValueError('无压练习无需时间回溯')
        if r['rewindUsed'] or s['focus'] < 1:
            raise ValueError('本题回溯已使用或灵感不足')
        elapsed = effective_elapsed_ms(s, now)
        delta = min(6000, elapsed)
        r['openedMs'] += delta
        s['focus'] -= 1
        r['rewindUsed'] = True
        log_line = f'使用技能「时间回溯」：回退 {delta / 1000:g} 秒'
    else:
        if s['focus'] < 3 or r['flowActive']:
            raise ValueError('心流爆发需要 3 点灵感且本回合不能重复开启')
        s['focus'] -= 3
        r['flowActive'] = True
        log_line = '使用技能「心流爆发」：做题王减速 30%，本题破防伤害提升 25%'
    s['log'] = (s['log'] + [log_line])[-60:]
    return s


def pause(s, now_ms, reason='手动暂停'):
    if s['phase'] != 'question' or s.get('pausedAtMs') is not None:
        return s
    now = _ms(now_ms)
    s['pausedAtMs'] = max(int(s['round']['openedMs']), now)
    s['pauseReason'] = str(reason or '手动暂停')[:80]
    return s


def resume(s, now_ms):
    if s['phase'] != 'question' or s.get('pausedAtMs') is None:
        return s
    now = _ms(now_ms)
    delta = max(0, now - int(s['pausedAtMs']))
    s['round']['openedMs'] += delta
    s['pausedAtMs'] = None
    s['pauseReason'] = ''
    return s


def recover_interruption(s, now_ms, last_heartbeat_ms):
    if s['phase'] != 'question' or s.get('pausedAtMs') is not None:
        return False
    now = _ms(now_ms)
    heartbeat = _ms(last_heartbeat_ms)
    if now - heartbeat <= 8000:
        return False
    opened = int(s['round']['openedMs'])
    freeze_at = max(opened, min(now, heartbeat))
    if s['round']['limitMs'] is not None:
        freeze_at = min(freeze_at, opened + s['round']['limitMs'])
    s['pausedAtMs'] = freeze_at
    s['pauseReason'] = '连接中断保护（已自动暂停，计时已冻结）'
    s['log'] = (s['log'] + ['连接中断保护：已在最后心跳位置为你暂停。'])[-60:]
    return True


def judge_outcome(s):
    if s.get('forfeit'):
        return 'lose' if s.get('rated') else 'retreat'
    player = s['playerHp']
    boss = s['bossHp']
    if boss <= 0 and player > 0:
        return 'win'
    if player <= 0 and boss > 0:
        return 'lose'
    if player <= 0 and boss <= 0:
        return 'draw'
    player_ratio = round(player / s['playerHpMax'], 6)
    boss_ratio = round(boss / s['bossHpMax'], 6)
    if player_ratio > boss_ratio:
        return 'win'
    if player_ratio < boss_ratio:
        return 'lose'
    return 'draw'


def _share_text(s, outcome, before, after):
    labels = {'win': '挑战成功', 'lose': '惜败做题王', 'draw': '握手言和', 'retreat': '主动收笔'}
    outcome_label = labels.get(outcome, '完成挑战')
    total = len(s['questions'])
    correct = s['stats']['correctFull']
    p_pct = round(s['playerHp'] / s['playerHpMax'] * 100)
    b_pct = round(s['bossHp'] / s['bossHpMax'] * 100)
    if s.get('rated') and outcome in ('win', 'lose', 'draw'):
        delta = int(after) - int(before)
        rating_part = f'积分 {delta:+d}（{before}→{after}）'
    else:
        rating_part = f"练习局不计积分（{s['unratedReason']}）"
    return (
        f"《粉衣少女挑战做题王》「{s['sourceLabel']}」{outcome_label}："
        f'答对 {correct}/{total} 题，剩余心态 我 {p_pct}% vs 做题王 {b_pct}%，{rating_part}。'
    )


def _build_result(s, outcome, now_ms):
    labels = {
        'win': '你赢了！',
        'lose': '做题王守住了擂台',
        'draw': '势均力敌 · 平局',
        'retreat': '已结束本次挑战',
    }
    headlines = {
        'win': '烟花照亮了试卷，也照亮你的答案',
        'lose': '错题是路标，复盘之后再约一局',
        'draw': '你和做题王同时停下了笔',
        'retreat': '先收好卷子，调整节奏再来',
    }
    total = len(s['questions'])
    stats = copy.deepcopy(s['stats'])
    perfect = bool(total > 0 and stats['correctFull'] == total and stats['assisted'] == 0)
    missed_categories = {}
    has_ungraded = False
    for item in s['history']:
        full_unassisted = item['outcomeKind'] in ('fast_win', 'slow_win') and not item['assisted']
        if item['outcomeKind'] == 'ungraded':
            has_ungraded = True
        if not full_unassisted:
            category = item.get('category') or item.get('topic') or '综合'
            missed_categories[category] = missed_categories.get(category, 0) + 1

    advice = []
    if missed_categories:
        weakest, count = max(missed_categories.items(), key=lambda pair: (pair[1], pair[0]))
        advice.append(f'本场最需要回看的是「{weakest}」（{count} 题未满分或待核），可一键送去自习教室做专项。')
    if outcome == 'win' and perfect:
        advice.insert(0, '零失误且零辅助！你已经真正压过了标准答案基准，试试更高难度或挑战过去的自己。')
    elif outcome == 'win':
        advice.insert(0, '你已经赢下本场；把错题送去自习教室独立复测，才能把速度优势变成稳定掌握。')
    if stats['timeout']:
        advice.append(f'有 {stats["timeout"]} 题触发到时交卷：先圈题干限定词，拿不准也先写下最有依据的答案。')
    if stats['assisted']:
        advice.append('本场使用过提示辅助；想确认真正掌握，请到自习教室做一次独立考核。')
    if has_ungraded:
        advice.append('部分表述触发人工复核保护，本回合未扣血，请到自习教室核对原文。')
    if not advice:
        advice.append('状态不错！换个题库或挑战“过去的我”，看看自己能不能更快更稳。')

    duration_sec = round(max(0, now_ms - s['startedAtMs']) / 1000.0, 1)
    summary = (
        f"答对 {stats['correctFull']}/{total} 题（其中非辅助满分 "
        f"{sum(1 for h in s['history'] if not h['assisted'] and h['outcomeKind'] in ('fast_win', 'slow_win'))} 题），"
        f"剩余心态 我 {s['playerHp']}/{s['playerHpMax']} vs 做题王 {s['bossHp']}/{s['bossHpMax']}。"
    )
    rating_delta = int(s['ratingAfter']) - int(s['ratingBefore'])
    result = {
        'outcome': outcome,
        'outcomeLabel': labels[outcome],
        'headline': headlines[outcome],
        'summary': summary,
        'advice': advice[:4],
        'ratingBefore': s['ratingBefore'],
        'ratingAfter': s['ratingAfter'],
        'ratingDelta': rating_delta,
        'rated': bool(s['rated']),
        'unratedReason': s['unratedReason'],
        'perfect': perfect,
        'correctFull': stats['correctFull'],
        'totalRounds': total,
        'stats': stats,
        'maxCombo': s['maxCombo'],
        'durationSec': duration_sec,
        'shareText': '',
        'forfeit': bool(s.get('forfeit')),
    }
    result['shareText'] = _share_text(
        s, outcome, result['ratingBefore'], result['ratingAfter']
    )
    return result


def _finish(s, now_ms):
    now = _ms(now_ms)
    outcome = judge_outcome(s)
    s['phase'] = 'finished'
    s['outcome'] = outcome
    s['finishedAtMs'] = now
    s['pausedAtMs'] = None
    s['pauseReason'] = ''
    s['result'] = _build_result(s, outcome, now)
    s['log'] = (s['log'] + [f"对战结束 · {s['result']['outcomeLabel']}"])[-60:]
    return s


def advance(s, now_ms, expected_round=None):
    if expected_round is not None and expected_round != s['roundIndex']:
        return s
    if s['phase'] == 'finished':
        return s
    if s['phase'] != 'feedback':
        raise ValueError('当前还在作答，不能跳过题目')
    now = _ms(now_ms)
    if s['playerHp'] <= 0 or s['bossHp'] <= 0 or s['roundIndex'] + 1 >= len(s['questions']):
        return _finish(s, now)
    s['roundIndex'] += 1
    s['feedback'] = None
    s['round'] = _fresh_round(
        s['questions'][s['roundIndex']], s['assist'], s['difficulty'], now
    )
    s['phase'] = 'question'
    s['pausedAtMs'] = None
    s['pauseReason'] = ''
    return s


def concede(s, now_ms):
    if s['phase'] == 'finished':
        return s
    now = _ms(now_ms)
    s['forfeit'] = True
    return _finish(s, now)


def apply_rating(s, before, after):
    if s.get('result') is None or s['phase'] != 'finished':
        raise ValueError('对局尚未结算，不能写入积分')
    if not _is_number(before) or not _is_number(after):
        raise ValueError('积分参数无效')
    b, a = int(before), int(after)
    s['ratingBefore'] = b
    s['ratingAfter'] = a
    s['ratingDelta'] = a - b
    s['result']['ratingBefore'] = b
    s['result']['ratingAfter'] = a
    s['result']['ratingDelta'] = a - b
    s['result']['shareText'] = _share_text(s, s['result']['outcome'], b, a)


def elo_delta(rating, opponent_rating, outcome, rated_games):
    if outcome == 'retreat':
        return 0
    if outcome not in ('win', 'draw', 'lose'):
        raise ValueError('未知胜负结果')
    rating_num = _num(rating)
    opponent_num = _num(opponent_rating)
    if rating_num is None or opponent_num is None:
        raise ValueError('积分参数无效')
    games = int(rated_games) if _is_number(rated_games) else 0
    k = 40 if games < 20 else 16
    expected = 1 / (1 + 10 ** ((opponent_num - rating_num) / 400))
    actual = {'win': 1.0, 'draw': 0.5, 'lose': 0.0}[outcome]
    delta = int(_clamp(round(k * (actual - expected)), -k, k))
    if outcome == 'win':
        delta = max(1, delta)
    elif outcome == 'lose':
        delta = min(-1, delta)
    return delta


def rank_title(rating):
    value = _num(rating, 1200)
    if value < 1100:
        return '错题新手'
    if value < 1250:
        return '自习起步'
    if value < 1400:
        return '规则熟手'
    if value < 1550:
        return '解题强手'
    if value < 1700:
        return '抢答专家'
    return '做题王挑战者'


def daily_tasks(events, day_str, extra=None):
    if not isinstance(day_str, str) or not DATE_RE.match(day_str):
        raise ValueError('日期须为 YYYY-MM-DD')
    try:
        parsed = date.fromisoformat(day_str)
    except ValueError:
        raise ValueError('日期须为有效的 YYYY-MM-DD') from None
    today_events = [
        e for e in (events or [])
        if isinstance(e, dict) and e.get('date') == day_str
    ]
    play = sum(1 for e in today_events if e.get('kind') == 'finish' and e.get('outcome') != 'retreat')
    # 契约：事件 full=True 表示卷面满分（含辅助满分，Store 按 score==points 写入），
    # assisted=True 表示辅助作答；每日任务只认「未辅助满分」，与 speed_3 徽章同口径。
    correct = sum(
        1 for e in today_events
        if e.get('kind') == 'submit' and e.get('full') is True and not e.get('assisted')
    )
    win = sum(
        1 for e in today_events if e.get('kind') == 'finish' and e.get('outcome') == 'win'
    )
    speed = sum(
        1
        for e in today_events
        if e.get('kind') == 'submit'
        and e.get('full') is True
        and not e.get('assisted')
        and _is_number(e.get('elapsedMs'))
        and e['elapsedMs'] < 3000
    )
    extra = extra if isinstance(extra, dict) else {}
    if 'study' in extra and _is_number(extra.get('study')):
        study = max(0, int(extra['study']))
    else:
        study = 0
        for e in today_events:
            if e.get('kind') != 'study':
                continue
            raw_count = e.get('count', 1)
            if raw_count is None:
                raw_count = 1
            if _is_number(raw_count):
                study += max(0, int(raw_count))
    skill_count = sum(1 for e in today_events if e.get('kind') == 'skill')
    values = {
        'play': play,
        'correct': correct,
        'win': win,
        'speed': speed,
        'study': study,
        'skill': skill_count,
    }
    indices = random.Random(parsed.toordinal()).sample(range(len(TASK_TEMPLATES)), 3)
    result = []
    for index in indices:
        task_id, label, target = TASK_TEMPLATES[index]
        progress = max(0, min(target, int(values[task_id])))
        result.append(
            dict(id=task_id, label=label, progress=progress, target=target, done=progress >= target)
        )
    return result
