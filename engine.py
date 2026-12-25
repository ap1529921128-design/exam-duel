"""单卷训练与独立测验。时间均由调用者提供，便于复验跨日行为。"""

from datetime import datetime
from math import ceil

from bank import checked_choice, choice, grade, number

HOUR = 3600
DAY = 24 * HOUR
MODES = ('快练', '续卷', '专项', '独立', '拆题', '模考')
CONFIDENCE = ('很确定', '没把握', '纯蒙的', '完全不会', '未填')
TACTICS = {
    '多选漏项': '先看少选分规则，再将每个选项逐一对应到题干条件，最后回扫未选项。',
    '多选错项': '逐项找支持依据，先删掉把“可以”改成“必须”的选项。',
    '遗漏条件': '先圈时间、对象和例外，再回看题目问的是正确项还是错误项。',
    '计算失误': '先列式再代数字，统一单位，最后把结果代回题目。',
    '步骤缺失': '先写能够单独得分的关系式或动作，再补条件、结果和复核。',
    '时间不足': '先写有把握的得分步骤。超出预算就标记，完成短题后回来。',
    '判断偏差': '先说出你确信的那条规则，再逐字核对题目改变了哪个条件。',
    '拿不准': '先遮住选项，复述依据，再换一种问法验证。',
    '记忆缺口': '先写最有把握的一句，再对照依据补足顺序、名称或例外。',
    '待独立验证': '合上提示，重新完成一道整题，按卷面要求写出得分步骤。',
}


def new_project(name, items, limit, goal, exam='', done=0):
    state = dict(
        items=items,
        attempts=[],
        run=None,
        exams=[],
        actual=None,
        last_round=[],
        exposure={},
        scope=list(dict.fromkeys(q['topic'] for q in items)),
        done=number(done, 0, len(items)),
    )
    if not state['done'].is_integer():
        raise ValueError('已完成题数须为整数')
    state['done'] = int(state['done'])
    configure(state, dict(name=name, limit=limit, goal=goal, exam=exam))
    return state


def import_responses(s, text, now):
    seen = set()
    for line, raw in enumerate(text.splitlines(), 1):
        if not raw.strip():
            continue
        columns = [value.strip() for value in raw.split('|')]
        try:
            if len(columns) not in (2, 3) or not columns[0].isdecimal():
                raise ValueError('请按“题号|原答|把握”填写')
            i = int(columns[0]) - 1
            if not 0 <= i < len(s['items']) or i in seen:
                raise ValueError('题号重复或超出卷面范围')
            seen.add(i)
            q = s['items'][i]
            value = columns[1]
            confidence = columns[2] if len(columns) == 3 and columns[2] else '未填'
            if confidence not in (*CONFIDENCE, '已看解析'):
                raise ValueError('请检查把握程度')
            if not value and confidence != '完全不会':
                raise ValueError('请填写当时的回答，未答可标为完全不会')
            if confidence == '完全不会' and value:
                raise ValueError('完全不会时请将原答留空')
            if value and q['options']:
                value = checked_choice(value, q['type'], len(q['options']))
            assisted = confidence == '已看解析'
            response = dict(answer=value, confidence='未填' if assisted else confidence)
            add_attempt(s, i, response, '已看解析' if assisted else '原卷录入', now)
        except ValueError as error:
            raise ValueError(f'已有作答第 {line} 行 · {error}') from None


def configure(s, data):
    name = str(data.get('name', s.get('name', ''))).strip()
    if not name or len(name) > 100:
        raise ValueError('请填写 1 到 100 个字的考试名称')
    exam = str(data.get('exam', s.get('exam', '')))
    if exam:
        try:
            datetime.strptime(exam, '%Y-%m-%dT%H:%M')
        except ValueError:
            raise ValueError('请核对本地开考时刻') from None
    total = sum(q['points'] for q in s['items'])
    limit = number(data.get('limit', s.get('limit')), 0.01, total)
    goal = number(data.get('goal', s.get('goal')), limit, total)
    topics = data.get('scope', s['scope'])
    allowed = {q['topic'] for q in s['items']}
    if not isinstance(topics, list) or not topics or any(t not in allowed for t in topics):
        raise ValueError('请至少选择一个卷内考点')
    s.update(name=name, exam=exam, limit=limit, goal=goal, scope=topics)


def in_scope(s):
    topics = set(s['scope'])
    return [i for i, q in enumerate(s['items']) if q['topic'] in topics]


