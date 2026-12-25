"""本机试卷解析、确定性判分和两套自编练习。"""

import csv
import io
import json
import math
import re
import unicodedata

FIELDS = ('type', 'topic', 'points', 'stem', 'options', 'answer', 'note', 'seconds', 'source', 'partial')
TIMES = {'单选': 40, '多选': 70, '判断': 25, '填空': 60, '简答': 180}
LABELS = 'ABCDEFGHIJ'


def number(value, minimum=0, maximum=1000000):
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError('请填写有效数字') from None
    if not math.isfinite(result) or not minimum <= result <= maximum:
        raise ValueError(f'数值须在 {minimum:g} 到 {maximum:g} 之间')
    return result


def normalize(value):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', value)).lower()


def choice(value, kind):
    value = normalize(value)
    if kind == '判断':
        if value in ('对', '正确', '√', '是', 'true', 'a', '✓'):
            return '对'
        if value in ('错', '错误', '×', '否', 'false', 'b', 'x'):
            return '错'
        return value
    return ''.join(sorted(re.sub(r'[,、;，]', '', value).upper()))


def checked_choice(value, kind, count):
    key = choice(value, kind)
    if kind == '判断':
        if key not in ('对', '错'):
            raise ValueError('判断题答案请用对或错')
    elif (
        not key
        or set(key) - set(LABELS[:count])
        or len(set(key)) != len(key)
        or (kind == '单选' and len(key) != 1)
    ):
        raise ValueError('答案与可选字母不匹配')
    return key


def clean_question(row):
    if not isinstance(row, dict):
        raise ValueError('每题应为一个对象')
    q = {key: '' if row.get(key) is None else str(row[key]).strip() for key in FIELDS}
    kind = q['type'].removesuffix('题').replace('单项选择', '单选').replace('多项选择', '多选')
    if kind not in TIMES or not q['stem']:
        raise ValueError('请核对题型和题干')
    q['type'] = kind
    q['topic'] = q['topic'] or '未分类'
    q['points'] = number(q['points'] or 1, 0.01, 10000)
    q['seconds'] = int(number(q['seconds'] or TIMES[kind], 1, 86400))
    q['partial'] = number(q['partial'] or 0, 0, q['points'])
    options = row.get('options', [])
    if isinstance(options, str):
        options = options.split('/') if options else []
    if not isinstance(options, list):
        raise ValueError('选项须为列表或用 / 分隔')
    q['options'] = [str(option).strip() for option in options]
    if kind in ('单选', '多选'):
        n = len(options)
        if not 2 <= n <= len(LABELS) or not all(q['options']):
            raise ValueError('选择题需要 2 到 10 个非空选项')
    elif kind == '判断':
        q['options'] = ['对', '错']
    else:
        q['options'] = []
    if q['options'] and q['answer']:
        q['answer'] = checked_choice(q['answer'], kind, len(q['options']))
    q['rubric'] = []
    if row.get('rubric'):
        if kind != '简答' or not isinstance(row['rubric'], list):
            raise ValueError('请核对简答题评分细则')
        for step in row['rubric']:
            if (
                not isinstance(step, dict)
                or not step.get('label')
                or not isinstance(step.get('accept'), list)
                or not step['accept']
                or not all(isinstance(x, str) and x.strip() for x in step['accept'])
            ):
                raise ValueError('每个得分点须有名称和可核对的证据')
            q['rubric'].append(
                dict(
                    label=str(step['label']),
                    points=number(step.get('points'), 0.01),
                    accept=step['accept'],
                    key=bool(step.get('key')),
                )
            )
        if not math.isclose(sum(x['points'] for x in q['rubric']), q['points']):
            raise ValueError('得分点之和应与题目分值一致')
    return q


def parse_paper(text):
    text = text.lstrip('\ufeff \t\r\n').rstrip('\r\n ')
    if text.startswith(('[', '{')):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as error:
            raise ValueError(f'JSON 第 {error.lineno} 行格式错误') from None
        if isinstance(data, dict):
            data = data.get('items')
        if not isinstance(data, list):
            raise ValueError('请粘贴题目数组')
        rows = enumerate(data, 1)
    else:
        first = text.splitlines()[0] if text else ''
        match = re.search(r'[\t|,]', first)
        delimiter = match[0] if match else '|'
        rows = enumerate(csv.reader(io.StringIO(text), delimiter=delimiter), 1)
    questions = []
    for line, row in rows:
        try:
            if isinstance(row, list):
                if not row or row[0].strip() in ('题型', 'type'):
                    continue
                if not 6 <= len(row) <= len(FIELDS):
                    raise ValueError('每题需要 6 至 10 列，请检查分隔符')
                row = dict(zip(FIELDS, row))
            questions.append(clean_question(row))
        except ValueError as error:
            raise ValueError(f'第 {line} 行 · {error}') from None
    if not 1 <= len(questions) <= 5000:
        raise ValueError('每卷可导入 1 到 5000 道题')
    return questions


def expression(text):
    # 分步输入的换行是算式边界，不能把上一步的结果与下一步的第一个数拼在一起。
    value = normalize(text.replace('\n', '。')).translate(str.maketrans('×÷−', '*/-'))
    return re.sub(r'(?<=\d),(?=\d{3}(?!\d))', '', value)


