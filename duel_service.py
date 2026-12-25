"""对战档案、持久化编排、AI 桥接与只读原库同步（供 server.Store 混入）。"""

from contextlib import contextmanager
from datetime import datetime, timezone
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import secrets
import shutil
import sqlite3
from tempfile import TemporaryDirectory
import unicodedata
import uuid

import ai_bridge
import bank
from engine import new_project
from explain import question_key, read_cards
import duel
import question_packs


class Conflict(Exception):
    def __init__(self, message, extra=None):
        super().__init__(message)
        self.extra = dict(extra or {})


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def fingerprint(state):
    return hashlib.sha256(encode([state['name'], state['items']]).encode()).hexdigest()


def _finite_number(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _int_clamp(value, low, high, default):
    if not _finite_number(value):
        return default
    return int(max(low, min(high, int(value))))


LEGACY_STAMP_MAX = 4_000_000_000_000


def _clean_attempt(raw, items):
    """校验一条自习作答记录能否被引擎安全读取；不合法返回 None。"""
    if not isinstance(raw, dict):
        return None
    idx = raw.get('id')
    if not isinstance(idx, int) or isinstance(idx, bool) or not 0 <= idx < len(items):
        return None
    at = raw.get('at')
    if not _finite_number(at) or not 0 <= at <= LEGACY_STAMP_MAX:
        return None
    score = raw.get('score')
    if score is not None and not _finite_number(score):
        return None
    for flag in ('skip', 'valid', 'correction', 'timeout'):
        if not isinstance(raw.get(flag), bool):
            return None
    for text_key in ('mode', 'answer', 'confidence', 'cause'):
        if not isinstance(raw.get(text_key), str):
            return None
    hits = raw.get('hits')
    changes = raw.get('changes')
    if not isinstance(hits, list) or not isinstance(changes, list):
        return None
    step = raw.get('step')
    rubric = items[idx].get('rubric') or []
    if step is not None and (
        not isinstance(step, int) or isinstance(step, bool) or not 0 <= step < len(rubric)
    ):
        return None
    record = copy.deepcopy(raw)
    record['hits'] = [hit if isinstance(hit, str) else '' for hit in hits]
    record['changes'] = [
        change
        for change in changes
        if isinstance(change, dict)
        and isinstance(change.get('reason'), str)
        and _finite_number(change.get('score'))
        and (change.get('old') is None or _finite_number(change.get('old')))
    ]
    if 'revealed_at' in record:
        revealed = record['revealed_at']
        if not _finite_number(revealed) or not 0 <= revealed <= LEGACY_STAMP_MAX:
            del record['revealed_at']
    if 'original' in record and record['original'] is not None and not _finite_number(record['original']):
        del record['original']
    if 'seconds' in record and not _finite_number(record['seconds']):
        del record['seconds']
    return record


def _clean_imported_state(state, cleaned_items):
    """把旧库试卷状态收敛成自习引擎可安全读取的形状。

    作答与模考记录按下标互相引用，丢弃坏记录时同步重写 index / retry_of / exams.indices；
    exposure 交给引擎按保留下来的作答重建，避免残留的脏值在看板里抛错。
    返回 (新状态, 丢弃作答数, 丢弃模考数)。
    """
    new_state = copy.deepcopy(state)
    new_state['items'] = cleaned_items
    new_state['run'] = None
    new_state.pop('paused', None)
    new_state['last_round'] = []

    raw_attempts = new_state.get('attempts')
    kept = []
    positions = {}
    attempts_dropped = 0
    for position, raw in enumerate(raw_attempts if isinstance(raw_attempts, list) else []):
        record = _clean_attempt(raw, cleaned_items)
        if record is None:
            attempts_dropped += 1
            continue
        if 'retry_of' in record:
            ref = record['retry_of']
            target = positions.get(ref) if isinstance(ref, int) and not isinstance(ref, bool) else None
            if target is None:
                del record['retry_of']
            else:
                record['retry_of'] = target
        record['index'] = len(kept)
        positions[position] = len(kept)
        kept.append(record)
    new_state['attempts'] = kept

    raw_exams = new_state.get('exams')
    exams = []
    exams_dropped = 0
    for raw in raw_exams if isinstance(raw_exams, list) else []:
        at = raw.get('at') if isinstance(raw, dict) else None
        indices = raw.get('indices') if isinstance(raw, dict) else None
        if not _finite_number(at) or not 0 <= at <= LEGACY_STAMP_MAX or not isinstance(indices, list):
            exams_dropped += 1
            continue
        remapped = [
            positions[ref]
            for ref in indices
            if isinstance(ref, int) and not isinstance(ref, bool) and ref in positions
        ]
        if not remapped:
            exams_dropped += 1
            continue
        exam = copy.deepcopy(raw)
        exam['indices'] = remapped
        exam['timeout'] = raw.get('timeout') is True
        exams.append(exam)
    new_state['exams'] = exams

    topics = list(dict.fromkeys(q['topic'] for q in cleaned_items))
    allowed = set(topics)
    scope = new_state.get('scope')
    scope = [t for t in scope if isinstance(t, str) and t in allowed] if isinstance(scope, list) else []
    new_state['scope'] = scope or topics
    total = sum(q['points'] for q in cleaned_items)
    limit = new_state.get('limit')
    if not _finite_number(limit) or not 0.01 <= limit <= total:
        limit = total
    goal = new_state.get('goal')
    if not _finite_number(goal) or not limit <= goal <= total:
        goal = total
    new_state['limit'] = float(limit)
    new_state['goal'] = float(goal)
    exam_at = new_state.get('exam')
    if not isinstance(exam_at, str):
        exam_at = ''
    else:
        try:
            datetime.strptime(exam_at, '%Y-%m-%dT%H:%M')
        except ValueError:
            exam_at = ''
    new_state['exam'] = exam_at
    new_state['done'] = _int_clamp(new_state.get('done'), 0, len(cleaned_items), 0)
    actual = new_state.get('actual')
    new_state['actual'] = float(actual) if _finite_number(actual) and 0 <= actual <= total else None
    new_state.pop('exposure', None)
    return _json_safe(new_state), attempts_dropped, exams_dropped


def _json_safe(value, depth=0):
    """旧库 JSON 可能带 NaN/Infinity（Python 的 json.loads 会放行），入库前收敛成 null。"""
    if depth > 40:
        return None
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {
            key if isinstance(key, str) else str(key): _json_safe(item, depth + 1)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_json_safe(item, depth + 1) for item in value]
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    return str(value)


def _day_str(ms):
    dt = datetime.fromtimestamp(ms / 1000, tz=timezone.utc).astimezone()
    return dt.date().isoformat()


BADGE_DEFS = (
    {'id': 'first_win', 'title': '初胜做题王', 'desc': '赢下 1 场对战'},
    {'id': 'speed_3', 'title': '闪电落笔', 'desc': '在 3 秒内非辅助满分答对 1 题'},
    {'id': 'combo_5', 'title': '五连破防', 'desc': '单场最高连击达到 5'},
    {'id': 'perfect', 'title': '滴水不漏', 'desc': '无辅助满分赢下一场对战'},
    {'id': 'champion', 'title': '烟花通关', 'desc': '通关全部 5 章剧情'},
    {'id': 'self_study', 'title': '自习常客', 'desc': '在自习教室完成至少 1 次独立判分作答'},
    {'id': 'ghost_hunter', 'title': '超越过去', 'desc': '在「过去的我」模式获胜'},
    {'id': 'ai_battler', 'title': '人机交锋', 'desc': '完成一场 AI 做题王对战'},
)
BADGE_IDS = {item['id'] for item in BADGE_DEFS}
DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
REPORT_CATEGORIES = {'答案有误', '题目歧义', '出处过时', '表述不清', '其他'}
REPORT_ALIASES = {'题干歧义': '题目歧义', '来源待核': '出处过时'}
DUEL_WRITE_ACTIONS = {
    'duel_draft',
    'duel_submit',
    'duel_skill',
    'duel_use_skill',
    'duel_next',
    'duel_resume',
    'duel_concede',
}
DUEL_ACTIONS = DUEL_WRITE_ACTIONS | {
    'duel_bootstrap',
    'duel_load',
    'duel_ping',
    'duel_start',
    'duel_pause',
    'duel_update_profile',
    'duel_sync_wrong_study',
    'duel_study_pack',
    'duel_ai_explain',
    'ai_test',
    'duel_report',
    'duel_export',
    'duel_import',
    'legacy_import',
}


def default_profile(now_ms):
    now_ms = int(now_ms)
    return {
        'version': 1,
        'nickname': '小舟',
        'rating': 1200,
        'ratedGames': 0,
        'ratingHistory': [{'at': now_ms, 'rating': 1200}],
        'stats': {
            'played': 0,
            'won': 0,
            'lost': 0,
            'drawn': 0,
            'correctFull': 0,
            'totalScored': 0,
            'maxCombo': 0,
            'perfectWins': 0,
        },
        'story': {
            'seen': {},
            'unlockedChapter': 1,
            'cleared': {},
            'endingSeen': False,
            'unlockAll': False,
            'skipDialogue': False,
        },
        'wrongBook': {},
        'runs': [],
        'samples': [],
        'events': [],
        'badges': {},
        'preferences': {
            'instantSubmit': False,
            'sound': True,
            'volume': 0.5,
            'reducedMotion': False,
            'highContrast': False,
        },
        'recovered': False,
    }


def _clean_for_duel(raw):
    q = bank.clean_question(raw)
    if isinstance(raw, dict):
        if raw.get('category') is not None and str(raw.get('category')).strip():
            q['category'] = str(raw['category']).strip()[:80]
        if raw.get('flag'):
            q['flag'] = str(raw['flag'])
        if _finite_number(raw.get('difficulty')):
            q['difficulty'] = int(max(1, min(3, raw['difficulty'])))
    return q


def clean_profile(raw, now_ms):
    base = default_profile(now_ms)
    if not isinstance(raw, dict):
        return base
    out = default_profile(now_ms)

    nickname = raw.get('nickname')
    if isinstance(nickname, str):
        cleaned_name = ''.join(
            ch for ch in nickname if unicodedata.category(ch) != 'Cc'
        ).strip()[:16]
        if cleaned_name:
            out['nickname'] = cleaned_name
    out['rating'] = _int_clamp(raw.get('rating'), 100, 4000, 1200)
    out['ratedGames'] = _int_clamp(raw.get('ratedGames'), 0, 100000, 0)

    history = []
    raw_history = raw.get('ratingHistory')
    if isinstance(raw_history, list):
        for item in raw_history[-100:]:
            if isinstance(item, dict) and _finite_number(item.get('rating')):
                history.append({
                    'at': _int_clamp(item.get('at'), 0, 4_000_000_000_000, int(now_ms)),
                    'rating': _int_clamp(item['rating'], 100, 4000, out['rating']),
                })
    if not history:
        history = [{'at': int(now_ms), 'rating': out['rating']}]
    out['ratingHistory'] = history

    raw_stats = raw.get('stats') if isinstance(raw.get('stats'), dict) else {}
    for key in out['stats']:
        out['stats'][key] = _int_clamp(raw_stats.get(key), 0, 10_000_000, 0)

    raw_story = raw.get('story') if isinstance(raw.get('story'), dict) else {}
    story = out['story']
    for field in ('seen', 'cleared'):
        value = raw_story.get(field)
        if isinstance(value, dict):
            story[field] = {
                str(key)[:40]: True
                for key, flag in list(value.items())[:500]
                if isinstance(key, str) and flag
            }
    story['unlockedChapter'] = _int_clamp(raw_story.get('unlockedChapter'), 1, 5, 1)
    for flag in ('endingSeen', 'unlockAll', 'skipDialogue'):
        story[flag] = raw_story.get(flag) is True

    raw_prefs = raw.get('preferences') if isinstance(raw.get('preferences'), dict) else {}
    for flag in ('instantSubmit', 'sound', 'reducedMotion', 'highContrast'):
        value = raw_prefs.get(flag)
        out['preferences'][flag] = value if isinstance(value, bool) else base['preferences'][flag]
    volume = raw_prefs.get('volume')
    out['preferences']['volume'] = (
        round(max(0.0, min(1.0, float(volume))), 3)
        if _finite_number(volume)
        else base['preferences']['volume']
    )

    raw_badges = raw.get('badges')
    if isinstance(raw_badges, dict):
        for badge_id, stamp in raw_badges.items():
            if badge_id in BADGE_IDS:
                if _finite_number(stamp):
                    out['badges'][badge_id] = int(max(0, stamp))
                elif stamp is True:
                    out['badges'][badge_id] = int(now_ms)

    raw_wrong = raw.get('wrongBook') if isinstance(raw.get('wrongBook'), dict) else {}
    cleaned_wrong = []
    for entry in list(raw_wrong.values())[:2000]:
        if not isinstance(entry, dict) or not isinstance(entry.get('q'), dict):
            continue
        try:
            q = _clean_for_duel(entry['q'])
        except (ValueError, KeyError, TypeError):
            continue
        uid = duel.question_uid(q)
        mastered = entry.get('mastered') is True
        last_at = _int_clamp(entry.get('lastAt'), 0, 4_000_000_000_000, int(now_ms))
        wrong_count = _int_clamp(entry.get('wrongCount'), 1, 100000, 1)
        cleaned_wrong.append((last_at, wrong_count, uid, {
            'uid': uid,
            'q': q,
            'origin': copy.deepcopy(entry.get('origin')) if isinstance(entry.get('origin'), dict) else {},
            'wrongCount': wrong_count,
            'lastAnswer': str(entry.get('lastAnswer') or '')[:1000],
            'lastAt': last_at,
            'lastBattleId': str(entry.get('lastBattleId') or '')[:64],
            'mastered': mastered,
            'masteredAt': (
                _int_clamp(entry.get('masteredAt'), 0, 4_000_000_000_000, last_at)
                if mastered
                else None
            ),
        }))
    # uid 只能由题目本身推导：伪造或过期的内层 uid 会让错题永远无法被掌握，
    # 也会让合并导入用另一道题顶掉本机错题。同 uid 只保留最新一条（先排序再去重）。
    cleaned_wrong.sort(key=lambda pair: (-pair[0], -pair[1], pair[2]))
    out['wrongBook'] = {}
    for _last_at, _wrong_count, uid, entry in cleaned_wrong:
        if len(out['wrongBook']) >= 500:
            break
        out['wrongBook'].setdefault(uid, entry)

    raw_samples = raw.get('samples') if isinstance(raw.get('samples'), list) else []
    samples = []
    for sample in raw_samples[-600:]:
        if not isinstance(sample, dict):
            continue
        uid = sample.get('uid')
        if not isinstance(uid, str) or not uid or len(uid) > 64:
            continue
        score = sample.get('score')
        if score is not None and not _finite_number(score):
            continue
        seconds = sample.get('seconds')
        samples.append({
            'uid': uid,
            'answer': str(sample.get('answer') or '')[:1000],
            'seconds': round(float(seconds), 2) if _finite_number(seconds) and seconds >= 0 else None,
            'score': float(score) if score is not None else None,
            'points': float(sample['points']) if _finite_number(sample.get('points')) else 10.0,
            'atMs': _int_clamp(sample.get('atMs'), 0, 4_000_000_000_000, int(now_ms)),
            'assisted': sample.get('assisted') is True,
        })
    out['samples'] = samples[-600:]

    raw_runs = raw.get('runs') if isinstance(raw.get('runs'), list) else []
    runs = []
    for run in raw_runs[-20:]:
        if not isinstance(run, dict):
            continue
        rounds = []
        raw_rounds = run.get('rounds') if isinstance(run.get('rounds'), list) else []
        for item in raw_rounds[:30]:
            if not isinstance(item, dict) or not isinstance(item.get('uid'), str):
                continue
            score = item.get('score')
            if score is not None and not _finite_number(score):
                continue
            rounds.append({
                'uid': item['uid'][:64],
                'answer': str(item.get('answer') or '')[:1000],
                'seconds': (
                    round(float(item['seconds']), 2)
                    if _finite_number(item.get('seconds')) and item['seconds'] >= 0
                    else None
                ),
                'score': float(score) if score is not None else None,
                'points': float(item['points']) if _finite_number(item.get('points')) else 10.0,
                'assisted': item.get('assisted') is True,
                'atMs': _int_clamp(item.get('atMs'), 0, 4_000_000_000_000, 0),
            })
        runs.append({
            'id': str(run.get('id') or '')[:64],
            'at': _int_clamp(run.get('at'), 0, 4_000_000_000_000, int(now_ms)),
            'mode': str(run.get('mode') or 'free')[:20],
            'opponentMode': str(run.get('opponentMode') or 'standard')[:20],
            'sourceLabel': str(run.get('sourceLabel') or '')[:120],
            'outcome': str(run.get('outcome') or '')[:20],
            'rated': run.get('rated') is True,
            'rounds': rounds,
        })
    out['runs'] = runs[-20:]

    raw_events = raw.get('events') if isinstance(raw.get('events'), list) else []
    events = []
    for event in raw_events[-400:]:
        if not isinstance(event, dict):
            continue
        day = event.get('date')
        kind = event.get('kind')
        if not isinstance(day, str) or not DATE_RE.match(day) or kind not in ('submit', 'skill', 'finish', 'study'):
            continue
        clean_event = {'date': day, 'kind': kind}
        if 'full' in event:
            clean_event['full'] = event.get('full') is True
        if _finite_number(event.get('elapsedMs')):
            clean_event['elapsedMs'] = max(0, int(event['elapsedMs']))
        if isinstance(event.get('outcome'), str):
            clean_event['outcome'] = event['outcome'][:20]
        if _finite_number(event.get('count')):
            clean_event['count'] = max(0, int(event['count']))
        if 'assisted' in event:
            clean_event['assisted'] = event.get('assisted') is True
        events.append(clean_event)
    out['events'] = events[-400:]
    out['recovered'] = False
    return out


class DuelMixin:
    """与 Store 原自习 SQLite 表共存的对战扩展；每个请求独立短事务。"""

    def _duel_connect(self, readonly=False):
        if readonly:
            uri = Path(self.path).resolve().as_uri() + '?mode=ro'
            db = sqlite3.connect(uri, uri=True, timeout=15)
        else:
            db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA busy_timeout=15000')
        return db

    @contextmanager
    def _duel_ro(self):
        db = self._duel_connect(readonly=True)
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def _duel_tx(self):
        db = self._duel_connect()
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _init_duel_schema(self, db, now_ms):
        db.execute("""CREATE TABLE IF NOT EXISTS duel_battles (
            id TEXT PRIMARY KEY, phase TEXT NOT NULL, revision INTEGER NOT NULL,
            start_key TEXT UNIQUE, payload TEXT NOT NULL,
            heartbeat_ms INTEGER NOT NULL, updated_ms INTEGER NOT NULL
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS duel_profile (
            id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL,
            payload TEXT NOT NULL, updated_ms INTEGER NOT NULL
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS question_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT NOT NULL,
            category TEXT NOT NULL, detail TEXT NOT NULL, stem TEXT NOT NULL,
            reference TEXT NOT NULL, battle_id TEXT, created_ms INTEGER NOT NULL
        )""")
        db.execute(
            'CREATE INDEX IF NOT EXISTS idx_duel_battles_updated ON duel_battles(updated_ms DESC)'
        )
        row = db.execute('SELECT id FROM duel_profile WHERE id=1').fetchone()
        if row is None:
            db.execute(
                'INSERT INTO duel_profile(id,revision,payload,updated_ms) VALUES (1,1,?,?)',
                (encode(default_profile(now_ms)), int(now_ms)),
            )

    def _write_profile_backup(self, raw_text, now_ms):
        db_path = Path(self.path)
        stem = f'{db_path.stem}.profile-corrupt-{int(now_ms)}'
        for index in range(100):
            suffix = '' if index == 0 else f'-{index}'
            target = db_path.with_name(stem + suffix + '.bak')
            try:
                with open(target, 'x', encoding='utf-8', newline='') as handle:
                    handle.write(raw_text)
                return
            except FileExistsError:
                continue

    def _load_profile(self, db, now_ms):
        row = db.execute('SELECT revision, payload FROM duel_profile WHERE id=1').fetchone()
        if row is None:
            p = default_profile(now_ms)
            db.execute(
                'INSERT INTO duel_profile(id,revision,payload,updated_ms) VALUES (1,1,?,?)',
                (encode(p), int(now_ms)),
            )
            return p, 1, False
        rev = int(row['revision'])
        raw_text = row['payload']
        try:
            raw = json.loads(raw_text)
            if not isinstance(raw, dict):
                raise ValueError('档案根节点不是对象')
        except (ValueError, TypeError):
            self._write_profile_backup(raw_text, now_ms)
            p = default_profile(now_ms)
            db.execute(
                'UPDATE duel_profile SET payload=?, updated_ms=? WHERE id=1',
                (encode(p), int(now_ms)),
            )
            return p, rev, True
        p = clean_profile(raw, now_ms)
        if p != raw:
            db.execute(
                'UPDATE duel_profile SET payload=?, updated_ms=? WHERE id=1',
                (encode(p), int(now_ms)),
            )
        return p, rev, False

    def _save_profile(self, db, p, rev, now_ms, bump=False):
        clean = clean_profile(p, now_ms)
        new_rev = int(rev) + (1 if bump else 0)
        db.execute(
            'UPDATE duel_profile SET payload=?, revision=?, updated_ms=? WHERE id=1',
            (encode(clean), new_rev, int(now_ms)),
        )
        return clean, new_rev

    def _study_stats(self, db, now_ms):
        today = _day_str(now_ms)
        study_today = 0
        has_scored = False
        for row in db.execute('SELECT payload FROM projects').fetchall():
            try:
                state = json.loads(row['payload'])
            except (ValueError, TypeError):
                continue
            for attempt in state.get('attempts') or []:
                if not isinstance(attempt, dict):
                    continue
                if (
                    attempt.get('skip')
                    or attempt.get('correction')
                    or attempt.get('mode') in ('拆题', '已看解析')
                    or attempt.get('score') is None
                ):
                    continue
                has_scored = True
                at = attempt.get('at')
                if _finite_number(at):
                    try:
                        stamp = int(float(at) * 1000)
                        if _day_str(stamp) == today:
                            study_today += 1
                    except (OverflowError, OSError, ValueError):
                        pass
        return study_today, has_scored

    def _public_profile(self, db, p, rev, now_ms, recovered=False, study_stats=None):
        study_today, has_scored = study_stats if study_stats is not None else self._study_stats(db, now_ms)
        wrong_entries = sorted(
            p['wrongBook'].values(), key=lambda item: item.get('lastAt', 0), reverse=True
        )
        wrong_list = []
        for entry in wrong_entries[:100]:
            q = entry['q']
            wrong_list.append({
                'uid': entry['uid'],
                'question': duel.public_question(q),
                'wrongCount': entry['wrongCount'],
                'mastered': bool(entry['mastered']),
                'masteredAt': entry.get('masteredAt'),
                'lastAt': entry['lastAt'],
                'lastAnswer': entry.get('lastAnswer', ''),
                'reference': duel.display_answer(q),
                'note': q.get('note', ''),
                'source': q.get('source', ''),
            })
        view = {
            'version': 1,
            'nickname': p['nickname'],
            'rating': p['rating'],
            'ratedGames': p['ratedGames'],
            'ratingHistory': copy.deepcopy(p['ratingHistory']),
            'stats': copy.deepcopy(p['stats']),
            'story': copy.deepcopy(p['story']),
            'preferences': copy.deepcopy(p['preferences']),
            'badges': copy.deepcopy(p['badges']),
            'badgeCatalog': copy.deepcopy(list(BADGE_DEFS)),
            'badgeList': [
                {
                    **badge,
                    'unlockedAt': p['badges'].get(badge['id']),
                    'unlocked': badge['id'] in p['badges'],
                }
                for badge in BADGE_DEFS
            ],
            'revision': int(rev),
            'rankTitle': duel.rank_title(p['rating']),
            'unmasteredCount': sum(1 for item in wrong_entries if not item['mastered']),
            'wrongTotalCount': len(wrong_entries),
            'dailyTasks': duel.daily_tasks(p['events'], _day_str(now_ms), {'study': study_today}),
            'wrongList': wrong_list,
            'studyToday': study_today,
            'hasStudyScored': has_scored,
            'recovered': bool(recovered),
        }
        return view

    def _projects_meta(self, db):
        result = []
        for row in db.execute('SELECT id, name, payload FROM projects ORDER BY updated DESC, rowid DESC'):
            try:
                state = json.loads(row['payload'])
            except (ValueError, TypeError):
                continue
            items = state.get('items') if isinstance(state.get('items'), list) else []
            cat_counts = {}
            eligible_count = 0
            for raw in items:
                try:
                    q = _clean_for_duel(raw)
                except (ValueError, KeyError, TypeError):
                    continue
                if duel.eligibility(q, allow_rubric=False, rated=False):
                    continue
                eligible_count += 1
                cat = str(q.get('category') or q.get('topic') or '未分类')[:80]
                cat_counts[cat] = cat_counts.get(cat, 0) + 1
            categories = [
                {'name': name, 'count': count}
                for name, count in sorted(cat_counts.items(), key=lambda pair: (-pair[1], pair[0]))
            ]
            result.append({
                'id': row['id'],
                'name': row['name'],
                'questionCount': len(items),
                'eligibleCount': eligible_count,
                'categories': categories,
            })
        return result

    def _build_ghost(self, db, p):
        samples = list(p.get('samples') or [])
        for run in p.get('runs') or []:
            run_at = run.get('at') or 0
            for item in run.get('rounds') or []:
                samples.append({
                    'uid': item.get('uid'),
                    'answer': item.get('answer', ''),
                    'seconds': item.get('seconds'),
                    'score': item.get('score'),
                    'points': item.get('points'),
                    'atMs': item.get('atMs') or run_at,
                    'assisted': item.get('assisted', False),
                })
        for row in db.execute('SELECT payload FROM projects').fetchall():
            try:
                state = json.loads(row['payload'])
            except (ValueError, TypeError):
                continue
            items = state.get('items') if isinstance(state.get('items'), list) else []
            raw_attempts = state.get('attempts')
            if not isinstance(raw_attempts, list):
                continue
            for attempt in raw_attempts:
                if (
                    not isinstance(attempt, dict)
                    or attempt.get('skip')
                    or attempt.get('correction')
                    or attempt.get('mode') in ('拆题', '已看解析')
                    or attempt.get('score') is None
                ):
                    continue
                idx = attempt.get('id')
                if not isinstance(idx, int) or isinstance(idx, bool) or not 0 <= idx < len(items):
                    continue
                q = items[idx]
                if not isinstance(q, dict):
                    continue
                score = attempt.get('score')
                at = attempt.get('at')
                if not _finite_number(score) or not _finite_number(at):
                    continue
                try:
                    uid = duel.question_uid(q)
                    at_ms = int(min(max(float(at) * 1000.0, 0.0), 4_000_000_000_000.0))
                except (TypeError, ValueError, OverflowError):
                    continue
                seconds = attempt.get('seconds')
                samples.append({
                    'uid': uid,
                    'answer': str(attempt.get('answer') or ''),
                    'seconds': float(seconds) if _finite_number(seconds) and 1 <= seconds <= 600 else None,
                    'score': score,
                    'points': q.get('points', 10),
                    'atMs': at_ms,
                    'assisted': attempt.get('confidence') in ('没把握', '纯蒙的'),
                })
        deduped = {}
        for sample in samples:
            key = (sample.get('uid'), sample.get('answer'), sample.get('atMs'))
            deduped[key] = sample
        ordered = sorted(deduped.values(), key=lambda s: s.get('atMs') or 0, reverse=True)[:3000]
        return duel.ghost_profile(ordered)

    @staticmethod
    def _redact(text, cmd_or_cfg=None):
        msg = str(text or '')
        cfg = cmd_or_cfg if isinstance(cmd_or_cfg, dict) else {}
        if 'aiConfig' in cfg and isinstance(cfg.get('aiConfig'), dict):
            cfg = cfg['aiConfig']
        secret = cfg.get('apiKey') if isinstance(cfg.get('apiKey'), str) else ''
        if secret:
            msg = msg.replace(secret, '***')
        return msg

    @staticmethod
    def _battle_view(s, rev, now_ms):
        view = duel.view(s, now_ms)
        view['revision'] = int(rev)
        rs = view['roundState']
        view['skills'] = [
            {
                'id': 'hint',
                'name': '审题提示',
                'cost': 1,
                'desc': '排除干扰项或给出线索，本题按辅助作答计',
                'canUse': bool(rs['canHint']),
                'used': bool(rs['hintUsed']),
            },
            {
                'id': 'rewind',
                'name': '时间回溯',
                'cost': 1,
                'desc': '本题时间回退最多 6 秒（每题一次）',
                'canUse': bool(rs['canRewind']),
                'used': bool(rs['rewindUsed']),
            },
            {
                'id': 'flow',
                'name': '心流爆发',
                'cost': 3,
                'desc': '做题王落笔减速 30%，本题破防伤害 +25%',
                'canUse': bool(rs['canFlow']),
                'active': bool(rs['flowActive']),
            },
        ]
        return view

    @staticmethod
    def _save_battle(db, s, rev, now_ms, heartbeat_ms=None, bump=True):
        new_rev = int(rev) + (1 if bump else 0)
        hb = int(now_ms if heartbeat_ms is None else heartbeat_ms)
        db.execute(
            'UPDATE duel_battles SET phase=?, revision=?, payload=?, heartbeat_ms=?, updated_ms=? WHERE id=?',
            (s['phase'], new_rev, encode(s), hb, int(now_ms), s['id']),
        )
        return new_rev

    @staticmethod
    def _load_battle_row(db, battle_id):
        if not isinstance(battle_id, str) or not battle_id:
            raise ValueError('缺少对战编号')
        row = db.execute('SELECT * FROM duel_battles WHERE id=?', (battle_id,)).fetchone()
        if row is None:
            raise ValueError('没有找到这场对战，可能已被清理')
        s = json.loads(row['payload'])
        s['id'] = battle_id
        return row, s

    @staticmethod
    def _active_row(db):
        return db.execute(
            "SELECT * FROM duel_battles WHERE phase != 'finished' ORDER BY updated_ms DESC LIMIT 1"
        ).fetchone()

    @staticmethod
    def _digest(cmd, exclude=('key',)):
        clean = {key: value for key, value in cmd.items() if key not in exclude}
        return hashlib.sha256(encode(clean).encode('utf-8')).hexdigest()

    @staticmethod
    def _receipt(db, project, key):
        row = db.execute(
            'SELECT digest FROM requests WHERE project=? AND key=?', (project, key)
        ).fetchone()
        return row['digest'] if row is not None else None

    @staticmethod
    def _put_receipt(db, project, key, digest):
        db.execute('INSERT INTO requests(project,key,digest) VALUES (?,?,?)', (project, key, digest))

    def _dispatch_duel(self, cmd, now, now_ms):
        op = cmd.get('action')
        now_ms = int(now_ms)
        now = int(now)
        if op == 'duel_bootstrap':
            return self._duel_bootstrap(now_ms)
        if op == 'duel_load':
            return self._duel_load(cmd, now_ms)
        if op == 'duel_ping':
            return self._duel_ping(cmd, now_ms)
        if op == 'duel_start':
            return self._duel_start(cmd, now, now_ms)
        if op == 'duel_pause':
            return self._duel_pause(cmd, now_ms)
        if op in DUEL_WRITE_ACTIONS:
            return self._duel_mutate(cmd, now_ms, op)
        if op == 'duel_update_profile':
            return self._duel_update_profile(cmd, now_ms)
        if op == 'duel_sync_wrong_study':
            return self._duel_sync_wrong_study(cmd, now, now_ms)
        if op == 'duel_study_pack':
            return self._duel_study_pack(cmd, now, now_ms)
        if op == 'duel_ai_explain':
            return self._duel_ai_explain(cmd, now_ms)
        if op == 'ai_test':
            return self._duel_ai_test(cmd)
        if op == 'duel_report':
            return self._duel_report(cmd, now_ms)
        if op == 'duel_export':
            return self._duel_export(now_ms)
        if op == 'duel_import':
            return self._duel_import(cmd, now_ms)
        if op == 'legacy_import':
            return self._legacy_import(now)
        raise ValueError('未知的对战操作')

    def _chapter_views(self, p):
        story = p['story']
        result = []
        for chapter in question_packs.chapters():
            item = {k: copy.deepcopy(v) for k, v in chapter.items()}
            unlocked = bool(
                story['unlockAll'] or int(chapter.get('index', 1)) <= int(story['unlockedChapter'])
            )
            item['unlocked'] = unlocked
            item['cleared'] = bool(story['cleared'].get(chapter['id']))
            result.append(item)
        return result

    def _duel_bootstrap(self, now_ms):
        with self._duel_tx() as db:
            p, p_rev, recovered = self._load_profile(db, now_ms)
            profile_dirty = False
            active = None
            row = self._active_row(db)
            if row is not None:
                s = json.loads(row['payload'])
                s['id'] = row['id']
                rev = int(row['revision'])
                if duel.recover_interruption(s, now_ms, row['heartbeat_ms']):
                    rev = self._save_battle(db, s, rev, now_ms, heartbeat_ms=now_ms, bump=True)
                active = self._battle_view(s, rev, now_ms)
            study_stats = self._study_stats(db, now_ms)
            if study_stats[1] and 'self_study' not in p['badges']:
                p['badges']['self_study'] = int(now_ms)
                profile_dirty = True
            if profile_dirty:
                p, p_rev = self._save_profile(db, p, p_rev, now_ms, bump=True)
            recent = []
            for finished in db.execute(
                "SELECT payload, updated_ms FROM duel_battles WHERE phase='finished' "
                'ORDER BY updated_ms DESC LIMIT 8'
            ).fetchall():
                try:
                    state = json.loads(finished['payload'])
                except (ValueError, TypeError):
                    continue
                res = state.get('result') or {}
                recent.append({
                    'id': state.get('id'),
                    'mode': state.get('mode'),
                    'chapterId': state.get('chapterId'),
                    'sourceLabel': state.get('sourceLabel'),
                    'outcome': state.get('outcome') or res.get('outcome'),
                    'outcomeLabel': res.get('outcomeLabel') or '',
                    'rated': bool(state.get('rated')),
                    'result': res,
                    'finishedAtMs': state.get('finishedAtMs') or finished['updated_ms'],
                    'playerHp': state.get('playerHp', 0),
                    'bossHp': state.get('bossHp', 0),
                    'correctFull': (state.get('stats') or {}).get('correctFull', 0),
                    'totalRounds': len(state.get('questions') or []),
                    'ratingDelta': res.get('ratingDelta', 0),
                })
            profile_view = self._public_profile(db, p, p_rev, now_ms, recovered, study_stats)
            projects_meta = self._projects_meta(db)
            ghost = self._build_ghost(db, p)

        legacy = Path(self.legacy_path) if self.legacy_path else None
        try:
            legacy_available = bool(
                legacy and legacy.is_file() and legacy.resolve() != Path(self.path).resolve()
            )
        except OSError:
            legacy_available = False
        ghost_info = {
            'sampleCount': ghost.get('sampleCount', 0),
            'accuracySamples': ghost.get('accuracySamples', 0),
            'medianSeconds': ghost.get('medianSeconds'),
            'accuracy': ghost.get('accuracy'),
            'ready': bool(ghost.get('ready')),
        }
        return {
            'serverNowMs': int(now_ms),
            'profile': profile_view,
            'activeBattle': active,
            'recentBattles': recent,
            'packs': question_packs.pack_catalog(),
            'chapters': self._chapter_views(p),
            'projects': projects_meta,
            'ghostInfo': ghost_info,
            'legacyAvailable': legacy_available,
            'legacyLabel': str(legacy) if legacy_available else '未启用原助手同步（可在自习教室直接导入试卷）',
        }

    def _duel_load(self, cmd, now_ms):
        with self._duel_tx() as db:
            row, s = self._load_battle_row(db, cmd.get('id'))
            p, p_rev, recovered = self._load_profile(db, now_ms)
            rev = int(row['revision'])
            if duel.recover_interruption(s, now_ms, row['heartbeat_ms']):
                rev = self._save_battle(db, s, rev, now_ms, heartbeat_ms=now_ms, bump=True)
            study_stats = self._study_stats(db, now_ms)
            if study_stats[1] and 'self_study' not in p['badges']:
                p['badges']['self_study'] = int(now_ms)
                p, p_rev = self._save_profile(db, p, p_rev, now_ms, bump=True)
            profile_view = self._public_profile(db, p, p_rev, now_ms, recovered, study_stats)
            battle_view = self._battle_view(s, rev, now_ms)
        return {'battle': battle_view, 'profile': profile_view}

    def _duel_ping(self, cmd, now_ms):
        with self._duel_tx() as db:
            battle_id = cmd.get('id')
            if isinstance(battle_id, str) and battle_id:
                row = db.execute(
                    'SELECT phase, payload, revision, heartbeat_ms FROM duel_battles WHERE id=?',
                    (battle_id,),
                ).fetchone()
                if row is not None and row['phase'] == 'question':
                    s = json.loads(row['payload'])
                    s['id'] = battle_id
                    # 休眠/断网醒来后补发的 ping 不能把过期心跳刷成当前时刻，
                    # 否则会绕过 R11 中断保护；过期时先在最后心跳处冻结再返回。
                    if duel.recover_interruption(s, now_ms, row['heartbeat_ms']):
                        self._save_battle(db, s, int(row['revision']), now_ms, heartbeat_ms=now_ms, bump=True)
                    else:
                        db.execute(
                            'UPDATE duel_battles SET heartbeat_ms=? WHERE id=?', (int(now_ms), battle_id)
                        )
        return {'ok': True, 'serverNowMs': int(now_ms)}

    def _duel_pause(self, cmd, now_ms):
        with self._duel_tx() as db:
            row, s = self._load_battle_row(db, cmd.get('id'))
            p, p_rev, recovered = self._load_profile(db, now_ms)
            rev = int(row['revision'])
            before = s.get('pausedAtMs')
            # 迟到的 pause（例如休眠期间发出的切后台保护）必须在最后心跳处冻结，
            # 不能按到达时刻把休眠时间算进已用时。
            if duel.recover_interruption(s, now_ms, row['heartbeat_ms']):
                late_reason = str(cmd.get('reason') or '')[:40]
                if late_reason:
                    s['pauseReason'] = f"{s['pauseReason']} · 请求迟到：{late_reason}"[:80]
            else:
                duel.pause(s, now_ms, reason=str(cmd.get('reason') or '手动暂停')[:80])
            if s.get('pausedAtMs') != before:
                rev = self._save_battle(db, s, rev, now_ms, heartbeat_ms=now_ms, bump=True)
            profile_view = self._public_profile(db, p, p_rev, now_ms, recovered)
            battle_view = self._battle_view(s, rev, now_ms)
        return {'battle': battle_view, 'profile': profile_view}

    @staticmethod
    def _expected_round(cmd):
        if 'round' not in cmd or cmd.get('round') is None:
            return None
        value = cmd.get('round')
        if not isinstance(value, int) or isinstance(value, bool):
            raise ValueError('题号格式不正确')
        return value

    def _duel_mutate(self, cmd, now_ms, op):
        bid = cmd.get('id')
        project_ns = f'duel:{bid}'
        key = cmd.get('key')
        if key is None or key == '':
            key = uuid.uuid4().hex
        if not isinstance(key, str) or not 1 <= len(key) <= 120:
            raise ValueError('请求编号格式不正确')
        digest = self._digest(cmd, exclude=('key', 'rev'))
        timeout_flag = cmd.get('timeout', False)
        if op == 'duel_submit' and not isinstance(timeout_flag, bool):
            raise ValueError('超时参数格式不正确')

        with self._duel_tx() as db:
            row, s = self._load_battle_row(db, bid)
            p, p_rev, recovered = self._load_profile(db, now_ms)
            rev = int(row['revision'])
            receipt_digest = self._receipt(db, project_ns, key)
            if receipt_digest is not None:
                if receipt_digest != digest:
                    raise Conflict('该请求编号已被使用，请核对当前对局', {'battleId': bid})
                return {
                    'battle': self._battle_view(s, rev, now_ms),
                    'profile': self._public_profile(db, p, p_rev, now_ms, recovered),
                    'unlockInfo': {},
                }

            client_rev = cmd.get('rev')
            if not isinstance(client_rev, int) or isinstance(client_rev, bool) or client_rev != rev:
                raise Conflict('此对战进度已更新，已为你同步最新战况', {'battleId': bid})

            if s['phase'] != 'finished' and duel.recover_interruption(s, now_ms, row['heartbeat_ms']):
                rev = self._save_battle(db, s, rev, now_ms, heartbeat_ms=now_ms, bump=True)
                # 本次请求并未执行，绝不能写幂等回执，否则恢复后同 key 重试永远不结算。
                return {
                    'battle': self._battle_view(s, rev, now_ms),
                    'profile': self._public_profile(db, p, p_rev, now_ms, recovered),
                    'unlockInfo': {},
                    'recoveredPause': True,
                }

            changed = False
            profile_dirty = False
            unlock_info = {}
            if op == 'duel_draft':
                answer = cmd.get('answer', '')
                if not isinstance(answer, str):
                    raise ValueError('草稿答案须为文本')
                old = s['round']['draft']
                duel.draft(s, answer, now_ms)
                changed = s['round']['draft'] != old
            elif op == 'duel_submit':
                expected = self._expected_round(cmd)
                history_before = len(s['history'])
                duel.submit(
                    s,
                    answer=cmd.get('answer'),
                    now_ms=now_ms,
                    timeout=timeout_flag,
                    client_elapsed_ms=cmd.get('clientElapsedMs'),
                    expected_round=expected,
                )
                changed = len(s['history']) > history_before
                if changed:
                    last = s['history'][-1]
                    score = last.get('playerScore')
                    if score is not None:
                        at_ms = int(last.get('atMs') or now_ms)
                        p['samples'].append({
                            'uid': last['uid'],
                            'answer': str(last.get('playerAnswer') or '')[:1000],
                            'seconds': round(max(0, last.get('elapsedMs', 0)) / 1000.0, 2),
                            'score': score,
                            'points': last.get('points', 0),
                            'atMs': at_ms,
                            'assisted': bool(last.get('assisted')),
                        })
                        p['samples'] = p['samples'][-600:]
                        p['events'].append({
                            'date': _day_str(now_ms),
                            'kind': 'submit',
                            'full': bool(score == last.get('points')),
                            'elapsedMs': int(last.get('elapsedMs') or 0),
                            'assisted': bool(last.get('assisted')),
                        })
                        p['events'] = p['events'][-400:]
                        profile_dirty = True
            elif op in ('duel_skill', 'duel_use_skill'):
                skill_name = cmd.get('skill')
                duel.skill(s, skill_name, now_ms)
                changed = True
                p['events'].append({'date': _day_str(now_ms), 'kind': 'skill'})
                p['events'] = p['events'][-400:]
                profile_dirty = True
            elif op == 'duel_next':
                expected = self._expected_round(cmd)
                phase_before = s['phase']
                index_before = s['roundIndex']
                duel.advance(s, now_ms, expected_round=expected)
                changed = s['phase'] != phase_before or s['roundIndex'] != index_before
                if changed and s['phase'] == 'finished' and not s.get('rewardsApplied'):
                    unlock_info = self._apply_rewards(db, s, p, now_ms)
                    profile_dirty = True
            elif op == 'duel_resume':
                was_paused = s.get('pausedAtMs') is not None
                duel.resume(s, now_ms)
                changed = was_paused and s.get('pausedAtMs') is None
            elif op == 'duel_concede':
                was_finished = s['phase'] == 'finished'
                duel.concede(s, now_ms)
                changed = not was_finished and s['phase'] == 'finished'
                if changed and not s.get('rewardsApplied'):
                    unlock_info = self._apply_rewards(db, s, p, now_ms)
                    profile_dirty = True

            if changed:
                rev = self._save_battle(db, s, rev, now_ms, heartbeat_ms=now_ms, bump=True)
                if profile_dirty:
                    p, p_rev = self._save_profile(db, p, p_rev, now_ms, bump=True)
                self._put_receipt(db, project_ns, key, digest)
                db.execute(
                    "DELETE FROM requests WHERE project LIKE 'duel:%' AND rowid NOT IN ("
                    "SELECT rowid FROM requests WHERE project LIKE 'duel:%' ORDER BY rowid DESC LIMIT 5000)"
                )
            profile_view = self._public_profile(db, p, p_rev, now_ms, recovered)
            battle_view = self._battle_view(s, rev, now_ms)
        return {'battle': battle_view, 'profile': profile_view, 'unlockInfo': unlock_info}

    def _apply_rewards(self, db, s, p, now_ms):
        outcome = s.get('outcome') or duel.judge_outcome(s)
        s['outcome'] = outcome
        before = int(p['rating'])
        after = before
        if s.get('rated') and outcome in ('win', 'draw', 'lose'):
            delta = duel.elo_delta(before, s['opponentRating'], outcome, p.get('ratedGames', 0))
            after = max(100, before + delta)
            p['ratedGames'] = int(p.get('ratedGames', 0)) + 1
            p['rating'] = after
            p['ratingHistory'].append({'at': int(now_ms), 'rating': after})
            p['ratingHistory'] = p['ratingHistory'][-100:]
        if s.get('result') is not None:
            duel.apply_rating(s, before, after)
        else:
            s['ratingBefore'], s['ratingAfter'], s['ratingDelta'] = before, after, after - before

        stats = p['stats']
        if outcome != 'retreat':
            stats['played'] += 1
            stats[{'win': 'won', 'lose': 'lost', 'draw': 'drawn'}[outcome]] += 1
        s_stats = s.get('stats') or {}
        stats['correctFull'] += int(s_stats.get('correctFull', 0))
        stats['totalScored'] += sum(1 for h in s['history'] if h.get('playerScore') is not None)
        stats['maxCombo'] = max(int(stats.get('maxCombo', 0)), int(s.get('maxCombo', 0)))
        perfect_win = bool(
            outcome == 'win'
            and s['questions']
            and s_stats.get('correctFull', 0) == len(s['questions'])
            and s_stats.get('assisted', 0) == 0
        )
        if perfect_win:
            stats['perfectWins'] += 1

        q_by_uid = {duel.question_uid(q): q for q in s['questions']}
        origins = s.get('origins') if isinstance(s.get('origins'), dict) else {}
        for item in s['history']:
            uid = item.get('uid')
            score = item.get('playerScore')
            if score is None or not uid:
                continue
            entry = p['wrongBook'].get(uid)
            assisted = bool(item.get('assisted'))
            full = score == item.get('points')
            if entry is not None and entry.get('lastBattleId') != s['id'] and not assisted and full:
                entry['mastered'] = True
                entry['masteredAt'] = int(item.get('atMs') or now_ms)
            is_wrong = item.get('outcomeKind') == 'partial' or (not full and score is not None)
            if is_wrong:
                q = q_by_uid.get(uid)
                if q is None:
                    q = (entry or {}).get('q')
                if q is None:
                    continue
                origin = origins.get(uid) or s.get('origin') or {}
                if entry is None:
                    entry = {
                        'uid': uid,
                        'q': copy.deepcopy(q),
                        'origin': copy.deepcopy(origin),
                        'wrongCount': 0,
                        'lastAnswer': '',
                        'lastAt': int(now_ms),
                        'lastBattleId': s['id'],
                        'mastered': False,
                        'masteredAt': None,
                    }
                    p['wrongBook'][uid] = entry
                entry['q'] = copy.deepcopy(q)
                entry['origin'] = copy.deepcopy(origin)
                entry['wrongCount'] = int(entry.get('wrongCount', 0)) + 1
                entry['lastAnswer'] = str(item.get('playerAnswer') or '')[:1000]
                entry['lastAt'] = int(item.get('atMs') or now_ms)
                entry['lastBattleId'] = s['id']
                entry['mastered'] = False
                entry['masteredAt'] = None

        if len(p['wrongBook']) > 500:
            ordered = sorted(
                p['wrongBook'].values(), key=lambda item: item.get('lastAt', 0), reverse=True
            )
            p['wrongBook'] = {item['uid']: item for item in ordered[:500]}

        p['runs'].append({
            'id': s['id'],
            'at': int(now_ms),
            'mode': s.get('mode', 'free'),
            'opponentMode': s.get('opponentMode', 'standard'),
            'sourceLabel': s.get('sourceLabel', ''),
            'outcome': outcome,
            'rated': bool(s.get('rated')),
            'rounds': [
                {
                    'uid': item['uid'],
                    'answer': item.get('playerAnswer', ''),
                    'seconds': round(max(0, item.get('elapsedMs', 0)) / 1000.0, 2),
                    'score': item.get('playerScore'),
                    'points': item.get('points', 0),
                    'assisted': bool(item.get('assisted')),
                    'atMs': int(item.get('atMs') or now_ms),
                }
                for item in s['history']
            ],
        })
        p['runs'] = p['runs'][-20:]
        if outcome != 'retreat':
            p['events'].append({'date': _day_str(now_ms), 'kind': 'finish', 'outcome': outcome})
            p['events'] = p['events'][-400:]

        unlocked_before = int(p['story']['unlockedChapter'])
        chapter_id = s.get('chapterId') or ''
        if s.get('mode') == 'story' and outcome == 'win' and chapter_id:
            p['story']['cleared'][chapter_id] = True
            try:
                chapter_index = int(chapter_id.removeprefix('ch'))
            except ValueError:
                chapter_index = 0
            if 1 <= chapter_index <= 5:
                p['story']['unlockedChapter'] = max(
                    unlocked_before, min(5, chapter_index + 1)
                )

        new_badges = []
        candidates = {
            'first_win': stats.get('won', 0) >= 1,
            'speed_3': any(
                not h.get('assisted')
                and h.get('playerScore') == h.get('points')
                and h.get('elapsedMs', 999999) < 3000
                for h in s['history']
            ),
            'combo_5': stats.get('maxCombo', 0) >= 5 or s.get('maxCombo', 0) >= 5,
            'perfect': perfect_win,
            'champion': all(p['story']['cleared'].get(f'ch{i}') for i in range(1, 6)),
            'ghost_hunter': s.get('opponentMode') == 'ghost' and outcome == 'win',
            'ai_battler': s.get('opponentMode') == 'ai' and outcome != 'retreat',
        }
        study_today, has_scored = self._study_stats(db, now_ms)
        candidates['self_study'] = has_scored
        for badge in BADGE_DEFS:
            bid = badge['id']
            if candidates.get(bid) and bid not in p['badges']:
                p['badges'][bid] = int(now_ms)
                new_badges.append(bid)

        s['rewardsApplied'] = True
        return {
            'badges': new_badges,
            'unlockedChapter': p['story']['unlockedChapter'],
            'chapterUnlockedAdvanced': p['story']['unlockedChapter'] > unlocked_before,
            'clearedChapter': chapter_id if chapter_id and p['story']['cleared'].get(chapter_id) else None,
        }

    def _duel_start(self, cmd, now, now_ms):
        if not self.duel_start_lock.acquire(blocking=False):
            raise Conflict('正在创建另一场对战，请稍候')
        try:
            key = cmd.get('key')
            if key is None or key == '':
                key = uuid.uuid4().hex
            if not isinstance(key, str) or not 8 <= len(key) <= 80 or any(ord(c) < 32 for c in key):
                raise ValueError('开始请求编号须为 8～80 个字符')
            digest = self._digest(cmd, exclude=('key',))

            with self._duel_ro() as db:
                receipt = self._receipt(db, 'duel:start', key)
                if receipt is not None:
                    if receipt != digest:
                        raise Conflict('该请求编号已被使用，请重新发起')
                    row = db.execute(
                        'SELECT * FROM duel_battles WHERE start_key=?', (key,)
                    ).fetchone()
                    if row is not None:
                        s = json.loads(row['payload'])
                        s['id'] = row['id']
                        p, p_rev, recovered = self._load_profile_readonly(db, now_ms)
                        return {
                            'battle': self._battle_view(s, int(row['revision']), now_ms),
                            'profile': self._public_profile(db, p, p_rev, now_ms, recovered),
                            'aiMeta': copy.deepcopy(s.get('aiMeta') or {}),
                        }
            with self._duel_tx() as db:
                p, p_rev, _ = self._load_profile(db, now_ms)
                ghost = self._build_ghost(db, p)
                prev_finished = db.execute(
                    "SELECT payload FROM duel_battles WHERE phase='finished' "
                    'ORDER BY updated_ms DESC LIMIT 1'
                ).fetchone()

            mode = cmd.get('mode', 'free')
            if mode not in ('story', 'free', 'revenge'):
                raise ValueError('未知对战模式')
            opponent_mode = cmd.get('opponentMode', 'standard')
            if opponent_mode not in duel.OPPONENT_MODES:
                raise ValueError('未知做题王模式')
            assist = cmd.get('assist', 'standard')
            if assist not in duel.ASSIST_MODES:
                raise ValueError('未知限时辅助方式')
            difficulty = cmd.get('difficulty', 'normal')
            if difficulty not in duel.DIFFICULTIES:
                raise ValueError('未知难度')

            chapter = None
            chapter_id = ''
            chapter_title = ''
            categories = cmd.get('categories')
            if categories is not None and (
                not isinstance(categories, list)
                or not all(isinstance(c, str) and c.strip() for c in categories)
            ):
                raise ValueError('主题筛选格式不正确')
            boss_override = None
            origin = {}
            origins_by_uid = {}

            if mode == 'story':
                chapter_id = str(cmd.get('chapterId') or '')
                chapter = next(
                    (c for c in question_packs.chapters() if c['id'] == chapter_id), None
                )
                if chapter is None:
                    raise ValueError('剧情章节不存在')
                if not (
                    p['story']['unlockAll']
                    or int(chapter['index']) <= int(p['story']['unlockedChapter'])
                ):
                    raise ValueError('请先通关前一章，或在设置中开启“解锁全部剧情”')
                pool_raw = question_packs.get_questions(
                    chapter.get('packIds'), chapter.get('categories')
                )
                count = int(chapter['count'])
                difficulty = chapter.get('difficulty', difficulty)
                boss_override = chapter.get('boss')
                chapter_title = chapter.get('title', chapter_id)
                source_label = f"剧情第{chapter['index']}章 · {chapter_title}"
                scope_label = chapter.get('subtitle') or chapter_title
                origin = {'kind': 'story', 'chapterId': chapter_id, 'packIds': chapter.get('packIds')}
            elif mode == 'revenge':
                raw_count = cmd.get('count', 10)
                if not isinstance(raw_count, int) or isinstance(raw_count, bool) or not 1 <= raw_count <= 15:
                    raise ValueError('错题复仇题数须为 1～15')
                pool_raw = []
                for entry in sorted(
                    p['wrongBook'].values(), key=lambda item: item.get('lastAt', 0), reverse=True
                ):
                    if entry.get('mastered'):
                        continue
                    try:
                        q = _clean_for_duel(entry['q'])
                    except (ValueError, KeyError, TypeError):
                        continue
                    uid = duel.question_uid(q)
                    origins_by_uid[uid] = entry.get('origin') or {'kind': 'wrongbook'}
                    pool_raw.append(q)
                if not pool_raw:
                    raise ValueError('错题本里还没有未攻克的题目，先去挑战几场吧')
                count = max(3, min(raw_count, len(pool_raw)))
                source_label = '错题复仇'
                scope_label = f'未掌握错题 {len(pool_raw)} 题'
                origin = {'kind': 'wrongbook'}
            else:
                raw_count = cmd.get('count', 5)
                if not isinstance(raw_count, int) or isinstance(raw_count, bool) or not 3 <= raw_count <= 15:
                    raise ValueError('自由对战题数须为 3～15')
                count = raw_count
                project_id = cmd.get('projectId')
                if project_id:
                    with self._duel_ro() as db:
                        row = db.execute(
                            'SELECT name, payload FROM projects WHERE id=?', (str(project_id),)
                        ).fetchone()
                    if row is None:
                        raise ValueError('没有找到所选自习试卷')
                    state = json.loads(row['payload'])
                    pool_raw = []
                    for raw_q in state.get('items') or []:
                        try:
                            q = _clean_for_duel(raw_q)
                        except (ValueError, KeyError, TypeError):
                            continue
                        cat = str(q.get('category') or q.get('topic') or '')
                        if categories and cat not in categories and q.get('topic') not in categories:
                            continue
                        pool_raw.append(q)
                    source_label = f"自习试卷 · {row['name']}"
                    scope_label = row['name']
                    origin = {'kind': 'project', 'projectId': str(project_id)}
                else:
                    pack_ids = cmd.get('packIds')
                    if pack_ids is not None:
                        if (
                            not isinstance(pack_ids, list)
                            or not pack_ids
                            or not all(isinstance(pid, str) for pid in pack_ids)
                        ):
                            raise ValueError('请至少选择一个有效的内置题库')
                    pool_raw = question_packs.get_questions(pack_ids, categories)
                    catalog = question_packs.pack_catalog()
                    titles = {item['id']: item['title'] for item in catalog}
                    chosen_ids = list(pack_ids) if pack_ids else [item['id'] for item in catalog]
                    label_names = [titles.get(pid, pid) for pid in chosen_ids]
                    shown = '、'.join(label_names[:3]) + (
                        f' 等{len(label_names)}包' if len(label_names) > 3 else ''
                    )
                    if categories:
                        shown = f"{shown}（{len(categories)} 个主题）"
                    source_label = '自由挑战'
                    scope_label = shown
                    origin = {'kind': 'pack', 'packIds': chosen_ids}

            rated_candidate = bool(
                assist == 'standard'
                and mode in ('story', 'free')
                and count >= 5
                and (opponent_mode != 'ghost' or ghost.get('ready'))
            )
            allow_rubric = cmd.get('allowRubric') is True and not rated_candidate
            pool = []
            seen_uids = set()
            for raw_q in pool_raw:
                try:
                    q = raw_q if 'answer' in raw_q else _clean_for_duel(raw_q)
                    uid = duel.question_uid(q)
                    if uid in seen_uids:
                        continue
                    reason = duel.eligibility(q, allow_rubric=allow_rubric, rated=rated_candidate)
                except (ValueError, KeyError, TypeError):
                    continue
                if reason:
                    continue
                seen_uids.add(uid)
                pool.append(q)

            if mode != 'revenge' and len(pool) < count:
                raise ValueError(f'当前范围只有 {len(pool)} 道可对战题（需要 {count} 题）')

            with self._duel_ro() as db:
                active = self._active_row(db)
                if active is not None:
                    raise Conflict(
                        '上一场对战尚未结束，请继续或先结束本场',
                        {'battleId': active['id']},
                    )

            if prev_finished is not None and mode != 'revenge':
                try:
                    prev_state = json.loads(prev_finished['payload'])
                    prev_uids = {duel.question_uid(q) for q in prev_state.get('questions') or []}
                    fresh = [q for q in pool if duel.question_uid(q) not in prev_uids]
                    if len(fresh) >= count:
                        pool = fresh
                except (ValueError, TypeError):
                    pass

            seed = secrets.randbits(32)
            rng = random.Random(seed)
            if len(pool) >= count:
                selected = rng.sample(pool, count)
            else:
                selected = []
                while len(selected) < count:
                    batch = rng.sample(pool, len(pool))
                    if selected and len(batch) > 1 and batch[0] == selected[-1]:
                        batch[0], batch[1] = batch[1], batch[0]
                    selected.extend(batch)
                selected = selected[:count]
            for q in selected:
                uid = duel.question_uid(q)
                origins_by_uid.setdefault(uid, copy.deepcopy(origin))

            ai_moves = {}
            ai_meta = {}
            if opponent_mode == 'ai':
                try:
                    ai_moves, ai_meta = ai_bridge.generate_moves(
                        cmd.get('aiConfig') or {}, selected, transport=self.ai_transport
                    )
                    ai_meta = {
                        'requested': int(ai_meta.get('requested', count)),
                        'answered': int(ai_meta.get('answered', 0)),
                        'fallback': int(ai_meta.get('fallback', count)),
                        'reason': self._redact(ai_meta.get('reason', ''), cmd)[:300],
                    }
                except (ValueError, OSError, RuntimeError) as error:
                    ai_moves = {}
                    ai_meta = {
                        'requested': count,
                        'answered': 0,
                        'fallback': count,
                        'reason': self._redact(error, cmd)[:300],
                    }

            battle_id = uuid.uuid4().hex
            config = {
                'id': battle_id,
                'mode': mode,
                'chapterId': chapter_id,
                'chapterTitle': chapter_title,
                'sourceLabel': source_label,
                'scopeLabel': scope_label,
                'origin': origin,
                'origins': origins_by_uid,
                'opponentMode': opponent_mode,
                'assist': assist,
                'difficulty': difficulty,
                'seed': seed,
                'allowRubric': allow_rubric,
                'rating': int(p['rating']),
                'aiMeta': ai_meta,
            }
            if boss_override:
                config['boss'] = copy.deepcopy(boss_override)
            s = duel.new_battle(config, selected, ghost, now_ms, ai_moves=ai_moves)

            with self._duel_tx() as db:
                receipt = self._receipt(db, 'duel:start', key)
                if receipt is not None:
                    if receipt != digest:
                        raise Conflict('该请求编号已被使用，请重新发起')
                    existing = db.execute(
                        'SELECT * FROM duel_battles WHERE start_key=?', (key,)
                    ).fetchone()
                    if existing is not None:
                        ex_s = json.loads(existing['payload'])
                        ex_s['id'] = existing['id']
                        fresh_p, fresh_rev, rec = self._load_profile(db, now_ms)
                        return {
                            'battle': self._battle_view(ex_s, int(existing['revision']), now_ms),
                            'profile': self._public_profile(db, fresh_p, fresh_rev, now_ms, rec),
                            'aiMeta': copy.deepcopy(ex_s.get('aiMeta') or {}),
                        }
                active = self._active_row(db)
                if active is not None:
                    raise Conflict(
                        '上一场对战尚未结束，请继续或先结束本场',
                        {'battleId': active['id']},
                    )
                db.execute(
                    'INSERT INTO duel_battles(id,phase,revision,start_key,payload,heartbeat_ms,updated_ms) '
                    'VALUES (?,?,?,?,?,?,?)',
                    (battle_id, s['phase'], 1, key, encode(s), int(now_ms), int(now_ms)),
                )
                self._put_receipt(db, 'duel:start', key, digest)
                fresh_p, fresh_rev, _ = self._load_profile(db, now_ms)
                profile_dirty = False
                if chapter_id:
                    fresh_p['story']['seen'][chapter_id] = True
                    profile_dirty = True
                fresh_p, fresh_rev = self._save_profile(
                    db, fresh_p, fresh_rev, now_ms, bump=profile_dirty
                )
                db.execute(
                    "DELETE FROM duel_battles WHERE phase='finished' AND id NOT IN ("
                    "SELECT id FROM duel_battles WHERE phase='finished' "
                    'ORDER BY updated_ms DESC LIMIT 80)'
                )
                study_stats = self._study_stats(db, now_ms)
                profile_view = self._public_profile(
                    db, fresh_p, fresh_rev, now_ms, False, study_stats
                )
            return {
                'battle': self._battle_view(s, 1, now_ms),
                'profile': profile_view,
                'aiMeta': copy.deepcopy(s.get('aiMeta') or {}),
            }
        finally:
            self.duel_start_lock.release()

    @staticmethod
    def _load_profile_readonly(db, now_ms):
        row = db.execute('SELECT revision, payload FROM duel_profile WHERE id=1').fetchone()
        if row is None:
            return default_profile(now_ms), 1, False
        try:
            raw = json.loads(row['payload'])
            if not isinstance(raw, dict):
                raise ValueError('bad profile')
            return clean_profile(raw, now_ms), int(row['revision']), False
        except (ValueError, TypeError):
            return default_profile(now_ms), int(row['revision']), True

    def _duel_update_profile(self, cmd, now_ms):
        rev_in = cmd.get('rev')
        if not isinstance(rev_in, int) or isinstance(rev_in, bool):
            raise Conflict('档案版本号缺失，请刷新后重试')
        key = cmd.get('key') or uuid.uuid4().hex
        if not isinstance(key, str) or not 1 <= len(key) <= 120:
            raise ValueError('请求编号格式不正确')
        digest = self._digest(cmd, exclude=('key',))
        with self._duel_tx() as db:
            p, rev, recovered = self._load_profile(db, now_ms)
            receipt = self._receipt(db, 'duel:profile', key)
            if receipt is not None:
                if receipt != digest:
                    raise Conflict('该请求编号已被使用')
                return {'profile': self._public_profile(db, p, rev, now_ms, recovered)}
            if rev_in != rev:
                raise Conflict('档案已在其它页面更新，已为你同步最新设置')

            if 'nickname' in cmd:
                name = cmd.get('nickname')
                if not isinstance(name, str):
                    raise ValueError('昵称须为文本')
                cleaned = ''.join(ch for ch in name if unicodedata.category(ch) != 'Cc').strip()
                if not 1 <= len(cleaned) <= 16:
                    raise ValueError('昵称须为 1～16 个字')
                p['nickname'] = cleaned

            prefs_patch = {}
            if isinstance(cmd.get('preferences'), dict):
                prefs_patch.update(cmd['preferences'])
            for flat_key in ('instantSubmit', 'sound', 'volume', 'reducedMotion', 'highContrast'):
                if flat_key in cmd:
                    prefs_patch[flat_key] = cmd[flat_key]
            for pref_key, value in prefs_patch.items():
                if pref_key not in p['preferences']:
                    continue
                if pref_key == 'volume':
                    if not _finite_number(value) or not 0 <= value <= 1:
                        raise ValueError('音量须在 0 到 1 之间')
                    p['preferences']['volume'] = round(float(value), 3)
                else:
                    if not isinstance(value, bool):
                        raise ValueError('偏好开关须为布尔值')
                    p['preferences'][pref_key] = value

            story_patch = {}
            if isinstance(cmd.get('storyFlags'), dict):
                story_patch.update(cmd['storyFlags'])
            for flag in ('unlockAll', 'skipDialogue', 'endingSeen'):
                if flag in cmd:
                    story_patch[flag] = cmd[flag]
            for flag, value in story_patch.items():
                if flag in ('unlockAll', 'skipDialogue', 'endingSeen'):
                    if not isinstance(value, bool):
                        raise ValueError('剧情开关须为布尔值')
                    p['story'][flag] = value

            p, rev = self._save_profile(db, p, rev, now_ms, bump=True)
            self._put_receipt(db, 'duel:profile', key, digest)
            profile_view = self._public_profile(db, p, rev, now_ms, False)
        return {'profile': profile_view}

    def _duel_sync_wrong_study(self, cmd, now, now_ms):
        with self._duel_tx() as db:
            p, _, _ = self._load_profile(db, now_ms)
            entries = [
                entry for entry in sorted(
                    p['wrongBook'].values(), key=lambda item: item.get('lastAt', 0), reverse=True
                ) if not entry.get('mastered')
            ][:60]
            if not entries:
                raise ValueError('还没有未掌握的错题可以送去自习')
            items = [bank.clean_question(entry['q']) for entry in entries]
            uids = sorted(duel.question_uid(q) for q in items)
            hash6 = hashlib.sha256(''.join(uids).encode('utf-8')).hexdigest()[:6]
            name = f'错题复仇自习·{len(items)}题·{hash6}'
            total = sum(q['points'] for q in items)
            limit = min(total, max(1, round(total * 0.6)))
            goal = min(total, max(limit, round(total * 0.85)))
            project_id, reused = self._insert_study_project(db, name, items, limit, goal, now)
        return {'projectId': project_id, 'name': name, 'total': total, 'reused': reused}

    def _duel_study_pack(self, cmd, now, now_ms):
        pack = question_packs.get_pack(cmd.get('packId'))
        items = [bank.clean_question(q) for q in pack['questions']]
        total = sum(q['points'] for q in items)
        limit = min(total, max(1, round(total * 0.6)))
        goal = min(total, max(limit, round(total * 0.85)))
        name = f"自习·{pack['title']}"
        with self._duel_tx() as db:
            project_id, reused = self._insert_study_project(db, name, items, limit, goal, now)
        return {'projectId': project_id, 'name': name, 'total': total, 'reused': reused}

    @staticmethod
    def _insert_study_project(db, name, items, limit, goal, now):
        identity = fingerprint({'name': name, 'items': items})
        row = db.execute('SELECT id FROM projects WHERE fingerprint=?', (identity,)).fetchone()
        if row is not None:
            return row['id'], True
        state = new_project(name, copy.deepcopy(items), limit, goal)
        project_id = uuid.uuid4().hex
        db.execute(
            'INSERT INTO projects(id,name,fingerprint,revision,last_key,payload,updated) VALUES (?,?,?,?,?,?,?)',
            (project_id, state['name'], identity, 0, '', encode(state), int(now)),
        )
        return project_id, False

    def _duel_ai_explain(self, cmd, now_ms):
        cfg = cmd.get('aiConfig') if isinstance(cmd.get('aiConfig'), dict) else {}
        if not self.ai_semaphore.acquire(blocking=False):
            raise ValueError('AI 服务正忙，请稍后再试')
        try:
            with self._duel_ro() as db:
                row, s = self._load_battle_row(db, cmd.get('id'))
            round_no = cmd.get('round')
            if (
                s.get('phase') != 'feedback'
                or not isinstance(round_no, int)
                or isinstance(round_no, bool)
                or s.get('roundIndex') != round_no
            ):
                raise ValueError('只能在当前题的结算反馈阶段使用 AI 讲解')
            q = s['questions'][s['roundIndex']]
            player_answer = str((s.get('feedback') or {}).get('playerAnswer') or '')
            text = ai_bridge.explain_answer(
                cfg, q, player_answer, transport=self.ai_transport
            )
            return {'text': self._redact(text, cmd)[:1200]}
        except ValueError as error:
            raise ValueError(self._redact(error, cmd)) from None
        finally:
            self.ai_semaphore.release()

    def _duel_ai_test(self, cmd):
        cfg = cmd.get('aiConfig') if isinstance(cmd.get('aiConfig'), dict) else {}
        if not self.ai_semaphore.acquire(blocking=False):
            raise ValueError('AI 服务正忙，请稍后再试')
        try:
            result = ai_bridge.test_connection(cfg, transport=self.ai_transport)
            return dict(result, ok=True)
        except ValueError as error:
            raise ValueError(self._redact(error, cmd)) from None
        finally:
            self.ai_semaphore.release()

    def _find_question_snapshot(self, db, uid, battle_id=None):
        if battle_id:
            row = db.execute('SELECT payload FROM duel_battles WHERE id=?', (battle_id,)).fetchone()
            if row is not None:
                try:
                    for q in json.loads(row['payload']).get('questions') or []:
                        if duel.question_uid(q) == uid:
                            return q
                except (ValueError, TypeError):
                    pass
        profile_row = db.execute('SELECT payload FROM duel_profile WHERE id=1').fetchone()
        if profile_row is not None:
            try:
                raw = json.loads(profile_row['payload'])
                entry = (raw.get('wrongBook') or {}).get(uid)
                if isinstance(entry, dict) and isinstance(entry.get('q'), dict):
                    return entry['q']
            except (ValueError, TypeError, AttributeError):
                pass
        for row in db.execute('SELECT payload FROM duel_battles ORDER BY updated_ms DESC LIMIT 20'):
            try:
                for q in json.loads(row['payload']).get('questions') or []:
                    if duel.question_uid(q) == uid:
                        return q
            except (ValueError, TypeError):
                continue
        for q in question_packs.get_questions(None):
            if duel.question_uid(q) == uid:
                return q
        for row in db.execute('SELECT payload FROM projects').fetchall():
            try:
                for q in json.loads(row['payload']).get('items') or []:
                    if duel.question_uid(q) == uid:
                        return q
            except (ValueError, TypeError):
                continue
        return None

    def _duel_report(self, cmd, now_ms):
        uid = cmd.get('uid')
        if not isinstance(uid, str) or not 1 <= len(uid) <= 64:
            raise ValueError('题目编号格式不正确')
        raw_cat = cmd.get('category')
        category = REPORT_ALIASES.get(raw_cat, raw_cat)
        if category not in REPORT_CATEGORIES:
            raise ValueError('请选择有效的报错分类')
        detail = cmd.get('detail', '')
        if detail is None:
            detail = ''
        if not isinstance(detail, str) or len(detail) > 500:
            raise ValueError('报错补充说明不能超过 500 字')
        battle_id = cmd.get('battleId')
        if battle_id is not None and not isinstance(battle_id, str):
            raise ValueError('对局编号格式不正确')
        with self._duel_tx() as db:
            q = self._find_question_snapshot(db, uid, battle_id)
            if q is not None:
                stem = str(q.get('stem') or '').strip() or '（题干为空）'
                reference = duel.display_answer(q) or '（未提供参考答案）'
            else:
                stem = f'（未在本机题库匹配到原题；玩家补充：{detail.strip()[:60]}）'
                reference = '未在本机匹配到参考答案，请凭题号核对'
            cur = db.execute(
                'INSERT INTO question_reports(uid,category,detail,stem,reference,battle_id,created_ms) '
                'VALUES (?,?,?,?,?,?,?)',
                (uid, category, detail.strip(), stem[:2000], reference[:500], battle_id, int(now_ms)),
            )
            db.execute(
                'DELETE FROM question_reports WHERE id NOT IN ('
                'SELECT id FROM question_reports ORDER BY id DESC LIMIT 500)'
            )
            report_id = int(cur.lastrowid)
        return {'ok': True, 'id': report_id}

    def _duel_export(self, now_ms):
        with self._duel_tx() as db:
            p, _, _ = self._load_profile(db, now_ms)
            reports = [
                dict(row)
                for row in db.execute(
                    'SELECT id, uid, category, detail, stem, reference, battle_id, created_ms '
                    'FROM question_reports ORDER BY id DESC LIMIT 500'
                ).fetchall()
            ]
        clean_p = clean_profile(p, now_ms)
        clean_p['recovered'] = False
        return {
            'app': 'exam-duel',
            'version': 1,
            'exportedAtMs': int(now_ms),
            'profile': clean_p,
            'questionReports': reports,
        }

    def _duel_import(self, cmd, now_ms):
        payload = cmd.get('payload')
        version = payload.get('version') if isinstance(payload, dict) else None
        if (
            not isinstance(payload, dict)
            or payload.get('app') != 'exam-duel'
            or not isinstance(version, int)
            or isinstance(version, bool)
            or version != 1
        ):
            raise ValueError('存档文件格式不正确（需要 exam-duel v1 JSON）')
        if cmd.get('confirm') is not True:
            raise ValueError('请先确认存档导入预览')
        mode = cmd.get('mode', 'merge')
        if mode not in ('merge', 'replace'):
            raise ValueError('导入模式须为 merge 或 replace')
        raw_in = payload.get('profile')
        if not isinstance(raw_in, dict):
            raise ValueError('存档缺少个人档案字段')
        key = cmd.get('key') or uuid.uuid4().hex
        if not isinstance(key, str) or not 1 <= len(key) <= 120:
            raise ValueError('请求编号格式不正确')
        digest = self._digest(cmd, exclude=('key',))
        with self._duel_tx() as db:
            cur_p, rev, _ = self._load_profile(db, now_ms)
            receipt = self._receipt(db, 'duel:import', key)
            if receipt is not None:
                if receipt != digest:
                    raise Conflict('该请求编号已被使用')
                return {
                    'profile': self._public_profile(db, cur_p, rev, now_ms),
                    'summary': {'mode': mode, 'duplicate': True},
                }
            rev_in = cmd.get('rev')
            if not isinstance(rev_in, int) or isinstance(rev_in, bool) or rev_in != rev:
                raise Conflict('档案已更新，请重新预览后再导入')
            in_p = clean_profile(raw_in, now_ms)
            if mode == 'replace':
                merged = in_p
                summary = {'mode': 'replace', 'wrongCount': len(merged['wrongBook'])}
            else:
                merged = copy.deepcopy(cur_p)
                for uid, entry in in_p['wrongBook'].items():
                    old = merged['wrongBook'].get(uid)
                    if old is None or entry['lastAt'] > old['lastAt']:
                        merged['wrongBook'][uid] = entry
                for bid, stamp in in_p['badges'].items():
                    merged['badges'][bid] = stamp if bid not in merged['badges'] else min(merged['badges'][bid], stamp)
                for field in ('cleared', 'seen'):
                    merged['story'][field].update(in_p['story'][field])
                merged['story']['unlockedChapter'] = max(
                    merged['story']['unlockedChapter'], in_p['story']['unlockedChapter']
                )
                for flag in ('unlockAll', 'skipDialogue', 'endingSeen'):
                    merged['story'][flag] = bool(merged['story'][flag] or in_p['story'][flag])
                for field in merged['stats']:
                    merged['stats'][field] = int(merged['stats'].get(field, 0)) + int(in_p['stats'].get(field, 0))

                runs_by_id = {r['id']: r for r in merged['runs'] if r.get('id')}
                for r in in_p['runs']:
                    if r.get('id') and r['id'] not in runs_by_id:
                        runs_by_id[r['id']] = r
                merged['runs'] = sorted(runs_by_id.values(), key=lambda r: r['at'])[-20:]

                samples_map = {}
                for sample in list(merged['samples']) + list(in_p['samples']):
                    samples_map[(sample['uid'], sample['answer'], sample['atMs'])] = sample
                merged['samples'] = sorted(samples_map.values(), key=lambda s: s['atMs'])[-600:]

                events_map = {encode(event): event for event in list(merged['events']) + list(in_p['events'])}
                merged['events'] = list(events_map.values())[-400:]
                merged['nickname'] = cur_p['nickname']
                summary = {
                    'mode': 'merge',
                    'wrongCount': len(merged['wrongBook']),
                    'badgeCount': len(merged['badges']),
                }
            merged, rev = self._save_profile(db, merged, rev, now_ms, bump=True)
            self._put_receipt(db, 'duel:import', key, digest)
            profile_view = self._public_profile(db, merged, rev, now_ms)
        summary['profileRevision'] = rev
        return {'profile': profile_view, 'summary': summary}

    def _legacy_import(self, now):
        empty = {
            'sourceFound': False,
            'imported': 0,
            'reused': 0,
            'renamed': 0,
            'librariesImported': 0,
            'cardsMerged': 0,
            'skipped': 0,
        }
        if not self.legacy_path:
            return empty
        src = Path(self.legacy_path)
        if src.resolve() == Path(self.path).resolve():
            raise ValueError('不能将当前游戏数据库作为原助手库导入')
        if not src.is_file():
            return empty

        def read_copy():
            source_projects = []
            source_libraries = []
            with TemporaryDirectory(prefix='exam-duel-legacy-') as tmp:
                tmp_db = Path(tmp) / src.name
                shutil.copyfile(src, tmp_db)
                for suffix in ('-wal', '-shm'):
                    side = Path(str(src) + suffix)
                    if side.exists():
                        shutil.copyfile(side, Path(str(tmp_db) + suffix))
                con = sqlite3.connect(str(tmp_db), timeout=15)
                try:
                    con.execute('PRAGMA query_only=ON')
                    # 读取失败绝不能当作「空库同步成功」：非 SQLite 文件、缺 projects 表、
                    # 复制期间源库被写入导致副本撕裂，都必须让用户看到失败。
                    rows = con.execute('SELECT payload FROM projects ORDER BY rowid').fetchall()
                    source_projects = [row[0] for row in rows]
                    try:
                        source_libraries = [
                            tuple(row)
                            for row in con.execute('SELECT id, name, folder FROM libraries').fetchall()
                        ]
                    except sqlite3.Error:
                        source_libraries = []
                finally:
                    con.close()
            return source_projects, source_libraries

        try:
            source_projects, source_libraries = read_copy()
        except (sqlite3.Error, OSError):
            # 源库正在被原助手写入时副本可能撕裂，重试一次再判定失败。
            try:
                source_projects, source_libraries = read_copy()
            except (sqlite3.Error, OSError):
                raise ValueError('原助手数据库无法读取或格式不兼容，请确认原助手已关闭且文件完好') from None

        imported_qkeys = set()
        prepared = []
        skipped = 0
        for payload_text in source_projects:
            try:
                state = json.loads(payload_text)
                if not isinstance(state, dict) or not isinstance(state.get('items'), list) or not state['items']:
                    skipped += 1
                    continue
                cleaned_items = [bank.clean_question(q) for q in state['items']]
            except (ValueError, KeyError, TypeError):
                skipped += 1
                continue
            for cq in cleaned_items:
                imported_qkeys.add(question_key(cq))
            prepared.append((state, cleaned_items))

        imported = 0
        reused = 0
        renamed = 0
        libraries_imported = 0
        attempts_dropped = 0
        exams_dropped = 0
        with self._duel_tx() as db:
            existing_fps = set()
            used_names = set()
            for row in db.execute('SELECT name, fingerprint FROM projects').fetchall():
                existing_fps.add(row['fingerprint'])
                used_names.add(row['name'])

            for state, cleaned_items in prepared:
                base_name = str(state.get('name') or '同步试卷').strip()[:80] or '同步试卷'
                identity = fingerprint({'name': base_name, 'items': cleaned_items})
                if identity in existing_fps:
                    reused += 1
                    continue
                final_name = base_name
                if final_name in used_names:
                    suffix_name = None
                    for number in range(1, 1001):
                        candidate_name = (
                            base_name + '（同步）' if number == 1 else f'{base_name}（同步{number}）'
                        )
                        candidate_fp = fingerprint({'name': candidate_name, 'items': cleaned_items})
                        if candidate_fp in existing_fps:
                            suffix_name = None
                            identity = candidate_fp
                            reused += 1
                            break
                        if candidate_name not in used_names:
                            suffix_name = candidate_name
                            identity = candidate_fp
                            break
                    if suffix_name is None:
                        continue
                    final_name = suffix_name
                    renamed += 1
                new_state, dropped, exams_lost = _clean_imported_state(state, cleaned_items)
                attempts_dropped += dropped
                exams_dropped += exams_lost
                new_state['name'] = final_name
                new_id = uuid.uuid4().hex
                db.execute(
                    'INSERT INTO projects(id,name,fingerprint,revision,last_key,payload,updated) VALUES (?,?,?,?,?,?,?)',
                    (new_id, final_name, identity, 0, '', encode(new_state), int(now)),
                )
                existing_fps.add(identity)
                used_names.add(final_name)
                imported += 1

            existing_folders = {
                row['folder'] for row in db.execute('SELECT folder FROM libraries').fetchall()
            }
            existing_lib_ids = {
                row['id'] for row in db.execute('SELECT id FROM libraries').fetchall()
            }
            for lib_id, lib_name, folder in source_libraries:
                if not isinstance(folder, str) or not folder or folder in existing_folders:
                    continue
                folder_path = Path(folder)
                if not folder_path.is_dir():
                    continue
                clean_lib_id = lib_id if isinstance(lib_id, str) and lib_id not in existing_lib_ids else uuid.uuid4().hex
                db.execute(
                    'INSERT INTO libraries(id,name,folder) VALUES (?,?,?)',
                    (clean_lib_id, str(lib_name or folder_path.parent.name)[:80], folder),
                )
                existing_folders.add(folder)
                existing_lib_ids.add(clean_lib_id)
                libraries_imported += 1

        cards_merged = 0
        src_cards_path = src.with_suffix('.explanations.json')
        if src_cards_path.is_file() and imported_qkeys:
            try:
                src_cards = json.loads(src_cards_path.read_text(encoding='utf-8-sig'))
            except (OSError, ValueError):
                src_cards = {}
            if isinstance(src_cards, dict):
                target_cards = read_cards(Path(self.path))
                for key, card in src_cards.items():
                    if key in imported_qkeys and key not in target_cards and isinstance(card, dict):
                        target_cards[key] = card
                        cards_merged += 1
                if cards_merged:
                    target_path = Path(self.path).with_suffix('.explanations.json')
                    tmp_target = target_path.with_name(target_path.name + '.tmp-' + uuid.uuid4().hex)
                    try:
                        tmp_target.write_text(json.dumps(target_cards, ensure_ascii=False), encoding='utf-8')
                        os.replace(tmp_target, target_path)
                    finally:
                        tmp_target.unlink(missing_ok=True)

        return {
            'sourceFound': True,
            'imported': imported,
            'reused': reused,
            'renamed': renamed,
            'librariesImported': libraries_imported,
            'cardsMerged': cards_merged,
            'skipped': skipped,
            'attemptsDropped': attempts_dropped,
            'examsDropped': exams_dropped,
        }