def tag(q, record):
    if record['score'] is None:
        return '待复核'
    if record['score'] == q['points']:
        if record['confidence'] in ('没把握', '纯蒙的'):
            return '拿不准'
        return ''
    if not record['answer']:
        return '时间不足' if record['timeout'] else '记忆缺口'
    if q['type'] == '多选':
        value = set(choice(record['answer'], '多选'))
        return '多选漏项' if value < set(q['answer']) else '多选错项'
    if q['type'] == '简答':
        return '步骤缺失'
    if record['confidence'] == '很确定':
        return '判断偏差'
    return '遗漏条件'


def verified(q, attempt):
    if (
        not attempt
        or not attempt['valid']
        or attempt['score'] is None
        or attempt['mode'] not in ('独立', '模考')
        or attempt['confidence'] in ('纯蒙的', '完全不会')
        or attempt['score'] < 0.8 * q['points']
    ):
        return False
    if q['type'] != '简答':
        return attempt['score'] == q['points']
    if attempt['changes'] and attempt['score'] == q['points']:
        return True
    return all(
        not step['key'] or (idx < len(attempt['hits']) and attempt['hits'][idx])
        for idx, step in enumerate(q['rubric'])
    )


def evidence(s):
    """短时订正不能抹去首答。遗漏和提示都不会制造独立得分。"""
    histories = [[] for _ in s['items']]
    for record in s['attempts']:
        histories[record['id']].append(record)
    return histories


def exam_time(s):
    return int(datetime.fromisoformat(s['exam']).timestamp()) if s['exam'] else None


