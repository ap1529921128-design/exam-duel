"""内置题库、章节剧情与杂乱主题归并（纯内存、返回深拷贝）。"""

import copy
import hashlib
import json
import random
import re

import bank


_LABELS = 'ABCD'
_ACC_SOURCE = '会计与财管基础自编题（非真题）'
_SPEED_SOURCE = '速算与逻辑自编题'
_GEO_SOURCE = '公开地理常识核对（自编题）'
_FLAG_SOURCE = '公开国旗几何规范原创绘制（常识核对）'
_SCI_SOURCE = '科学公开常识自编题'
_HIS_SOURCE = '历史公开常识自编题'
_SPO_SOURCE = '体育公开常识自编题'

_FORBIDDEN_TOKENS = (
    '大阪', '春日步', '阿滋漫画', 'Red and Blue', '30%', 'Xin8a', 'bilibili',
    '闭眼复盘十分钟错题', '玻璃发生镜面反射',
)


def _make_letter_sequence():
    rng = random.Random(20261225)
    seq = []
    for _ in range(120):
        block = list('ABCD')
        rng.shuffle(block)
        seq.extend(block)
    return seq


_LETTER_SEQUENCE = _make_letter_sequence()
_LETTER_INDEX = 0

_PACK_META = [
    {
        'id': 'accounting_finance',
        'title': '会计与财管基础',
        'subtitle': '等式借贷、折旧本量利与比率计算',
        'scopeLabel': '会计等式 · 财管计算',
        'icon': '🧮',
        'tags': ['会计基础', '本量利', '财务比率'],
    },
    {
        'id': 'speed_logic',
        'title': '速算与审题逻辑',
        'subtitle': '百分比、单位换算与条件排除',
        'scopeLabel': '速算技巧 · 逻辑推理',
        'icon': '⚡',
        'tags': ['速算', '数列', '逻辑排除'],
    },
    {
        'id': 'world_capital',
        'title': '首都与环球地理',
        'subtitle': '易混首都纠偏与山河大洲常识',
        'scopeLabel': '首都地理 · 世界概览',
        'icon': '🌍',
        'tags': ['世界首都', '地理常识', '热门考点'],
    },
    {
        'id': 'world_flag',
        'title': '旗帜速认',
        'subtitle': '二十四面原创矢量旗限时辨认',
        'scopeLabel': '国旗识别 · 本地图鉴',
        'icon': '🚩',
        'tags': ['国旗图鉴', '视觉速认', '相似旗辨析'],
    },
    {
        'id': 'world_trivia',
        'title': '科学·历史·体育通识',
        'subtitle': '课间换脑百科，科学历史体育各八题',
        'scopeLabel': '通识百科 · 稳定常识',
        'icon': '🏅',
        'tags': ['科学常识', '中外历史', '体育规则'],
    },
]


def flag_code(country):
    return hashlib.sha256(f'exam-duel-flag:{country}'.encode('utf-8')).hexdigest()[:12]


def question_uid(q):
    payload = json.dumps(
        [q['type'], q['stem'], list(q['options']), q['answer'], q['source']],
        ensure_ascii=False,
    ).encode('utf-8')
    return hashlib.sha256(payload).hexdigest()[:24]


class _Builder:
    def __init__(self):
        self.questions = []

    @staticmethod
    def _next_letter():
        global _LETTER_INDEX
        ch = _LETTER_SEQUENCE[_LETTER_INDEX % len(_LETTER_SEQUENCE)]
        _LETTER_INDEX += 1
        return ch

    def _finish(self, row, category, difficulty, flag=''):
        q = bank.clean_question(row)
        q['uid'] = question_uid(q)
        q['category'] = category
        q['flag'] = flag
        q['difficulty'] = int(difficulty)
        self.questions.append(q)
        return q

    def single(self, category, topic, stem, correct, distractors, note, difficulty, seconds, source, letter=None, flag=''):
        options_pool = [str(correct), *[str(x) for x in distractors]]
        if len(options_pool) != 4 or len(set(options_pool)) != 4:
            raise AssertionError(f'单选选项不唯一或数量错误: {stem} {options_pool}')
        target = letter or self._next_letter()
        idx = _LABELS.index(target)
        wrongs = [str(x) for x in distractors]
        options = []
        for i in range(4):
            options.append(str(correct) if i == idx else wrongs.pop(0))
        row = {
            'type': '单选', 'topic': topic, 'points': 10, 'stem': stem,
            'options': options, 'answer': target, 'note': note,
            'seconds': seconds, 'source': source, 'partial': 0,
        }
        return self._finish(row, category, difficulty, flag)

    def multi(self, category, topic, stem, items, target_letters, note, difficulty, seconds, source):
        letters = sorted(target_letters)
        if len(set(letters)) != len(letters) or not set(letters) <= set(_LABELS):
            raise AssertionError(f'多选目标字母非法: {letters}')
        correct_items = [text for text, ok in items if ok]
        wrong_items = [text for text, ok in items if not ok]
        if len(correct_items) != len(letters) or len(correct_items) + len(wrong_items) != 4:
            raise AssertionError(f'多选目标数量与正误项不匹配: {stem}')
        options = []
        w_iter = iter(wrong_items)
        for i in range(4):
            options.append(correct_items.pop(0) if _LABELS[i] in letters else next(w_iter))
        if len(set(options)) != 4:
            raise AssertionError(f'多选选项重复: {stem} {options}')
        answer = ''.join(ch for ch in _LABELS if ch in letters)
        row = {
            'type': '多选', 'topic': topic, 'points': 10, 'stem': stem,
            'options': options, 'answer': answer, 'note': note,
            'seconds': seconds, 'source': source, 'partial': 4,
        }
        return self._finish(row, category, difficulty, flag='')

    def judge(self, category, topic, stem, is_true, note, difficulty, seconds, source):
        row = {
            'type': '判断', 'topic': topic, 'points': 10, 'stem': stem,
            'options': ['对', '错'], 'answer': '对' if is_true else '错', 'note': note,
            'seconds': seconds, 'source': source, 'partial': 0,
        }
        return self._finish(row, category, difficulty, flag='')

    def fill(self, category, topic, stem, answers, note, difficulty, seconds, source):
        answer = '~'.join(str(a).strip() for a in answers)
        row = {
            'type': '填空', 'topic': topic, 'points': 10, 'stem': stem,
            'options': [], 'answer': answer, 'note': note,
            'seconds': seconds, 'source': source, 'partial': 0,
        }
        return self._finish(row, category, difficulty, flag='')


def _offsets(base, unit, deltas):
    vals = [base + d for d in deltas]
    if base in vals or len(set(vals)) != len(vals) or any(v < 0 for v in vals):
        raise AssertionError(f'干扰数值不合法: {base}, {deltas}')
    return [f'{v}{unit}' for v in vals]


def _multi_from_pool(b, category, topic, stem, pool, predicate, target_letters, note, difficulty, seconds, source):
    correct_items = [(text, True) for text in pool if predicate(text)]
    wrong_items = [(text, False) for text in pool if not predicate(text)]
    items = correct_items + wrong_items
    return b.multi(category, topic, stem, items, target_letters, note, difficulty, seconds, source)