def rubric_grade(steps, answer):
    response = expression(answer)
    hits = []
    for step in steps:
        proof = ''
        for sample in step['accept']:
            token = re.escape(expression(sample))
            # 限制算式边界，避免把负数、长数、百分数或未算完的式子截成正确证据。
            if re.search(r'(?<![\d.+*/-])' + token + r'(?![\d+*/=%-]|\.\d)', response):
                proof = sample
                break
        hits.append(proof)
    if any(hits):
        if re.search(r'不是|不应|并非|不等于|错误|不对|有误|≠|作废|改为', response):
            return None, []
        if (
            any(proof.endswith('件') for proof in hits)
            and len(set(re.findall(r'\d+(?:\.\d+)?件', response))) > 1
        ):
            return None, []
    return round(sum(step['points'] for step, proof in zip(steps, hits) if proof), 8), hits


def grade(q, answer):
    """返回分数和逐条证据。待复核为 None，留白按未作答处理。"""
    if not q['answer'] and not q['rubric']:
        return None, []
    if not answer.strip():
        return 0, []
    if q['rubric']:
        return rubric_grade(q['rubric'], answer)
    key = q['answer']
    kind = q['type']
    if kind == '简答' and normalize(answer) != normalize(key):
        return None, []
    if kind in ('单选', '多选', '判断'):
        value = choice(answer, kind)
        if kind == '多选' and value and len(set(value)) == len(value) and set(value) < set(key):
            return q['partial'], []
        correct = value == key
    else:
        correct = normalize(answer) in {normalize(a) for a in key.split('~')}
    return q['points'] if correct else 0, []


UNIT = """单选|单据复核|10|本卷约定，双签完成后才能归档。附件齐全，经办人已签字，复核栏空白，应当怎么做？|先归档，下月补签/退回复核，双签后归档/由经办人代签/直接作废|B|分清材料完整和复核完成。圈出“双签”这个必要条件。|40
多选|材料移交|10|演练清单要求交接时登记编号、日期和接收人。哪些属于明确要求？|编号/经办人的工龄/接收人/日期|ACD|每看一个选项，就在要求中找一次对应。少选且无错项给 4 分。|65|自编规则|4
判断|归档时限|5|本卷约定工作日不含周末。周五收到资料后，紧接着的周六应计入工作日。||错|注意限定词“工作日”。|25
填空|材料移交|5|自编流程为登记、复核、归档。登记之后的环节是？||复核|按动作顺序回忆三个环节。|30
简答|单据复核|15|登记单缺少复核人签字，要求先补签再归档。请写出先后两个动作。||退回复核人补签，确认双签后归档。|分开写明由谁处理、什么条件下可以归档。|110
单选|归档时限|10|制度示例要求次日开始计时，连续计算 3 个自然日。周二收件，截止日是？|周三/周四/周五/下周一|C|先确定起算日，再数周三、周四、周五。|55
多选|单据复核|10|按演练规则，复核人要独立核对日期和编号，发现缺漏应退回。哪些行为符合要求？|独立核对编号/略过日期/退回补齐漏项/替经办人签字|AC|把核对对象与处理方式分别判断。|65
判断|材料移交|5|本卷要求交接双方签收。只有移交人签字就已经满足要求。||错|把“双方”转换为两个必须满足的条件。|25
填空|归档时限|10|按自编流程，周三交件，次日起算 2 个自然日。最后一天为星期几？||五~周五~星期五|起算日为周四。|40
单选|材料移交|10|交接演练要求先登记、再验收、最后入库。登记已经完成，下一步做什么？|验收/入库/删除登记/销毁凭证|A|顺序题只看当前已完成和下一个动作。|35
判断|单据复核|5|流程要求两个不同岗位独立签字。一人签两个名字能符合要求。||错|比较岗位独立与签字数量的区别。|25
填空|材料移交|5|演练规定接收人应填写“签收日期”。这项信息的全称是什么？||签收日期|名词填空留意全称。|30"""


def calculation(price, cost, fixed, profit):
    margin = price - cost
    total = fixed + profit
    units = total // margin
    verify = f'{units}×{margin}−{fixed}={profit}'
    first = f'{price}−{cost}={margin}'
    second = f'{fixed}+{profit}={total}'
    relation = f'{total}÷{margin}={units}'
    equation = f'({price}−{cost})×q−{fixed}={profit}'
    steps = [
        ('每件贡献', [first, equation]),
        ('合并固定成本与目标利润', [second, equation]),
        ('写出销量关系式', [relation, equation]),
        ('结果及单位', [f'{units}件']),
        ('代回验证', [verify]),
    ]
    return clean_question(
        dict(
            type='简答',
            topic='目标利润与销量',
            points=10,
            seconds=600,
            stem=f'每件售价 {price} 元，单位变动成本 {cost} 元，每月固定成本 {fixed:,} 元。'
            f'为使月利润达到 {profit:,} 元，至少需卖出多少件？写出关系式并代回验证。',
            answer=f'{first}。{second}。{relation} 件。{verify} 元。',
            note='可以用单位贡献法或等价方程。写清关系式、单位和代回验算。示例按可核对的算式给分，其他等价写法请逐项复核。',
            source='自编计算练习',
            rubric=[
                dict(label=label, points=2, accept=values, key=i in (2, 4))
                for i, (label, values) in enumerate(steps)
            ],
        )
    )


def examples(name):
    if name == 'unit':
        questions = parse_paper(UNIT)
        for q in questions:
            q['source'] = '自编单位业务演练，规则仅适用于此卷'
        return questions
    if name == 'math':
        return [calculation(60, 40, 20000, 4000), calculation(80, 50, 36000, 9000)]
    raise ValueError('未知样卷')