def item_state(q, history, exam):
    independent = [a for a in history if a['valid'] and a['score'] is not None]
    last = independent[-1] if independent else None
    recent = history[-1] if history else None
    pending = recent and recent['score'] is None and not recent['skip']
    cause = last['cause'] if last else ''
    if pending:
        cause = '待复核'
    elif not last and recent:
        cause = '待独立验证'
    if not recent or pending:
        due = 0
    elif recent['skip'] and 'revealed_at' in recent:
        due = recent['revealed_at'] + 6 * HOUR
    elif not last or cause:
        ready_for_retest = cause in ('拿不准', '待独立验证') or recent['correction']
        due = recent['at'] + (6 * HOUR if ready_for_retest and not recent['skip'] else 10 * 60)
    else:
        streak = 0
        for attempt in reversed(independent):
            if attempt['cause']:
                break
            streak += 1
        due = last['at'] + (1, 3, 7, 14, 30)[min(streak - 1, 4)] * DAY
    if exam and due and due + q['seconds'] >= exam:
        # 将下一轮提前到考前的可用时段。过近的已答对题留给自选复习。
        start = recent['at']
        margin = max(q['seconds'] + 1, min(6 * HOUR, (exam - start) // 4))
        earliest = start + (10 * 60 if cause else 6 * HOUR)
        due = exam - margin if exam - margin >= earliest else 0
    return independent, last, cause, due


def missed_count(q, attempts):
    misses = 0
    for attempt in reversed(attempts):
        if attempt['score'] == q['points']:
            break
        misses += 1
    return misses


def report(s, now):
    histories = evidence(s)
    exam = exam_time(s)
    groups = {}
    weak = []
    verified_count = corrected = first_correct = first_n = due_count = 0
    regained = 0
    verified_ids = []
    upcoming = []
    for i in in_scope(s):
        q = s['items'][i]
        attempts, last, cause, due = item_state(q, histories[i], exam)
        g = groups.setdefault(q['type'], dict(total=0, measured=0, earned=0, pending=0))
        g['total'] += q['points']
        if cause == '待复核' and not last:
            g['pending'] += q['points']
        corrected += sum(a['correction'] and a['score'] == q['points'] for a in histories[i])
        if last:
            g['measured'] += q['points']
            g['earned'] += last['score']
            first_n += 1
            first_correct += attempts[0]['score'] == q['points']
            regained += last['score'] - attempts[0]['score']
            if verified(q, last) and cause != '待复核':
                verified_count += 1
                verified_ids.append(i)
        if due and due <= now:
            due_count += 1
        elif due:
            upcoming.append(due)
        if cause:
            lost = q['points'] - last['score'] if last else 0
            weak.append(
                dict(
                    id=i,
                    lost=lost,
                    cause=cause,
                    due=due,
                    misses=missed_count(q, attempts),
                    independent_at=exposures(s).get(str(i), 0) + 6 * HOUR,
                    tip=TACTICS.get(cause, '对照原文或评分细则，补录分数和依据。'),
                )
            )
    low = unknown = earned = total = 0
    for data in groups.values():
        if data['measured']:
            low += (data['total'] - data['pending']) * data['earned'] / data['measured']
            unknown += data['pending']
        else:
            unknown += data['total']
        earned += data['earned']
        total += data['total']
    full = len(in_scope(s)) == len(s['items'])
    return dict(
        low=round(low, 2),
        high=round(low + unknown, 2),
        total=total,
        full=full,
        earned=earned,
        groups=groups,
        first_n=first_n,
        first_correct=first_correct,
        verified=verified_count,
        verified_ids=verified_ids,
        due=due_count,
        next_due=min(upcoming, default=None),
        corrected=corrected,
        regained=round(regained, 2),
        weak=weak,
        gap=round(max(0, s['goal'] - low), 2) if full and not unknown else None,
        passed=s['actual'] >= s['limit'] if s['actual'] is not None else None,
    )


def recommend(s, now, seconds=None, cause='', exclude=()):
    """在剩余时间中按每秒可能争取的分值排序，权重仅用于排程。"""
    histories = evidence(s)
    exam = exam_time(s)
    if exam and now >= exam:
        return []
    pool = []
    for i in in_scope(s):
        q = s['items'][i]
        if i in exclude or (seconds is not None and q['seconds'] > seconds):
            continue
        attempts, last, reason, due = item_state(q, histories[i], exam)
        if reason == '待复核' or (cause and cause != reason):
            continue
        if not histories[i]:
            value = q['points'] * 0.5
        elif reason:
            if (not due or due > now) and not cause:
                continue
            loss = q['points'] - last['score'] if last else 0
            value = loss if loss > 0 else q['points'] * 0.4
            if missed_count(q, attempts) >= 2:
                value *= 1.25
            if reason == '判断偏差':
                value *= 1.2
        elif due and now >= due:
            value = q['points'] * 0.25
        else:
            continue
        pool.append((value / q['seconds'], i))
    return [i for _, i in sorted(pool, key=lambda pair: (-pair[0], pair[1]))]


def plan(s, now, budget, cause='', excluded=(), count=3):
    ids = []
    for i in recommend(s, now, budget, cause, excluded):
        cost = s['items'][i]['seconds']
        if cost <= budget:
            ids.append(i)
            budget -= cost
        if len(ids) == count:
            break
    return ids


def step_seconds(q):
    return ceil(q['seconds'] / len(q['rubric'])) if q['rubric'] else q['seconds']


def focused_step(s, candidates, budget):
    """整题放不下时，只练一个有独立分值的步骤。"""
    histories = evidence(s)
    for i in candidates:
        q = s['items'][i]
        if not q['rubric'] or step_seconds(q) > budget:
            continue
        completed = set()
        for attempt in histories[i]:
            if attempt['skip']:
                continue
            step = attempt.get('step')
            if step is None:
                completed = {n for n, hit in enumerate(attempt['hits']) if hit}
            elif attempt['score'] == q['rubric'][step]['points']:
                completed.add(step)
            else:
                completed.discard(step)
        for n in range(len(q['rubric'])):
            if n not in completed:
                return i, n
    return None


def scored_question(q, step):
    if step is None:
        return q
    part = q['rubric'][step]
    return {**q, 'points': part['points'], 'answer': part['accept'][0], 'rubric': [part]}


def exposures(s):
    if 'exposure' not in s:
        s['exposure'] = {}
        for a in s['attempts']:
            if solution_visible(a):
                key = str(a['id'])
                seen = a.get('revealed_at', a['at'])
                s['exposure'][key] = max(seen, s['exposure'].get(key, 0))
    return s['exposure']


def review_attempt(s, index):
    if s['run'] and s['run']['mode'] == '模考':
        raise ValueError('请先交卷再查看讲解')
    if type(index) is not int or not 0 <= index < len(s['attempts']):
        raise ValueError('请选择已提交的作答')
    return s['attempts'][index]


def solution_visible(attempt):
    return not attempt['skip'] or 'revealed_at' in attempt


def remaining_questions(s):
    done = {a['id'] for a in s['attempts'] if not a['skip'] and a['mode'] != '拆题'}
    return [i for i in in_scope(s) if i >= s['done'] and i not in done]


def start(s, cmd, now):
    if s['run']:
        raise ValueError('请先结束当前轮次')
    mode = cmd['mode']
    if mode not in MODES:
        raise ValueError('请选择训练方式')
    ids = in_scope(s)
    budget = int(number(cmd.get('seconds', 3600), 1, DAY))
    if s['exam']:
        left = exam_time(s) - now
        if left <= 0:
            raise ValueError('已到开考时刻，请回填成绩或调整考期')
        budget = min(left, budget)
    cause = cmd.get('cause', '')
    step = None
    if mode == '续卷':
        ids = remaining_questions(s)[:3]
    elif mode in ('拆题', '独立'):
        pick = cmd.get('pick')
        if not isinstance(pick, int) or pick not in ids:
            raise ValueError('该题在当前范围外')
        ids = [pick]
    elif mode == '专项' and not cause:
        losses = {w['id'] for w in report(s, now)['weak'] if w['cause'] != '待复核'}
        ids = [i for i in recommend(s, now, budget) if i in losses][:3]
    elif mode in ('快练', '专项'):
        ids = plan(s, now, budget, cause)
    if not ids and mode in ('快练', '专项'):
        candidates = recommend(s, now, cause=cause)
        if mode == '专项' and not cause:
            candidates = [i for i in candidates if i in losses]
        focus = focused_step(s, candidates, budget)
        if focus:
            i, step = focus
            mode, ids = '拆题', [i]
        elif candidates:
            shortest = min(
                step_seconds(s['items'][i])
                if step_seconds(s['items'][i]) > budget
                else s['items'][i]['seconds']
                for i in candidates
            )
            raise ValueError(f'最短练习需要 {shortest} 秒，请增加本轮时间或调整考点范围')
    if not ids:
        raise ValueError('暂无合适的题，请查看考点范围、可用时间或按原卷选题')
    if mode == '拆题':
        exposures(s)[str(ids[0])] = now
    open_round(s, mode, ids, now, budget, cause, step)


def open_round(s, mode, ids, now, budget, cause='', step=None):
    s['run'] = dict(
        mode=mode,
        ids=ids,
        pos=0,
        started=now,
        draft='',
        feedback=None,
        deadline=now + budget if mode == '模考' else None,
        answers=[],
        cause=cause,
        budget=budget,
        opened=now,
        step=step,
    )
    s['last_round'] = []


def retry_question(s, attempt, now):
    if not solution_visible(attempt):
        raise ValueError('请先查看答案与讲解')
    i = attempt['id']
    run = s['run']
    if run and run['feedback'] == attempt['index']:
        # 原题原位订正，下一题仍按原轮次推进。
        run.update(feedback=None, draft='', opened=now)
    else:
        if i not in in_scope(s):
            raise ValueError('该题在当前范围外')
        if s['exam'] and now >= exam_time(s):
            raise ValueError('已到开考时刻，请回填成绩或调整考期')
        if 'paused' in s:
            raise ValueError('请先完成当前订正，返回原轮次')
        if run:
            s['paused'] = dict(run=run, last_round=s['last_round'], at=now)
        step = attempt.get('step')
        mode = '拆题' if step is not None else '订正'
        open_round(s, mode, [i], now, s['items'][i]['seconds'], step=step)
    s['run']['retry_of'] = attempt['index']
    exposures(s)[str(i)] = now


def add_attempt(s, i, response, mode, now):
    run = s['run'] or {}
    step = run.get('step')
    q = scored_question(s['items'][i], step)
    exposure = exposures(s)
    previous = exposure.get(str(i))
    skip = response.get('skip', False)
    assisted = mode in ('拆题', '已看解析')
    recent = previous is not None and now - previous < 6 * HOUR
    correction = not skip and ('retry_of' in run or (recent and not assisted))
    if not skip:
        exposure[str(i)] = now
    value = response['answer']
    score, hits = (None, []) if skip else grade(q, value)
    record = dict(
        id=i,
        mode=mode,
        at=now,
        answer=value,
        confidence=response['confidence'],
        original=score,
        score=score,
        hits=hits,
        skip=skip,
        valid=not (skip or correction or assisted),
        correction=correction,
        step=step,
        timeout=response.get('timeout', False),
        changes=[],
        seconds=response.get('seconds', 0),
    )
    record['cause'] = '待独立验证' if skip else tag(q, record)
    if 'retry_of' in run:
        record['retry_of'] = run['retry_of']
    record['index'] = len(s['attempts'])
    s['attempts'].append(record)
    s['last_round'].append(record['index'])
    return record['index']


def finish_exam(s, now, timed_out=False):
    run = s['run']
    pending = run['answers']
    for pos, i in enumerate(run['ids']):
        if pos < len(pending):
            response = pending[pos]
        else:
            response = dict(
                answer=run['draft'] if pos == run['pos'] else '', confidence='未填', timeout=timed_out
            )
        add_attempt(s, i, response, '模考', now)
    s['exams'].append(dict(at=now, indices=s['last_round'][:], timeout=timed_out))
    s['run'] = None


def advance(s, now):
    run = s['run']
    run.pop('retry_of', None)
    run.update(pos=run['pos'] + 1, draft='', feedback=None, opened=now)
    if run['mode'] == '快练':
        used = run['ids'][: run['pos']]
        elapsed = max(now - run['started'], sum(s['items'][i]['seconds'] for i in used))
        tail = (
            plan(s, now, run['budget'] - elapsed, excluded=used, count=3 - len(used))
            if len(used) < 3
            else []
        )
        run['ids'] = used + tail
    if run['pos'] >= len(run['ids']):
        s['run'] = None


def submit(s, cmd, now):
    run = s['run']
    mode = run['mode']
    i = run['ids'][run['pos']]
    skip = cmd['action'] == 'skip'
    confidence = cmd.get('confidence', '未填')
    if confidence not in CONFIDENCE:
        raise ValueError('请选择作答把握')
    answer = str(cmd.get('answer', run['draft'])).strip()
    if confidence == '完全不会' or skip:
        answer = ''
    elif not answer and confidence not in ('没把握', '纯蒙的'):
        raise ValueError('请先作答，或选择“没把握”“纯蒙的”留空提交')
    elif len(answer) > 30000:
        raise ValueError('答案请控制在 30000 字以内')
    elif answer and s['items'][i]['options']:
        q = s['items'][i]
        answer = checked_choice(answer, q['type'], len(q['options']))
    response = dict(answer=answer, confidence=confidence, skip=skip, seconds=max(0, now - run['opened']))
    if mode == '模考':
        response['skip'] = False
        run['answers'].append(response)
        if run['pos'] + 1 == len(run['ids']):
            finish_exam(s, now)
        else:
            advance(s, now)
        return
    run['feedback'] = add_attempt(s, i, response, mode, now)
    run['draft'] = ''


def apply(s, cmd, now):
    op = cmd['action']
    run = s['run']
    if run and run['deadline'] and now >= run['deadline']:
        finish_exam(s, now, True)
        return
    if op == 'load':
        return
    if op == 'start':
        start(s, cmd, now)
        return
    if op in ('reveal', 'retry'):
        attempt = review_attempt(s, cmd.get('index'))
        if op == 'reveal':
            exposures(s)[str(attempt['id'])] = now
            if attempt['skip']:
                attempt['revealed_at'] = now
        else:
            retry_question(s, attempt, now)
        return
    if op == 'result':
        s['actual'] = number(cmd['score'], 0, sum(q['points'] for q in s['items']))
        return
    if op in ('regrade', 'retag'):
        index = int(number(cmd['index'], 0, len(s['attempts']) - 1))
        a = s['attempts'][index]
        if a['skip']:
            raise ValueError('跳过的题没有答卷')
        if op == 'retag':
            if cmd['cause'] not in TACTICS or not a['cause'] or a['score'] is None:
                raise ValueError('请选择有效错因')
            a['cause'] = cmd['cause']
            return
        q = scored_question(s['items'][a['id']], a.get('step'))
        reason = str(cmd['reason']).strip()
        if not reason:
            raise ValueError('请说明评分依据')
        score = number(cmd['score'], 0, q['points'])
        a['changes'].append(dict(at=now, old=a['score'], score=score, reason=reason))
        a['score'] = score
        a['cause'] = tag(q, a)
        return
    if op == 'config' and not run:
        configure(s, cmd)
        return
    if not run:
        raise ValueError('请先开始一轮训练')
    if op == 'end':
        if run['mode'] == '模考':
            finish_exam(s, now)
        else:
            s['run'] = None
    elif op == 'next' and run['feedback'] is not None:
        advance(s, now)
    elif op == 'draft' and run['feedback'] is None:
        run['draft'] = str(cmd['answer'])[:30000]
    elif op in ('submit', 'skip') and run['feedback'] is None:
        submit(s, cmd, now)
    else:
        raise ValueError('当前作答已变更，请重新载入')
    if not s['run'] and 'paused' in s:
        paused = s.pop('paused')
        elapsed = max(0, now - paused['at'])
        s['run'] = paused['run']
        s['run']['opened'] += elapsed
        s['run']['started'] += elapsed
        s['last_round'] = paused['last_round']