def _build_accounting_finance():
    b = _Builder()
    src = _ACC_SOURCE

    b.fill('会计等式与报表', '会计等式',
           '期末资产总额 800 万元，负债总额 360 万元，按会计恒等式计算所有者权益为多少万元？请填写数值。',
           [str(800 - 360), f'{800 - 360}万元'], '会计恒等式为资产等于负债加所有者权益，800 减 360 得 440 万元。', 1, 28, src)
    b.fill('会计等式与报表', '会计等式',
           '期末资产总额 1200 万元，负债总额 750 万元，按会计恒等式计算所有者权益为多少万元？',
           [str(1200 - 750), f'{1200 - 750}万元'], '用资产总额 1200 万元减去负债总额 750 万元，得到所有者权益 450 万元。', 1, 28, src)
    b.single('会计等式与报表', '会计等式',
             '企业用银行存款 20 万元偿还短期借款 20 万元，该项业务发生后，资产总额如何变化？',
             '减少 20 万元', ['增加 20 万元', '不变', '减少 40 万元'],
             '银行存款属于资产，偿还借款使银行存款减少 20 万元，资产与负债同减。', 1, 26, src)
    b.single('会计等式与报表', '会计等式',
             '某企业负债合计 200 万元，所有者权益合计 300 万元，根据会计恒等式其资产合计应为多少？',
             '500 万元', ['100 万元', '200 万元', '600 万元'],
             '资产等于负债加所有者权益，200 加 300 等于 500 万元。', 1, 25, src)
    b.multi('会计等式与报表', '报表项目',
            '下列哪些项目属于所有者权益类项目？',
            [('短期借款', False), ('实收资本', True), ('盈余公积', True), ('资本公积', True)],
            'BCD', '实收资本、盈余公积与资本公积属于所有者权益，短期借款属于流动负债。', 1, 36, src)

    b.single('借贷记账规则', '借贷方向',
             '在借贷记账法下，资产类账户的增加额通常登记在哪一方？',
             '借方', ['贷方', '余额方', '备查方'],
             '资产类账户借方记增加、贷方记减少，期末余额通常在借方。', 1, 22, src)
    b.single('借贷记账规则', '借贷方向',
             '在借贷记账法下，收入类账户的本期增加额通常登记在哪一方？',
             '贷方', ['借方', '借方和贷方均可随意选', '只登记备查簿'],
             '收入类账户贷方记增加、借方记减少或结转，与资产类方向相反。', 1, 24, src)
    b.multi('借贷记账规则', '借贷方向',
            '在借贷记账法下，下列哪些账户的增加额通常记在贷方？',
            [('库存现金', False), ('应付账款', True), ('银行存款', False), ('实收资本', True)],
            'BD', '应付账款是负债、实收资本是所有者权益，增加记贷方；现金和存款是资产记借方。', 2, 38, src)
    b.judge('借贷记账规则', '记账规则',
            '借贷记账法的记账规则是「有借必有贷，借贷必相等」。',
            True, '每笔经济业务至少在两个账户以相等金额分别记借方和贷方，这是基本记账规则。', 1, 16, src)

    b.single('权责与收付实现', '权责发生制',
             '本月支付下季度房租 9000 元，按权责发生制本月应确认房租费用多少元？',
             '0 元', ['9000 元', '3000 元', '6000 元'],
             '房租受益期在下季度，本月虽付现但未受益，权责发生制下本月确认费用为 0。', 2, 28, src)
    b.multi('权责与收付实现', '权责发生制',
            '按权责发生制，下列哪些项目应确认为本期费用？',
            [('本期已耗用的办公用品费', True), ('预付下一年的保险费', False), ('本期应付未付的水电费', True), ('归还上月借款的本金', False)],
            'AD', '本期耗用或本期应付未付的费用归属本期，预付下期费用和还本不属于本期费用。', 2, 40, src)
    b.judge('权责与收付实现', '收付实现制',
            '按收付实现制，款项在本期实际收到时才计入本期收入，即使该款项对应上期已提供的服务。',
            True, '收付实现制以现金实际收付作为确认时点，与权责发生制的归属期口径不同。', 2, 20, src)
    b.judge('权责与收付实现', '权责发生制',
            '按权责发生制，只要款项在本期实际支付，无论受益期在哪个月，都必须全额计入本期费用。',
            False, '权责发生制按受益归属期确认费用而非按付款时间，预付以后期间的部分不能计入本期。', 2, 18, src)

    b.single('固定资产折旧', '年限平均法',
             '一台设备原值 50000 元，预计净残值 2000 元，预计使用 4 年，采用年限平均法计提折旧，年折旧额是多少？',
             f'{(50000 - 2000) // 4} 元', _offsets((50000 - 2000) // 4, ' 元', (500, -1000, 3000)),
             '年折旧额等于原值减预计净残值后除以使用年限，即 48000 除以 4 得 12000 元。', 2, 30, src)
    b.single('固定资产折旧', '账面价值',
             '某设备原值 80000 元，月折旧额 1500 元，已计提折旧 20 个月且未发生减值，当前账面价值是多少？',
             f'{80000 - 1500 * 20} 元', [f'{80000 - 1500 * 12} 元', f'{1500 * 20} 元', f'{80000 + 1500 * 20} 元'],
             '先算累计折旧 1500 乘 20 得 30000 元，再用原值 80000 减去累计折旧得 50000 元。', 2, 32, src)
    b.single('固定资产折旧', '累计折旧',
             '某设备年折旧额 6000 元，连续计提 3 年后累计折旧是多少元？',
             f'{6000 * 3} 元', [f'{6000 * n} 元' for n in (1, 2, 4)],
             '年限平均法下每年折旧额相同，累计折旧为年折旧额乘年数，即 6000 乘 3。', 1, 24, src)
    b.multi('固定资产折旧', '年限平均法',
            '采用年限平均法计算年折旧额时，基本公式直接涉及下列哪些要素？',
            [('固定资产原值', True), ('企业所得税税率', False), ('预计净残值', True), ('预计使用年限', True)],
            'ACD', '年折旧额由（原值减预计净残值）除以预计使用年限得出，与所得税税率无直接关系。', 1, 36, src)
    b.fill('固定资产折旧', '年限平均法',
           '一台机器原值 30000 元，预计净残值 3000 元，预计使用 5 年，按年限平均法每年折旧额为多少元？请填写数值。',
           [str((30000 - 3000) // 5), f'{(30000 - 3000) // 5}元'],
           '（30000 减 3000）除以 5 等于 5400 元，注意先扣除预计净残值。', 2, 30, src)

    b.single('本量利与边际贡献', '边际贡献',
             '某产品单价 80 元，单位变动成本 52 元，则单位边际贡献是多少？',
             f'{80 - 52} 元', _offsets(80 - 52, ' 元', (104, 10, -8)),
             '单位边际贡献等于单价减去单位变动成本，80 减 52 等于 28 元。', 1, 24, src)
    b.single('本量利与边际贡献', '边际贡献',
             '某产品单价 150 元，单位变动成本 95 元，每件贡献（即单位边际贡献）为多少元？',
             f'{150 - 95} 元', _offsets(150 - 95, ' 元', (95, 15, -15)),
             '用单价 150 元减去单位变动成本 95 元，得到每件边际贡献 55 元。', 1, 25, src)
    b.single('本量利与边际贡献', '保本点',
             '某产品单位边际贡献为 40 元，月固定成本总额 20000 元，保本点销量是多少件？',
             f'{20000 // 40} 件', [f'{20000 // d} 件' for d in (50, 20, 80)],
             '保本点销量等于固定成本除以单位边际贡献，20000 除以 40 等于 500 件。', 2, 28, src)
    b.single('本量利与边际贡献', '边际贡献率',
             '某产品单价 100 元，单位边际贡献 25 元，则边际贡献率是多少？',
             f'{25 * 100 // 100}%', _offsets(25, '%', (50, -5, 15)),
             '边际贡献率等于单位边际贡献除以单价，25 除以 100 等于 25%。', 2, 26, src)
    b.judge('本量利与边际贡献', '边际贡献',
            '在本量利分析中，只要单价高于单位变动成本，单位边际贡献就大于零。',
            True, '单位边际贡献等于单价减单位变动成本，单价更高时差值自然为正。', 1, 18, src)
    b.fill('本量利与边际贡献', '边际贡献',
           '某产品单价 60 元，单位变动成本 36 元，单位边际贡献是多少元？请填写数值。',
           [str(60 - 36), f'{60 - 36}元'], '用单价 60 元减去单位变动成本 36 元，单位边际贡献为 24 元。', 1, 26, src)

    b.single('资金时间价值', '单利终值',
             '将 10000 元按年利率 5% 单利存入银行，2 年后本利和是多少元？',
             f'{10000 + 10000 * 5 * 2 // 100} 元', [f'{10000 + 10000 * r * n // 100} 元' for r, n in ((5, 1), (5, 3), (10, 2))],
             '单利利息等于本金乘年利率乘年数，即 1000 元利息，加本金共 11000 元。', 2, 28, src)
    b.single('资金时间价值', '复利终值',
             '将 10000 元按年利率 10% 复利计息（每年结息一次并滚入本金），2 年后本利和是多少元？',
             f'{10000 * 110 * 110 // 10000} 元', _offsets(10000 * 110 * 110 // 10000, ' 元', (-100, -1100, 100)),
             '第一年末变为 11000 元，第二年在 11000 元基础上再计 10% 利息，得到 12100 元。', 2, 32, src)
    b.single('资金时间价值', '现值',
             '年单利率 5% 时，1 年后可收到 10500 元，按单利折现其现值是多少元？',
             f'{10500 * 100 // 105} 元', _offsets(10500 * 100 // 105, ' 元', (500, -500, 200)),
             '现值等于本利和除以一加利率，即 10500 除以 1.05，得到 10000 元。', 2, 30, src)
    b.fill('资金时间价值', '单利利息',
           '一笔款项按年利率 4% 单利计算，本金 5000 元存满 3 年的利息是多少元？请填写数值。',
           [str(5000 * 4 * 3 // 100), f'{5000 * 4 * 3 // 100}元'],
           '单利利息等于 5000 乘 4% 再乘 3 年，每年利息 200 元，三年共 600 元。', 1, 28, src)

    b.single('财务比率分析', '流动比率',
             '某公司流动资产 240 万元，流动负债 120 万元，流动比率是多少？',
             '2', ['0.5', '1.5', '3'], '流动比率等于流动资产除以流动负债，240 除以 120 等于 2。', 1, 24, src)
    b.single('财务比率分析', '资产负债率',
             '某企业负债合计 400 万元，资产合计 1000 万元，资产负债率是多少？',
             f'{400 * 100 // 1000}%', _offsets(40, '%', (20, -15, 5)),
             '资产负债率等于负债总额除以资产总额，400 除以 1000 等于 40%。', 1, 25, src)
    b.single('财务比率分析', '销售毛利率',
             '某产品销售收入 200 万元，销售成本 130 万元，销售毛利率是多少？',
             f'{(200 - 130) * 100 // 200}%', _offsets(35, '%', (30, -10, 5)),
             '毛利为收入减成本得 70 万元，70 除以销售收入 200 等于 35%。', 2, 28, src)
    b.multi('财务比率分析', '偿债能力',
            '下列哪些比率通常用于衡量企业的短期偿债能力？',
            [('存货周转率', False), ('净资产收益率', False), ('流动比率', True), ('速动比率', True)],
            'CD', '流动比率与速动比率衡量短期偿债能力，周转率看营运效率，净资产收益率看盈利能力。', 2, 36, src)
    b.judge('财务比率分析', '盈利能力',
            '在平均净资产不变的情况下，净利润越高，净资产收益率通常越高。',
            True, '净资产收益率等于净利润除以平均净资产，分母不变时分子越大比值越高。', 1, 18, src)

    b.single('预算管理基础', '全面预算',
             '在以销售为起点的制造业全面预算体系中，通常最先编制并带动生产与采购预算的是哪项？',
             '销售预算', ['现金预算', '预计资产负债表', '资本支出预算'],
             '以销定产思路下先预测销量与销售收入，再据以安排生产、采购和费用预算。', 2, 26, src)
    b.multi('预算管理基础', '零基预算',
            '关于零基预算的说法，下列哪些符合其基本思想？',
            [('不以以往预算基数简单加减', True), ('一切预算必须照搬上年基数', False), ('从零开始评估各项支出的必要性', True), ('完全不需要考虑企业目标', False)],
            'AC', '零基预算强调从零审视每项支出的必要性与金额，而不是在上年数上简单增减。', 2, 38, src)
    b.judge('预算管理基础', '成本习性',
            '固定成本总额在相关范围内不随业务量变动，因此单位产品分摊的固定成本也不随业务量变化。',
            False, '固定成本总额不变时，业务量越大，分摊到每件产品上的单位固定成本反而越低。', 2, 18, src)
    return b.questions


def _build_speed_logic():
    import itertools

    b = _Builder()
    src = _SPEED_SOURCE

    b.single('百分比速算', '折扣计算',
             '某文具原价 80 元，商店打九折（按原价的 90% 出售），折后价是多少元？',
             f'{80 * 90 // 100} 元', _offsets(72, ' 元', (8, -2, 18)),
             '打九折就是原价乘 0.9，80 乘 0.9 等于 72 元。', 1, 22, src)
    b.single('百分比速算', '剩余比例',
             '一批资料 200 份，上午发出 35%，下午发出 25%，按份数计算还剩多少份？',
             f'{200 * (100 - 35 - 25) // 100} 份', _offsets(80, ' 份', (-20, 20, 40)),
             '上午和下午共发出 60%，剩下 40%，200 乘 40% 等于 80 份。', 1, 25, src)
    b.single('百分比速算', '已知增量求原值',
             '某数增加 20% 之后等于 240，原来的数是多少？',
             '200', _offsets(200, '', (40, -8, 20)),
             '240 对应原数的 120%，求原数用 240 除以 1.2 得 200。', 2, 28, src)
    b.single('百分比速算', '连续变化',
             '某数值先增长 25%，再减少 20%，最终相当于原值的百分之几？',
             f'{(100 + 25) * (100 - 20) // 100}%', _offsets(100, '%', (-5, 5, 25)),
             '设原值为 100，增长后为 125，再减少两成是 125 乘 0.8 等于 100。', 2, 28, src)
    b.judge('百分比速算', '均分与分数',
            '把 240 平均分成 6 份，每份是 40，其中任意 3 份合起来是 120。',
            True, '240 除以 6 得每份 40，3 乘 40 等于 120，与哪三份无关。', 1, 16, src)
    b.fill('百分比速算', '折扣计算',
           '一件商品标价 200 元，按八五折出售（即按标价的 85% 计），售价是多少元？请填写数值。',
           [str(200 * 85 // 100), f'{200 * 85 // 100}元'],
           '八五折即乘 0.85，200 乘 0.85 等于 170 元。', 1, 26, src)

    b.single('单位换算', '长度换算',
             '2.5 千米换算成米，等于多少米？',
             f'{int(2.5 * 1000)} 米', ['250 米', '25000 米', '2050 米'],
             '1 千米等于 1000 米，2.5 乘 1000 得 2500 米。', 1, 22, src)
    b.single('单位换算', '时间换算',
             '3 小时 15 分换算成分钟，一共是多少分钟？',
             f'{3 * 60 + 15} 分钟', [f'{3 * 100 + 15} 分钟', f'{3 * 60 + 15 - 10} 分钟', f'{3 * 60 + 15 + 10} 分钟'],
             '先把 3 小时换成 180 分钟，再加 15 分钟得 195 分钟，不要把小时直接当一百进制。', 1, 24, src)
    b.single('单位换算', '面积换算',
             '5 平方米换算成平方分米，等于多少平方分米？',
             f'{5 * 100} 平方分米', [f'{5 * 10} 平方分米', f'{5 * 1000} 平方分米', f'{5 * 30} 平方分米'],
             '1 平方米等于 100 平方分米，面积单位进率是长度进率的平方。', 2, 25, src)
    b.judge('单位换算', '质量换算',
            '1 吨等于 100 千克，所以 4.2 吨等于 420 千克。',
            False, '1 吨等于 1000 千克而不是 100 千克，4.2 吨应为 4200 千克。', 1, 16, src)
    b.fill('单位换算', '容积换算',
           '4500 毫升水换算成以升为单位是多少升？请填写数值。',
           ['4.5', '4.5升'], '1 升等于 1000 毫升，4500 除以 1000 等于 4.5 升。', 1, 25, src)

    seq1 = [2, 4, 8, 16]
    next1 = seq1[-1] * 2
    b.single('数列规律', '等比数列',
             f'观察数列 {seq1[0]}、{seq1[1]}、{seq1[2]}、{seq1[3]}，下一项应是多少？',
             str(next1), [str(next1 - 12), str(next1 - 8), str(next1 + 4)],
             '相邻两项后项都是前项的 2 倍，所以 16 乘 2 得 32。', 1, 23, src)
    seq2 = [1, 4, 9, 16, 25]
    next2 = 36
    b.single('数列规律', '平方数列',
             f'观察数列 {seq2[0]}、{seq2[1]}、{seq2[2]}、{seq2[3]}、{seq2[4]}，下一项应是多少？',
             str(next2), [str(next2 - 6), str(next2 - 4), str(next2 + 13)],
             '各项依次是 1² 到 5² 的平方数，下一项是 6 的平方即 36。', 1, 25, src)
    seq3 = [3]
    for step in (3, 5, 7, 9):
        seq3.append(seq3[-1] + step)
    next3 = seq3[-1] + 11
    b.single('数列规律', '二阶差数列',
             '观察数列 ' + '、'.join(str(v) for v in seq3) + '，下一项应是多少？',
             str(next3), [str(next3 - 2), str(next3 - 1), str(next3 + 2)],
             '相邻两项的差依次为 3、5、7、9（连续奇数），下一个差为 11，27 加 11 得 38。', 3, 32, src)
    seq4 = [1, 1, 2, 3, 5, 8]
    next4 = seq4[-1] + seq4[-2]
    b.single('数列规律', '递推数列',
             '观察数列 ' + '、'.join(str(v) for v in seq4) + '，下一项应是多少？',
             str(next4), [str(next4 - 2), str(next4 - 1), str(next4 + 2)],
             '从第三项起每项等于前两项之和，5 加 8 得 13。', 2, 25, src)
    b.judge('数列规律', '等差概念',
            '数列 5、10、15、20 的相邻两项之差都相等，它是一个等差数列。',
            True, '相邻两项之差依次为 5、5、5，公差相等，符合等差数列定义。', 1, 16, src)

    houses = ('1 号楼', '2 号楼', '3 号楼')
    people = ('小桃', '小星', '小航')
    sols = []
    for perm in itertools.permutations(houses):
        mapping = dict(zip(people, perm))
        if mapping['小桃'] != '1 号楼' and mapping['小星'] == '3 号楼':
            sols.append(mapping)
    if len(sols) != 1:
        raise AssertionError('三人楼栋推理条件不唯一')
    answer_house = sols[0]['小桃']
    b.single('条件逻辑', '对应排除',
             '小桃、小星、小航三人分别住在 1 号楼、2 号楼、3 号楼，每人一栋且不重复。已知小桃不住 1 号楼，小星住 3 号楼，小桃住哪栋？',
             answer_house, ['1 号楼', '3 号楼', '条件不足无法确定'],
             '小星占 3 号楼，小桃又不能住 1 号楼，只剩 2 号楼给小桃，小航住 1 号楼。', 2, 30, src)

    liars_sols = []
    for culprit in ('甲', '乙', '丙'):
        truth = [
            culprit == '乙',
            culprit != '乙',
            culprit != '丙',
        ]
        if sum(1 for t in truth if t) == 1:
            liars_sols.append(culprit)
    if len(liars_sols) != 1:
        raise AssertionError('真假话推理条件不唯一')
    culprit = liars_sols[0]
    b.single('条件逻辑', '真假话推理',
             '做好事者只有一人，甲、乙、丙三人中只有一人说了真话。甲说「是乙做的」，乙说「不是我做的」，丙说「不是我做的」。做好事者是谁？',
             culprit, [p for p in ('甲', '乙', '丙') if p != culprit] + ['三人共同做的'],
             '甲与乙的话互相矛盾必有一真；因只有一句真话，丙说的一定是假话，故好事是丙做的。', 3, 35, src)

    _multi_from_pool(
        b, '条件逻辑', '范围筛选', '下列四个整数中，大于 20、小于 50 且能被 6 整除的数有哪些？',
        ['24', '35', '36', '42'], lambda s: int(s) > 20 and int(s) < 50 and int(s) % 6 == 0,
        'ABC', '24、36、42 都在范围内且是 6 的倍数，35 不能被 6 整除。', 2, 36, src,
    )
    b.judge('条件逻辑', '三段论',
            '已知所有团员都是青年，且有些青年喜欢运动，就能必然推出所有团员都喜欢运动。',
            False, '喜欢运动的青年不一定包含团员群体，部分青年的属性不能强加到全体团员。', 2, 18, src)
    b.judge('条件逻辑', '必要条件',
            '如果规定「只有完成登记才能领取资料」，那么尚未完成登记的人一定不能领取资料。',
            True, '完成登记是领取资料的必要条件，不具备必要条件就不能得到结果。', 2, 20, src)
    b.fill('条件逻辑', '整除计数',
           '1 到 50 之间（含 50）能被 7 整除的正整数共有多少个？请填写数字。',
           [str(len([n for n in range(1, 51) if n % 7 == 0])), f'{len([n for n in range(1, 51) if n % 7 == 0])}个'],
           '7、14、21、28、35、42、49 共 7 个数，50 以内 7 乘 8 就超过 50。', 2, 28, src)

    b.single('审题与排除', '分类排除',
             '下列四个物品中，与其他三个不属于同一类别的是哪一个？',
             '胡萝卜', ['苹果', '香蕉', '橙子'],
             '苹果、香蕉、橙子都是水果，胡萝卜是蔬菜根茎类，属于不同类别。', 1, 22, src)
    week = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
    target_day = week[(week.index('周三') + 5) % 7]
    b.single('审题与排除', '序数审题',
             '从周三开始往后数，且不含周三当天，往后第 5 天是星期几？',
             target_day, [d for d in ('周日', '周二', '周四', '周五') if d != target_day][:3],
             '不含周三当天，往后依次是周四、周五、周六、周日、周一，第 5 天是周一。', 2, 26, src)
    b.multi('审题与排除', '关联词辨析',
            '下列关联词组合中，主要表示转折关系的是哪些？',
            [('虽然……但是……', True), ('如果……就……', False), ('尽管……却……', True), ('因为……所以……', False)],
            'AB', '虽然但是、尽管却表示前后意思转折；如果就表示假设，因为所以表示因果。', 1, 35, src)
    b.judge('审题与排除', '限定词理解',
            '「至少完成三项」意味着完成三项就已经满足数量下限要求。',
            True, '「至少」表示最低数量不少于给定值，恰好等于三项已满足条件。', 1, 16, src)
    b.fill('审题与排除', '归一问题',
           '把 36 本书平均放进书架，若每个书架放 9 本需要 4 个书架；若改为每个书架放 6 本，需要多少个书架？请填数字。',
           [str(36 // 6), f'{36 // 6}个'], '总本数不变仍为 36 本，36 除以每架 6 本等于 6 个书架。', 1, 26, src)

    left_after_day1 = 180 - 180 // 6
    left_after_day2 = left_after_day1 // 2
    b.single('审题与排除', '剩余量计算',
             '一本书 180 页，小桃第一天看了全书的六分之一，第二天看了剩下页数的一半，还剩多少页？',
             f'{left_after_day2} 页', _offsets(left_after_day2, ' 页', (15, -15, 45)),
             '第一天看 30 页剩 150 页，第二天看剩下的一半即 75 页，最后剩 75 页。', 2, 30, src)
    return b.questions


def _build_world_capital():
    b = _Builder()
    src = _GEO_SOURCE
    cat_cap = '世界首都'
    cat_dist = '国家与大洲分布'
    cat_geo = '山河海峡与运河'

    b.single(cat_cap, '易混首都', '澳大利亚的首都是哪座城市？',
             '堪培拉', ['墨尔本', '布里斯班', '阿德莱德'],
             '澳大利亚首都是堪培拉，位于悉尼与墨尔本之间，是专门为定都而规划的城市。', 2, 25, src)
    b.single(cat_cap, '易混首都', '加拿大的首都是哪座城市？',
             '渥太华', ['多伦多', '温哥华', '蒙特利尔'],
             '加拿大首都是渥太华；多伦多虽是最大城市，但不是首都。', 2, 24, src)
    b.single(cat_cap, '易混首都', '土耳其的首都是哪座城市？',
             '安卡拉', ['伊斯坦布尔', '伊兹密尔', '安塔利亚'],
             '土耳其首都是安卡拉，伊斯坦布尔是最大城市但非首都。', 2, 24, src)
    b.single(cat_cap, '易混首都', '巴西的首都是哪座城市？',
             '巴西利亚', ['里约热内卢', '圣保罗', '萨尔瓦多'],
             '巴西首都是巴西利亚，这座规划城市位于巴西高原中部。', 2, 25, src)
    b.single(cat_cap, '欧洲首都', '瑞士的首都是哪座城市？',
             '伯尔尼', ['苏黎世', '日内瓦', '巴塞尔'],
             '瑞士联邦首都是伯尔尼，苏黎世与日内瓦都不是法定首都。', 2, 25, src)
    b.single(cat_cap, '大洋洲首都', '新西兰的首都是哪座城市？',
             '惠灵顿', ['奥克兰', '基督城', '但尼丁'],
             '新西兰首都是惠灵顿，位于北岛南端，奥克兰是最大城市。', 2, 24, src)
    b.single(cat_cap, '非洲首都', '埃及的首都是哪座城市？',
             '开罗', ['亚历山大', '卢克索', '阿斯旺'],
             '埃及首都是开罗，位于尼罗河三角洲南端。', 1, 24, src)
    b.single(cat_cap, '亚洲首都', '印度的首都是哪座城市？',
             '新德里', ['孟买', '加尔各答', '班加罗尔'],
             '印度首都是新德里，孟买是印度最大的金融与港口城市。', 1, 24, src)
    b.single(cat_cap, '欧洲首都', '奥地利的首都是哪座城市？',
             '维也纳', ['萨尔茨堡', '格拉茨', '因斯布鲁克'],
             '奥地利首都是维也纳，地处多瑙河畔，以音乐文化闻名。', 1, 23, src)
    b.single(cat_cap, '欧洲首都', '西班牙的首都是哪座城市？',
             '马德里', ['巴塞罗那', '塞维利亚', '瓦伦西亚'],
             '西班牙首都是马德里，位于伊比利亚半岛中部高原。', 1, 24, src)
    b.single(cat_cap, '非洲首都', '肯尼亚的首都是哪座城市？',
             '内罗毕', ['蒙巴萨', '基苏木', '纳库鲁'],
             '肯尼亚首都是内罗毕，地处东非高原，是东非重要城市。', 2, 26, src)
    b.fill(cat_cap, '欧洲首都', '世界上面积最大的国家是俄罗斯，其首都是______。',
           ['莫斯科'], '俄罗斯国土面积居世界第一，首都是莫斯科，不要写成圣彼得堡。', 1, 26, src)

    b.single(cat_geo, '大洋之最', '世界面积最大的大洋是哪个？',
             '太平洋', ['大西洋', '印度洋', '北冰洋'],
             '太平洋约占地球海洋面积的一半，是世界面积最大、最深的大洋。', 1, 23, src)
    b.single(cat_geo, '亚洲河流', '亚洲流程最长的河流是哪一条？',
             '长江', ['黄河', '湄公河', '恒河'],
             '长江全长约 6300 千米，是亚洲流程最长、水量最大的河流。', 1, 24, src)
    b.single(cat_geo, '海峡与洋', '直布罗陀海峡连接地中海与哪个大洋？',
             '大西洋', ['太平洋', '印度洋', '北冰洋'],
             '直布罗陀海峡位于欧洲与非洲之间，是地中海通往大西洋的门户。', 2, 25, src)
    b.single(cat_geo, '洲际分界', '地理上通常以哪条运河作为北美洲与南美洲的分界线？',
             '巴拿马运河', ['苏伊士运河', '基尔运河', '京杭大运河'],
             '南北美洲以巴拿马运河为传统地理分界，苏伊士运河分界亚非。', 1, 25, src)
    _multi_from_pool(
        b, cat_geo, '欧洲河流', '下列哪些河流主要流经欧洲大陆？',
        ['多瑙河', '莱茵河', '尼罗河', '伏尔加河'],
        lambda s: s in {'多瑙河', '莱茵河', '伏尔加河'},
        'BCD', '多瑙河、莱茵河、伏尔加河都在欧洲，尼罗河主要流经非洲。', 1, 35, src,
    )
    b.fill(cat_geo, '洲际运河', '连接地中海与红海的人工运河是______，请填写它的名称。',
           ['苏伊士运河', '苏伊士'], '苏伊士运河在埃及境内，沟通地中海与红海，是亚非的重要水道。', 1, 26, src)

    b.single(cat_dist, '内陆国之最', '世界上面积最大的内陆国是哪个国家？',
             '哈萨克斯坦', ['蒙古国', '瑞士', '奥地利'],
             '哈萨克斯坦国土不临海洋，是世界上面积最大的内陆国。', 2, 26, src)
    _multi_from_pool(
        b, cat_dist, '南美国家', '下列哪些国家位于南美洲？',
        ['巴西', '阿根廷', '埃及', '智利'],
        lambda s: s in {'巴西', '阿根廷', '智利'},
        'ABD', '巴西、阿根廷、智利都在南美洲，埃及主体在非洲东北部。', 1, 36, src,
    )
    _multi_from_pool(
        b, cat_dist, '临海国家', '下列哪些国家有海岸线濒临太平洋？',
        ['日本', '智利', '奥地利', '澳大利亚'],
        lambda s: s in {'日本', '智利', '澳大利亚'},
        'ACD', '日本在亚洲东岸临太平洋，智利在南美西岸临太平洋，澳大利亚东临太平洋；奥地利为内陆国。', 2, 36, src,
    )
    b.judge(cat_dist, '跨洲国家', '埃及共和国地跨亚洲和非洲两大洲。',
            True, '埃及主体在非洲，西奈半岛在亚洲，因此属于跨亚非两洲国家。', 1, 17, src)
    b.judge(cat_dist, '半球位置', '冰岛位于南半球。',
            False, '冰岛位于北大西洋北部，靠近北极圈，完全处于北半球。', 1, 16, src)
    b.judge(cat_dist, '赤道穿过', '赤道穿过南美洲北部地区。',
            True, '赤道自西向东穿过厄瓜多尔、哥伦比亚与巴西北部等南美北部区域。', 2, 18, src)
    return b.questions


_FLAG_COUNTRIES = [
    '法国', '德国', '意大利', '日本', '中国', '加拿大', '英国', '美国',
    '韩国', '瑞士', '瑞典', '挪威', '芬兰', '丹麦', '比利时', '爱尔兰',
    '荷兰', '俄罗斯', '乌克兰', '波兰', '印度尼西亚', '希腊', '奥地利', '捷克',
]

_FLAG_DISTRACTORS = {
    '法国': ['荷兰', '俄罗斯', '比利时'],
    '德国': ['比利时', '荷兰', '波兰'],
    '意大利': ['爱尔兰', '法国', '比利时'],
    '日本': ['韩国', '中国', '瑞士'],
    '中国': ['韩国', '日本', '美国'],
    '加拿大': ['奥地利', '丹麦', '瑞士'],
    '英国': ['美国', '法国', '俄罗斯'],
    '美国': ['英国', '法国', '荷兰'],
    '韩国': ['日本', '中国', '法国'],
    '瑞士': ['丹麦', '奥地利', '加拿大'],
    '瑞典': ['芬兰', '挪威', '丹麦'],
    '挪威': ['瑞典', '芬兰', '丹麦'],
    '芬兰': ['瑞典', '挪威', '丹麦'],
    '丹麦': ['瑞典', '挪威', '瑞士'],
    '比利时': ['德国', '法国', '荷兰'],
    '爱尔兰': ['意大利', '法国', '比利时'],
    '荷兰': ['俄罗斯', '法国', '德国'],
    '俄罗斯': ['荷兰', '法国', '波兰'],
    '乌克兰': ['瑞典', '波兰', '芬兰'],
    '波兰': ['印度尼西亚', '奥地利', '乌克兰'],
    '印度尼西亚': ['波兰', '奥地利', '丹麦'],
    '希腊': ['芬兰', '瑞典', '英国'],
    '奥地利': ['德国', '波兰', '印度尼西亚'],
    '捷克': ['俄罗斯', '波兰', '法国'],
}

_FLAG_NOTES = {
    '法国': '法国国旗为蓝、白、红三条等宽竖带，蓝色在旗杆一侧。',
    '德国': '德国国旗自上而下为黑、红、金三条等宽横带。',
    '意大利': '意大利国旗为绿、白、红三条竖带，绿色在旗杆一侧。',
    '日本': '日本国旗为白底配中央一轮红日，日章旗又称太阳旗。',
    '中国': '中国国旗为五星红旗，左上方一颗大五角星与四颗小五角星拱卫。',
    '加拿大': '加拿大国旗左右红竖条，中央白色正方形内有红色枫叶。',
    '英国': '英国国旗米字旗由英格兰、苏格兰与北爱尔兰旗帜元素叠加而成。',
    '美国': '美国国旗有十三道红白横条，蓝色左上角内有五十颗白色五角星。',
    '韩国': '韩国国旗白底中央为红蓝太极图，四角分布乾、坤、坎、离四卦。',
    '瑞士': '瑞士国旗为正方形红底白十字，十字四臂等长且不触边。',
    '瑞典': '瑞典国旗为蓝色底配偏左的北欧黄色十字。',
    '挪威': '挪威国旗红底，带白边的蓝色北欧十字偏左布置。',
    '芬兰': '芬兰国旗为白底配偏左的蓝色北欧十字，象征湖泊与天空。',
    '丹麦': '丹麦国旗为红底配偏左的白色北欧十字，又称丹尼布洛。',
    '比利时': '比利时国旗为黑、黄、红三条竖带，黑色在旗杆一侧。',
    '爱尔兰': '爱尔兰国旗为绿、白、橙三条竖带，绿色在旗杆一侧。',
    '荷兰': '荷兰国旗自上而下为红、白、蓝三条横带。',
    '俄罗斯': '俄罗斯国旗自上而下为白、蓝、红三条等宽横带。',
    '乌克兰': '乌克兰国旗由上蓝下黄两道等宽横色带组成。',
    '波兰': '波兰国旗为上白下红两道横色带，与印尼红白顺序相反。',
    '印度尼西亚': '印度尼西亚国旗为上红下白两道横色带，与波兰顺序相反。',
    '希腊': '希腊国旗有蓝白九道横条，左上角蓝色方块内有白色十字。',
    '奥地利': '奥地利国旗由上红、中白、下红三道横色带组成。',
    '捷克': '捷克国旗上白下红，旗杆侧有一个蓝色三角形。',
}


def _build_world_flag():
    b = _Builder()
    stems = [
        '观察屏幕上的旗帜，它属于下列哪个国家？',
        '根据旗面颜色与图案判断，这面旗帜代表哪个国家？',
        '这面旗帜对应下列哪个国家？请选出正确选项。',
        '国旗辨认：屏幕中的旗帜属于哪个国家？',
        '请识别图中这面旗帜所属的国家。',
        '下面展示的这面旗帜属于哪一个国家？',
    ]
    letters = list('ABCD') * 6
    random.Random(20261225).shuffle(letters)
    diffs = {'法国': 1, '德国': 1, '意大利': 1, '日本': 1, '中国': 1, '英国': 1, '美国': 1, '韩国': 2}
    for i, country in enumerate(_FLAG_COUNTRIES):
        wrongs = _FLAG_DISTRACTORS[country]
        if len(set(wrongs)) != 3 or country in wrongs:
            raise AssertionError(f'国旗干扰项配置错误: {country}')
        b.single(
            '旗帜速认', '国旗识别', stems[i % len(stems)], country, wrongs,
            _FLAG_NOTES[country], diffs.get(country, 2 if country not in ('波兰', '印度尼西亚', '爱尔兰') else 3),
            24 if country in diffs else 27, _FLAG_SOURCE,
            letter=letters[i], flag=flag_code(country),
        )
    return b.questions


def _build_world_trivia():
    b = _Builder()
    sci_cat, his_cat, spo_cat = '科学常识', '历史常识', '体育常识'

    b.single(sci_cat, '化学基础', '水的化学式是什么？',
             'H₂O', ['CO₂', 'O₂', 'NaCl'],
             '水分子由两个氢原子和一个氧原子构成，化学式写作 H₂O。', 1, 22, _SCI_SOURCE)
    b.single(sci_cat, '物理常识', '在标准大气压下，纯水的沸点是多少摄氏度？',
             '100 摄氏度', ['0 摄氏度', '50 摄氏度', '120 摄氏度'],
             '标准大气压下纯水在 0 摄氏度凝固结冰、100 摄氏度沸腾。', 1, 23, _SCI_SOURCE)
    b.single(sci_cat, '生物常识', '绿色植物在光照下进行光合作用时，吸收二氧化碳并释放哪种气体？',
             '氧气', ['氮气', '氢气', '一氧化碳'],
             '光合作用利用光能把二氧化碳和水合成有机物，同时释放氧气。', 1, 24, _SCI_SOURCE)
    b.single(sci_cat, '天文常识', '太阳系中体积和质量最大的行星是哪一颗？',
             '木星', ['土星', '地球', '火星'],
             '木星是太阳系体积和质量最大的行星，属于气态巨行星。', 1, 23, _SCI_SOURCE)
    b.single(sci_cat, '化学基础', '常温常压下，下列哪种金属呈液态？',
             '汞', ['铁', '铜', '铝'],
             '汞俗称水银，是常温下唯一呈液态的常见金属。', 1, 23, _SCI_SOURCE)
    _multi_from_pool(
        b, sci_cat, '生物分类', '下列哪些动物属于哺乳动物？',
        ['鲸', '蝙蝠', '企鹅', '袋鼠'],
        lambda s: s in {'鲸', '蝙蝠', '袋鼠'},
        'ABD', '鲸、蝙蝠和袋鼠都是哺乳动物，企鹅虽不会飞但属于鸟类。', 1, 35, _SCI_SOURCE,
    )
    b.judge(sci_cat, '声学常识', '声音的传播需要介质，因此在真空中不能传播声音。',
            True, '声音靠介质振动传播，真空没有传声介质，所以真空不能传声。', 1, 16, _SCI_SOURCE)
    b.fill(sci_cat, '人体生理', '人体呼吸系统中，进行气体交换的主要器官是______。',
           ['肺'], '鼻腔、气管负责通气，肺泡是肺部进行氧气和二氧化碳交换的场所。', 1, 25, _SCI_SOURCE)

    b.single(his_cat, '中国古代史', '西汉时期出使西域、为丝绸之路开通作出重要贡献的历史人物是谁？',
             '张骞', ['郑和', '玄奘', '班超'],
             '西汉张骞两次出使西域；班超是东汉人，玄奘在唐代，郑和在明代。', 1, 25, _HIS_SOURCE)
    b.single(his_cat, '中国古代史', '郑和首次下西洋时，明朝在位的皇帝是谁？',
             '明成祖', ['明太祖', '明神宗', '明武宗'],
             '郑和首次下西洋在永乐年间，当时在位的是明成祖朱棣。', 2, 25, _HIS_SOURCE)
    b.single(his_cat, '中国古代史', '唐朝都城长安位于今天的哪座城市？',
             '西安', ['洛阳', '开封', '南京'],
             '唐长安城遗址就在今天的陕西省西安市一带。', 1, 23, _HIS_SOURCE)
    b.single(his_cat, '中国近代史', '1912 年元旦中华民国临时政府宣告成立，成立地点是哪座城市？',
             '南京', ['北京', '上海', '广州'],
             '1912 年 1 月 1 日，中华民国临时政府在南京成立。', 2, 25, _HIS_SOURCE)
    b.multi(his_cat, '诸子百家', '下列哪些人物是春秋战国时期诸子百家的代表人物？',
            [('孔子', True), ('老子', True), ('李白', False), ('墨子', True)],
            'ABD', '孔子、老子、墨子都是先秦诸子代表，李白是唐代诗人。', 1, 35, _HIS_SOURCE)
    b.judge(his_cat, '文字统一', '秦始皇统一六国后，规定全国统一使用的标准文字是小篆。',
            True, '秦统一后推行书同文，以小篆作为官方规范字体通行全国。', 1, 17, _HIS_SOURCE)
    b.judge(his_cat, '科技史', '我国古代直到宋代才开始出现纸张。',
            False, '西汉时期我国已经出现麻纸，东汉蔡伦改进了造纸工艺。', 1, 17, _HIS_SOURCE)
    b.fill(his_cat, '王朝更替', '中国历史上第一个统一的中央集权封建王朝是______。',
           ['秦朝', '秦'], '公元前 221 年秦灭六国完成统一，建立秦朝。', 1, 25, _HIS_SOURCE)

    b.single(spo_cat, '足球规则', '足球比赛常规时间内，每支球队在场上最多同时有几名球员？',
             '11 名', ['10 名', '12 名', '15 名'],
             '标准足球比赛每队上场 11 人，其中包含 1 名守门员。', 1, 22, _SPO_SOURCE)
    b.single(spo_cat, '篮球规则', '篮球比赛中，球员在三分线外投篮命中（不含罚球）一次得多少分？',
             '3 分', ['1 分', '2 分', '4 分'],
             '三分线外命中投篮得 3 分，线内运动战进球得 2 分，罚球命中得 1 分。', 1, 22, _SPO_SOURCE)
    b.single(spo_cat, '奥运常识', '奥林匹克运动会五环旗上的五环颜色不包括下列哪一种？',
             '紫色', ['蓝色', '黑色', '绿色'],
             '奥运五环的五种颜色分别是蓝、黄、黑、绿、红，没有紫色。', 1, 23, _SPO_SOURCE)
    b.single(spo_cat, '乒乓球规则', '按乒乓球现行 11 分制规则，一局比赛中一方先达到多少分且至少领先对手 2 分即赢得该局？',
             '11 分', ['9 分', '10 分', '21 分'],
             '现行乒乓球单局采用 11 分制，10 平后须领先 2 分才能获胜。', 1, 25, _SPO_SOURCE)
    b.single(spo_cat, '田径常识', '全程马拉松的标准距离约为多少公里？',
             '42.195 公里', ['21.0975 公里', '35 公里', '50 公里'],
             '全程马拉松标准距离为 42.195 公里，半程约为 21.0975 公里。', 2, 24, _SPO_SOURCE)
    b.multi(spo_cat, '奥运项目', '下列哪些项目属于夏季奥林匹克运动会正式比赛大项？',
            [('游泳', True), ('冰球', False), ('田径', True), ('体操', True)],
            'ACD', '游泳、田径、体操是夏奥大项，冰球属于冬季奥运会项目。', 1, 35, _SPO_SOURCE)
    b.judge(spo_cat, '足球规则', '足球比赛中，守门员在本方罚球区内可以用手触球。',
            True, '守门员在本方罚球区内允许用手触球，出了本方罚球区则不能用手。', 1, 17, _SPO_SOURCE)
    b.fill(spo_cat, '篮球规则', '篮球比赛中，罚球命中一次得多少分？请填写阿拉伯数字。',
           ['1'], '篮球规则规定罚球线罚球每命中一次得 1 分。', 1, 25, _SPO_SOURCE)
    return b.questions


def _story_line(side, text):
    speaker = {'girl': '小舟', 'boss': '做题王', 'narrator': '旁白'}[side]
    return {'speaker': speaker, 'side': side, 'text': text}


def _build_chapters():
    return [
        {
            'id': 'ch1', 'index': 1, 'title': '自习室的熄灯铃', 'subtitle': '第一章 · 第一次向标准答案下战书',
            'packIds': ['speed_logic'], 'categories': None, 'count': 5, 'difficulty': 'easy',
            'boss': {'name': '做题王', 'hp': 85, 'power': 11, 'speedRatio': 0.88, 'rating': 1100},
            'unlockRequires': None,
            'intro': [
                _story_line('narrator', '晚自习的灯刚刚亮起，窗外忽然升起一束烟花。小舟拉开半扇遮光帘，看见对面楼顶有人举着发光的字牌。'),
                _story_line('boss', '我是做题王，题库里每一道标准答案都刻在我脑子里。听说有人想在考试周赢过我，不会是你吧？'),
                _story_line('girl', '就是我，小舟！刷题不比谁熬得晚，答得快不如看得准，这五题我接下了。'),
                _story_line('narrator', '做题王把台灯调亮了一档，桌面上的计时器开始跳动，第一场自习室对决正式开场。'),
            ],
            'winLines': [
                '第一盏灯先被我点亮啦！原来看清题目里的限定词，比闷头猛写更有用。',
                '做题王别急着收书，这只是热身，下一章我们拿会计与财管见真章。',
            ],
            'loseLines': [
                '哎呀，被几道数字坑绊住了……错题先收进本子，回自习教室把算法再嚼一遍。',
                '灯光暗下来也没关系，看清自己是被哪句话绕进去的，下回就能把它圈出来。',
            ],
            'rewardTitle': '自习室点灯人徽章',
        },
        {
            'id': 'ch2', 'index': 2, 'title': '镜面反光与草稿纸', 'subtitle': '第二章 · 错题在反光里重新显影',
            'packIds': ['accounting_finance'], 'categories': None, 'count': 5, 'difficulty': 'normal',
            'boss': {'name': '做题王', 'hp': 95, 'power': 12, 'speedRatio': 0.96, 'rating': 1210},
            'unlockRequires': 'ch1',
            'intro': [
                _story_line('narrator', '楼道玻璃映出远处绽放的烟花，也映出桌上摊开的错题本。小舟借着玻璃上的光斑，把一道错题投到墙面细读。'),
                _story_line('boss', '拿镜面反光当信号灯？有意思。不过这次全是会计与财管的硬骨头，审题稍慢就会挨打。'),
                _story_line('girl', '上次错的不是不会，是没看清“单位”这两个字。我把条件拆成清单，这次不会再漏。'),
                _story_line('narrator', '墙上的光斑轻轻晃动，像一枚倒计时的小太阳，提醒两个人把注意力放回题干。'),
            ],
            'winLines': [
                '错题本翻到新的一页啦！把漏掉的条件补齐，连标准答案都得给我让路。',
                '镜面反射的光斑帮我盯着重点，下一关公式和速算混着来，我也照样拆给你看。',
            ],
            'loseLines': [
                '多选题漏了一个选项，差一点点分就追回来了。先去看解析里圈出的关键词吧。',
                '别懊恼，败局也是草稿纸。把刚才犹豫的两道题重算一遍，我们就赚到了。',
            ],
            'rewardTitle': '反光复盘便签',
        },
        {
            'id': 'ch3', 'index': 3, 'title': '公式墙上的闪电', 'subtitle': '第三章 · 算盘与心算同时开火',
            'packIds': ['accounting_finance', 'speed_logic'], 'categories': None, 'count': 5, 'difficulty': 'normal',
            'boss': {'name': '做题王', 'hp': 105, 'power': 13, 'speedRatio': 1.02, 'rating': 1320},
            'unlockRequires': 'ch2',
            'intro': [
                _story_line('narrator', '自习室后墙贴满公式便签，晚风从窗缝钻进来，吹得纸片哗哗响，像提前落下的急雨。'),
                _story_line('boss', '边际贡献、折旧年限、百分比换算，这些可不讲情面。算错一个小数点，烟花再好看也没用。'),
                _story_line('girl', '那就把算式写整齐、把单位对齐。心算负责抢时间，草稿纸负责兜底，分工明确！'),
                _story_line('narrator', '做题王推了推眼镜，指间转动的笔突然停在半空，落笔速度快了一倍。'),
            ],
            'winLines': [
                '公式没有骗人，骗人的是没对齐的单位！这一关我算得又快又稳。',
                '听见了吗做题王，这不是灵光一闪，是把每一个公式都练熟之后的底气。',
            ],
            'loseLines': [
                '数字一多就容易看花眼，下次先把已知量列成三行再动笔，别急那几秒钟。',
                '差之毫厘只是暂时的。错题本已经帮你记下这道算式，回头咱们逐个击破。',
            ],
            'rewardTitle': '速算闪电书签',
        },
        {
            'id': 'ch4', 'index': 4, 'title': '课间百科 · 烟花换脑', 'subtitle': '第四章 · 抬头看烟花，低头认世界',
            'packIds': ['world_capital', 'world_flag', 'world_trivia'], 'categories': None, 'count': 5, 'difficulty': 'normal',
            'boss': {'name': '做题王', 'hp': 110, 'power': 14, 'speedRatio': 1.08, 'rating': 1430},
            'unlockRequires': 'ch3',
            'intro': [
                _story_line('narrator', '难得提前写完一套卷子，小舟把遮光帘拉到只剩一条缝，远处的烟花正好在缝隙中央炸开。'),
                _story_line('boss', '换换脑子吧。首都、国旗、科学历史与体育，知识面够不够宽，这一轮一测便知。'),
                _story_line('girl', '最容易错的不是偏题，是那些自以为记得的首都。渥太华、堪培拉，我可都分开记好了。'),
                _story_line('narrator', '每答完一题，窗缝外的烟花就换一种颜色，像给答对的题盖上亮晶晶的印章。'),
            ],
            'winLines': [
                '百科换脑大成功！原来抬头看一眼烟花，脑子里的知识地图反而更清楚了。',
                '这二十四面旗和易混首都都没难倒我，做题王，你准备拿什么守最后一关？',
            ],
            'loseLines': [
                '国旗颜色和首都名字串台了……去错题本里把它们配成一对，印象会更深。',
                '烟花落幕不代表散场。把没认出的那面旗再看十秒，下次一眼就能叫出名字。',
            ],
            'rewardTitle': '环球烟花图鉴卡',
        },
        {
            'id': 'ch5', 'index': 5, 'title': '烟花照亮的标准答案', 'subtitle': '终章 · 关灯之后的答案与和解',
            'packIds': ['accounting_finance', 'speed_logic', 'world_capital', 'world_flag', 'world_trivia'],
            'categories': None, 'count': 5, 'difficulty': 'hard',
            'boss': {'name': '做题王', 'hp': 125, 'power': 16, 'speedRatio': 1.2, 'rating': 1560},
            'unlockRequires': 'ch4',
            'intro': [
                _story_line('narrator', '整栋教学楼熄了大灯，只剩应急指示灯亮着。做题王没有开台灯，第一次从座位上站了起来。'),
                _story_line('boss', '最后一章，五个题库全部混在一起，我会用巅峰状态落笔。赢过我，证明的不只是分数。'),
                _story_line('girl', '我挑战你，是想成为比昨天更稳的自己。题目有标准答案，但刷题的每个人都不止一种样子。'),
                _story_line('narrator', '话音落下时，窗外最大的一束烟花升上夜空，粉紫色的光穿过窗帘缝隙，照亮了桌上的准考证。'),
            ],
            'winLines': [
                '我们赢了！做题王，标准答案很了不起，但敢一次次修改自己的错误更了不起。',
                '烟花还没散呢。今晚不打不相识，明天晚自习，换你坐我旁边一起复盘最后一页错题！',
            ],
            'loseLines': [
                '只差最后一口气……不过你看见了吗，我已经能把他的速度逼出来了，下一局一定翻盘。',
                '灯还亮着，烟花也还会再升起来。先喘口气，整理好错题本，我们再向他递一次挑战书。',
            ],
            'rewardTitle': '烟花之约 · 做题王挑战者',
        },
    ]


_TOPIC_RULES = [
    ('工会与党建经费', ('工会', '党费', '党建', '职工活动', '工会经费')),
    ('税费与申报', ('税费', '税务', '税收', '国税', '纳税', '增值税', '所得税', '代扣代缴', '消费税', '印花税', '减税', '退税', '办税')),
    ('采购与维修', ('采购', '维修', '维保', '招标', '投标', '定点', '验收')),
    ('预算编制', ('预算', '决算')),
    ('教育收费与价格', ('教育收费', '学费', '住宿费', '价格', '收费', '发改')),
    ('报销与票据', ('报销', '票据', '差旅', '凭证', '车票')),
    ('会计职责与内控', ('会计', '内控', '内部控制', '互查', '稽核', '出纳', '财务职责')),
    ('资产与装备', ('资产', '装备', '办公设备', '设备', '盘点', '清查')),
]


def normalize_topic(topic):
    text = '' if topic is None else str(topic).strip()
    if not text:
        return '其他制度考点'
    for name, keywords in _TOPIC_RULES:
        if any(key in text for key in keywords):
            return name
    cleaned = re.sub(r'（[^（）]*）', '', text)
    cleaned = re.sub(r'〔\d{4}〕', '', cleaned)
    cleaned = re.sub(r'\s+', '', cleaned).replace('|', '').strip('：:；;，,。')
    if not cleaned:
        return '其他制度考点'
    return cleaned[:16]


_EXPECTED_COUNTS = {
    'accounting_finance': 36,
    'speed_logic': 28,
    'world_capital': 24,
    'world_flag': 24,
    'world_trivia': 24,
}

_CACHE = None
_CATALOG_CACHE = None
_CHAPTERS_CACHE = None


def _validate_built(built_packs, built_chapters):
    assert [p['id'] for p in built_packs] == list(_EXPECTED_COUNTS)
    assert {p['id']: len(p['questions']) for p in built_packs} == _EXPECTED_COUNTS
    all_q = [q for p in built_packs for q in p['questions']]
    assert len(all_q) == 136
    assert len({q['uid'] for q in all_q}) == 136
    bounds = {'判断': (15, 22), '单选': (22, 35), '多选': (35, 50), '填空': (25, 40)}
    single_letters = {}
    multi_sets = set()
    non_flag_stems = []
    for p in built_packs:
        assert {'id', 'title', 'subtitle', 'scopeLabel', 'icon', 'tags', 'questions'} == set(p)
        for q in p['questions']:
            cleaned = bank.clean_question(q)
            assert all(q[k] == cleaned[k] for k in bank.FIELDS)
            assert q['rubric'] == cleaned['rubric']
            assert q['uid'] == question_uid(q)
            assert isinstance(q['difficulty'], int) and q['difficulty'] in (1, 2, 3)
            assert q['category'] and '|' not in q['stem'] + q['note'] + q['topic']
            assert not re.search(r'〔\d{4}〕\d+号', q['source'])
            if q['type'] == '简答':
                raise AssertionError('内置题库不含简答题')
            elif q['type'] == '填空':
                assert q['answer']
                for alt in q['answer'].split('~'):
                    assert alt.strip() and bank.grade(q, alt)[0] == q['points']
            else:
                assert bank.grade(q, q['answer'])[0] == q['points']
            if q['type'] in ('单选', '多选'):
                assert len(q['options']) == 4 and len(set(q['options'])) == 4
                assert all('/' not in o and '~' not in o for o in q['options'])
            if q['type'] == '多选':
                assert 0 <= q['partial'] < q['points']
                multi_sets.add(q['answer'])
            elif q['type'] == '单选':
                single_letters[q['answer']] = single_letters.get(q['answer'], 0) + 1
            assert q['points'] == 10 and 15 <= len(q['note']) <= 90
            lo, hi = bounds[q['type']]
            assert lo <= q['seconds'] <= hi
            if q['flag']:
                assert re.fullmatch(r'[0-9a-f]{12}', q['flag'])
            else:
                assert q['flag'] == ''
            if p['id'] != 'world_flag':
                non_flag_stems.append(q['stem'])
    assert all(q['type'] != '简答' for q in all_q)
    assert all('自编' in q['source'] or '公开' in q['source'] for q in all_q)
    acc_cats = {q['category'] for q in built_packs[0]['questions']}
    assert 5 <= len(acc_cats) <= 8
    assert len(non_flag_stems) == len(set(non_flag_stems))
    assert len(multi_sets) >= 8
    total_single = sum(single_letters.values())
    for ch in 'ABCD':
        assert 0.15 < single_letters.get(ch, 0) / total_single < 0.40
    trivia_cats = {}
    for q in built_packs[4]['questions']:
        trivia_cats[q['category']] = trivia_cats.get(q['category'], 0) + 1
    assert trivia_cats == {'科学常识': 8, '历史常识': 8, '体育常识': 8}

    assert [c['id'] for c in built_chapters] == [f'ch{i}' for i in range(1, 6)]
    for i, ch in enumerate(built_chapters):
        assert ch['unlockRequires'] == (None if i == 0 else f'ch{i}')
        assert ch['count'] == 5 and 3 <= len(ch['intro']) <= 4
        assert len(ch['winLines']) == 2 and len(ch['loseLines']) == 2
        assert 85 <= ch['boss']['hp'] <= 125 and 11 <= ch['boss']['power'] <= 16
        assert 0.7 <= ch['boss']['speedRatio'] <= 1.4 and 1100 <= ch['boss']['rating'] <= 1580
        for line in ch['intro']:
            assert 30 <= len(line['text']) <= 75, (ch['id'], len(line['text']), line['text'])
        pool = _filter_questions(built_packs, ch['packIds'], ch['categories'])
        assert sum(1 for q in pool if q['type'] != '简答') >= 12

    blob = json.dumps({'packs': built_packs, 'chapters': built_chapters}, ensure_ascii=False, allow_nan=False)
    for token in _FORBIDDEN_TOKENS:
        assert token not in blob, token
    assert '|' not in ''.join(q['source'] for q in all_q)


def _filter_questions(built_packs, pack_ids=None, categories=None):
    by_id = {p['id']: p for p in built_packs}
    if pack_ids is None:
        selected_ids = [p['id'] for p in built_packs]
    elif isinstance(pack_ids, str):
        selected_ids = [pack_ids]
    else:
        selected_ids = []
        for pid in pack_ids:
            if pid not in by_id:
                raise ValueError(f'未知题库包: {pid}')
            if pid not in selected_ids:
                selected_ids.append(pid)
    for pid in selected_ids:
        if pid not in by_id:
            raise ValueError(f'未知题库包: {pid}')
    if categories is None:
        cat_set = None
    elif isinstance(categories, str):
        cat_set = {categories}
    else:
        cat_set = set(categories)
    out = []
    for pid in selected_ids:
        for q in by_id[pid]['questions']:
            if cat_set is None or q['category'] in cat_set:
                out.append(q)
    return out


def _ensure_cache():
    global _CACHE, _CATALOG_CACHE, _CHAPTERS_CACHE
    if _CACHE is None:
        built_packs = []
        builders = [
            _build_accounting_finance,
            _build_speed_logic,
            _build_world_capital,
            _build_world_flag,
            _build_world_trivia,
        ]
        for meta, fn in zip(_PACK_META, builders):
            pack = copy.deepcopy(meta)
            pack['questions'] = fn()
            built_packs.append(pack)
        built_chapters = _build_chapters()
        _validate_built(built_packs, built_chapters)

        catalog = []
        for pack in built_packs:
            counts = {}
            rated = 0
            for q in pack['questions']:
                counts[q['category']] = counts.get(q['category'], 0) + 1
                if q['type'] in ('单选', '多选', '判断', '填空') and q['answer']:
                    rated += 1
            catalog.append({
                'id': pack['id'],
                'title': pack['title'],
                'subtitle': pack['subtitle'],
                'scopeLabel': pack['scopeLabel'],
                'icon': pack['icon'],
                'tags': list(pack['tags']),
                'questionCount': len(pack['questions']),
                'categories': [{'name': k, 'count': v} for k, v in counts.items()],
                'ratedCount': rated,
            })
        _CACHE = built_packs
        _CATALOG_CACHE = catalog
        _CHAPTERS_CACHE = built_chapters
    return _CACHE


def packs():
    _ensure_cache()
    return copy.deepcopy(_CACHE)


def pack_catalog():
    _ensure_cache()
    return copy.deepcopy(_CATALOG_CACHE)


def get_questions(pack_ids=None, categories=None):
    _ensure_cache()
    return copy.deepcopy(_filter_questions(_CACHE, pack_ids, categories))


def get_pack(pack_id):
    _ensure_cache()
    for pack in _CACHE:
        if pack['id'] == pack_id:
            return copy.deepcopy(pack)
    raise ValueError(f'未知题库包: {pack_id}')


def chapters():
    _ensure_cache()
    return copy.deepcopy(_CHAPTERS_CACHE)
