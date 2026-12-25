import copy
import hashlib
import json
import re
import unittest
from collections import Counter
from pathlib import Path
import xml.etree.ElementTree as ET

import bank


ROOT = Path(__file__).resolve().parents[1]
EXPECTED_COUNTS = {
    'accounting_finance': 36,
    'speed_logic': 28,
    'world_capital': 24,
    'world_flag': 24,
    'world_trivia': 24,
}
FLAG_COUNTRIES = [
    '法国', '德国', '意大利', '日本', '中国', '加拿大', '英国', '美国',
    '韩国', '瑞士', '瑞典', '挪威', '芬兰', '丹麦', '比利时', '爱尔兰',
    '荷兰', '俄罗斯', '乌克兰', '波兰', '印度尼西亚', '希腊', '奥地利', '捷克',
]
FORBIDDEN_TEXT = ('大阪', '春日步', '阿滋漫画', 'Red and Blue', '30%', 'Xin8a', 'bilibili')


def flag_code(country):
    return hashlib.sha256(f'exam-duel-flag:{country}'.encode('utf-8')).hexdigest()[:12]


def question_uid(q):
    payload = json.dumps(
        [q['type'], q['stem'], q['options'], q['answer'], q['source']],
        ensure_ascii=False,
    ).encode('utf-8')
    return hashlib.sha256(payload).hexdigest()[:24]


class PackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import question_packs
        cls.qp = question_packs
        cls.packs = question_packs.packs()
        cls.all_q = [q for p in cls.packs for q in p['questions']]

    def test_01_exact_pack_counts_and_catalog_shape(self):
        self.assertEqual([p['id'] for p in self.packs], list(EXPECTED_COUNTS))
        self.assertEqual({p['id']: len(p['questions']) for p in self.packs}, EXPECTED_COUNTS)
        self.assertEqual(len(self.all_q), 136)
        catalog = self.qp.pack_catalog()
        self.assertEqual(len(catalog), 5)
        for item, pack in zip(catalog, self.packs):
            self.assertEqual(
                set(item),
                {'id', 'title', 'subtitle', 'scopeLabel', 'icon', 'tags', 'questionCount', 'categories', 'ratedCount'},
            )
            self.assertEqual(item['questionCount'], len(pack['questions']))
            self.assertEqual(sum(c['count'] for c in item['categories']), item['questionCount'])
            expected_rated = sum(
                1 for q in pack['questions']
                if q['type'] in ('单选', '多选', '判断', '填空') and q['answer']
            )
            self.assertEqual(item['ratedCount'], expected_rated)
            blob = json.dumps(item, ensure_ascii=False)
            for forbidden_key in ('"answer"', '"note"', '"source"', '"rubric"'):
                self.assertNotIn(forbidden_key, blob)
        for pack in self.packs:
            self.assertTrue(pack['title'] and pack['subtitle'] and pack['scopeLabel'] and pack['icon'])
            self.assertIsInstance(pack['tags'], list) and self.assertGreaterEqual(len(pack['tags']), 2)

    def test_02_every_question_clean_and_full_credit_answer(self):
        short_notes = []
        non_simple = 0
        for pack in self.packs:
            for q in pack['questions']:
                with self.subTest(pack=pack['id'], stem=q['stem'][:30]):
                    cleaned = bank.clean_question(q)
                    for field in bank.FIELDS:
                        self.assertEqual(q[field], cleaned[field])
                    self.assertEqual(q['rubric'], cleaned['rubric'])
                    if q['type'] == '简答':
                        self.fail('内置题库不应含简答题')
                    else:
                        non_simple += 1
                        self.assertTrue(q['answer'])
                        if q['type'] == '填空':
                            for alt in q['answer'].split('~'):
                                self.assertTrue(alt.strip())
                                self.assertEqual(bank.grade(q, alt)[0], q['points'])
                        else:
                            score, _ = bank.grade(q, q['answer'])
                            self.assertEqual(score, q['points'])
                        self.assertEqual(q['points'], 10)
                        self.assertTrue(15 <= len(q['note']) <= 90, (len(q['note']), q['note']))
                        if len(q['note']) < 15:
                            short_notes.append(q['note'])
        self.assertEqual(non_simple, 136)
        self.assertEqual(short_notes, [])
        self.assertEqual(
            sum(1 for q in self.all_q if q['type'] == '简答'),
            0,
        )
        for q in self.packs[0]['questions']:
            self.assertEqual(q['source'], '会计与财管基础自编题（非真题）')

    def test_03_no_workspace_or_original_project_coupling(self):
        # 与用户工作区解耦：不得再暴露原项目题包或工作区专属口径。
        for removed in ('flow_drill', 'unit_classic'):
            with self.assertRaises(ValueError):
                self.qp.get_pack(removed)
            with self.assertRaises(ValueError):
                self.qp.get_questions([removed])
        blob = json.dumps({'packs': self.packs, 'chapters': self.qp.chapters()}, ensure_ascii=False)
        for token in ('校园财务演练', '原项目演练卷', '原项目演练', '工作区',
                      '浙总工发', '杭发改', '装备中心', '疗休养', '非现实政策口径'):
            self.assertNotIn(token, blob, token)
        sources = {q['source'] for q in self.all_q}
        for source in sources:
            self.assertRegex(source, r'自编|公开')

    def test_04_options_unique_and_positions_balanced(self):
        single_letters = Counter()
        multi_answers = set()
        for q in self.all_q:
            self.assertNotIn('|', q['stem'] + q['note'] + q['topic'])
            if q['type'] in ('单选', '多选'):
                self.assertEqual(len(q['options']), 4, q)
                self.assertEqual(len(set(q['options'])), 4, q['options'])
                for opt in q['options']:
                    self.assertNotIn('/', opt)
                    self.assertNotIn('~', opt)
                self.assertTrue(set(q['answer']) <= set(bank.LABELS[:4]))
            elif q['type'] == '判断':
                self.assertEqual(q['options'], ['对', '错'])
                self.assertIn(q['answer'], ('对', '错'))
            if q['type'] == '单选':
                single_letters[q['answer']] += 1
            elif q['type'] == '多选':
                multi_answers.add(q['answer'])
                if 'uid' in q and q['partial']:
                    self.assertLess(q['partial'], q['points'])
        total_single = sum(single_letters.values())
        for letter in 'ABCD':
            share = single_letters[letter] / total_single
            self.assertGreater(share, 0.15, (letter, single_letters))
            self.assertLess(share, 0.40, (letter, single_letters))
        self.assertGreaterEqual(len(multi_answers), 8, multi_answers)

    def test_05_uids_unique_metadata_valid_and_no_policy_fakes(self):
        uids = [q['uid'] for q in self.all_q]
        self.assertEqual(len(set(uids)), 136)
        for q in self.all_q:
            self.assertRegex(q['uid'], r'^[0-9a-f]{24}$')
            self.assertEqual(q['uid'], question_uid(q))
            self.assertIsInstance(q['category'], str) and self.assertTrue(q['category'])
            self.assertIn(q['difficulty'], (1, 2, 3)) and type(q['difficulty']) is int
            if q['flag']:
                self.assertRegex(q['flag'], r'^[0-9a-f]{12}$')
            self.assertIsInstance(q['rubric'], list)
        for q in self.all_q:
            self.assertNotRegex(q['stem'], r'〔\d{4}〕\d+号')
            self.assertNotRegex(q['source'], r'〔\d{4}〕\d+号')
        text_blob = json.dumps(self.all_q, ensure_ascii=False)
        for token in FORBIDDEN_TEXT:
            self.assertNotIn(token, text_blob)

    def test_06_seconds_and_partial_ranges(self):
        bounds = {'判断': (15, 22), '单选': (22, 35), '多选': (35, 50), '填空': (25, 40)}
        for q in self.all_q:
            if q['type'] in bounds:
                low, high = bounds[q['type']]
                self.assertTrue(low <= q['seconds'] <= high, (q['seconds'], q['stem'][:20]))
            if q['type'] == '多选':
                self.assertTrue(0 <= q['partial'] < q['points'])

    def test_07_pipe_and_json_roundtrip_compatible_with_bank_parser(self):
        rows = []
        for q in self.all_q:
            rows.append('|'.join([
                q['type'], q['topic'], str(int(q['points'])), q['stem'],
                '/'.join(q['options']), q['answer'], q['note'], str(q['seconds']), q['source'], str(int(q['partial'])),
            ]))
        parsed = bank.parse_paper('\n'.join(rows))
        self.assertEqual(len(parsed), len(self.all_q))
        for src, dst in zip(self.all_q, parsed):
            self.assertEqual(src['stem'], dst['stem'])
            self.assertEqual(src['options'], dst['options'])
            self.assertEqual(src['answer'], dst['answer'])
            self.assertEqual(src['points'], dst['points'])
        json_parsed = bank.parse_paper(json.dumps([{k: q[k] for k in bank.FIELDS} for q in self.all_q], ensure_ascii=False))
        self.assertEqual(len(json_parsed), 136)

    def test_08_pack_api_filtering_and_deep_copy_isolation(self):
        subset = self.qp.get_questions(['world_flag', 'speed_logic'])
        self.assertEqual(len(subset), 52)
        cats = subset[0]['category']
        filtered = self.qp.get_questions(categories=[cats])
        self.assertTrue(filtered)
        self.assertTrue(all(q['category'] == cats for q in filtered))
        with self.assertRaises(ValueError):
            self.qp.get_questions(['not_a_pack'])
        with self.assertRaises(ValueError):
            self.qp.get_pack('missing_pack')
        mutated = self.qp.packs()
        mutated[0]['questions'][0]['stem'] = '被外部篡改'
        mutated[0]['tags'].append('坏标签')
        self.assertNotEqual(self.qp.get_pack('accounting_finance')['questions'][0]['stem'], '被外部篡改')
        fresh = self.qp.get_pack('world_flag')
        fresh['questions'][0]['options'].append('假国家')
        self.assertEqual(len(self.qp.get_pack('world_flag')['questions'][0]['options']), 4)
        acc_cats = {q['category'] for q in self.qp.get_pack('accounting_finance')['questions']}
        self.assertTrue(5 <= len(acc_cats) <= 8, acc_cats)

    def test_09_chapters_contract_and_story_rules(self):
        chapters = self.qp.chapters()
        self.assertEqual([c['id'] for c in chapters], [f'ch{i}' for i in range(1, 6)])
        known_packs = set(EXPECTED_COUNTS)
        all_packs = set(EXPECTED_COUNTS)
        for index, ch in enumerate(chapters):
            with self.subTest(ch=ch['id']):
                self.assertEqual(
                    set(ch),
                    {
                        'id', 'index', 'title', 'subtitle', 'packIds', 'categories', 'count',
                        'difficulty', 'boss', 'unlockRequires', 'intro', 'winLines', 'loseLines', 'rewardTitle',
                    },
                )
                self.assertEqual(ch['index'], index + 1)
                self.assertEqual(ch['unlockRequires'], None if index == 0 else f'ch{index}')
                self.assertEqual(ch['count'], 5)
                self.assertTrue(set(ch['packIds']) <= known_packs and ch['packIds'])
                self.assertIsInstance(ch['boss']['name'], str) and ch['boss']['name']
                self.assertTrue(85 <= ch['boss']['hp'] <= 125)
                self.assertTrue(11 <= ch['boss']['power'] <= 16)
                self.assertTrue(0.7 <= ch['boss']['speedRatio'] <= 1.4)
                self.assertTrue(1100 <= ch['boss']['rating'] <= 1580)
                self.assertTrue(3 <= len(ch['intro']) <= 4)
                for line in ch['intro']:
                    self.assertIn(line['side'], ('girl', 'boss', 'narrator'))
                    self.assertIn(line['speaker'], ('小桃', '做题王', '旁白'))
                    self.assertTrue(30 <= len(line['text']) <= 75, (len(line['text']), line['text']))
                self.assertEqual(len(ch['winLines']), 2)
                self.assertEqual(len(ch['loseLines']), 2)
                pool = self.qp.get_questions(ch['packIds'], ch['categories'])
                eligible = [q for q in pool if q['type'] != '简答']
                self.assertGreaterEqual(len(eligible), 12, ch['id'])
        self.assertEqual(chapters[0]['difficulty'], 'easy')
        self.assertEqual(chapters[0]['packIds'], ['speed_logic'])
        self.assertEqual(chapters[1]['packIds'], ['accounting_finance'])
        self.assertEqual(chapters[2]['packIds'], ['accounting_finance', 'speed_logic'])
        self.assertEqual(chapters[3]['packIds'], ['world_capital', 'world_flag', 'world_trivia'])
        self.assertEqual(set(chapters[4]['packIds']), all_packs)
        self.assertEqual(chapters[4]['difficulty'], 'hard')
        self.assertEqual(chapters[4]['boss']['hp'], 125)
        chapters[0]['intro'][0]['text'] = '外部篡改'
        self.assertNotEqual(self.qp.chapters()[0]['intro'][0]['text'], '外部篡改')
        story_blob = json.dumps(chapters, ensure_ascii=False)
        for token in FORBIDDEN_TEXT + ('闭眼复盘十分钟错题', '玻璃发生镜面反射'):
            self.assertNotIn(token, story_blob)

    def test_10_normalize_topic_categories(self):
        cases = {
            '报销手册（工会经费）': '工会与党建经费',
            '党费收缴规定': '工会与党建经费',
            '职工活动经费管理': '工会与党建经费',
            '境内单位代扣代缴自然人增值税（税务宣传）': '税费与申报',
            '税务申报表填写说明': '税费与申报',
            '2027采购、维修项目申报': '采购与维修',
            '定点采购目录调整说明': '采购与维修',
            '2027年预算编制课件': '预算编制',
            '2026学年教育收费工作通知': '教育收费与价格',
            '收费公示与价格备案': '教育收费与价格',
            '差旅费报销手册': '报销与票据',
            '票据管理（电子票据）': '报销与票据',
            '会计工作职责；2026-11行政互查反馈': '会计职责与内控',
            '会计工作清单': '会计职责与内控',
            '固定资产登记与装备验收': '采购与维修',
            '办公设备与资产管理细则': '资产与装备',
            '资产清查盘点制度': '资产与装备',
        }
        for raw, expected in cases.items():
            self.assertEqual(self.qp.normalize_topic(raw), expected, raw)
        short = self.qp.normalize_topic('某单位〔2016〕23号')
        self.assertTrue(1 <= len(short) <= 16)
        noisy = self.qp.normalize_topic('这是一个非常非常长的未识别制度专题名称括号说明（内部补充备注）后面还有尾巴')
        self.assertTrue(1 <= len(noisy) <= 16, noisy)
        self.assertEqual(self.qp.normalize_topic(''), '其他制度考点')
        self.assertEqual(self.qp.normalize_topic(None), '其他制度考点')

    def test_11_flag_files_exact_hashes_svg_safety_and_viewbox(self):
        flags_dir = ROOT / 'web' / 'assets' / 'flags'
        expected_files = {flag_code(c) + '.svg' for c in FLAG_COUNTRIES}
        actual_files = {p.name for p in flags_dir.glob('*.svg')}
        self.assertEqual(actual_files, expected_files)
        ns = {'s': 'http://www.w3.org/2000/svg'}
        for country in FLAG_COUNTRIES:
            path = flags_dir / f'{flag_code(country)}.svg'
            raw = path.read_text(encoding='utf-8')
            self.assertLess(path.stat().st_size, 16000)
            self.assertIn('xmlns="http://www.w3.org/2000/svg"', raw)
            self.assertNotIn('<script', raw.lower())
            self.assertNotIn('<text', raw.lower())
            self.assertNotIn('href=', raw.lower())
            self.assertNotIn('http://', raw.replace('http://www.w3.org/2000/svg', ''))
            self.assertNotIn('https://', raw)
            root = ET.fromstring(raw)
            expected_view = '0 0 400 400' if country == '瑞士' else '0 0 600 400'
            self.assertEqual(root.attrib.get('viewBox'), expected_view, country)
            for elem in root.iter():
                for attr in elem.attrib:
                    self.assertFalse(attr.lower().startswith('on'), (country, attr))
                self.assertFalse(elem.tag.endswith('script'))
            shapes = list(root.findall('.//s:rect', ns)) + list(root.findall('.//s:path', ns)) + list(root.findall('.//s:polygon', ns)) + list(root.findall('.//s:circle', ns))
            self.assertGreaterEqual(len(shapes), 1, country)
        for name in expected_files:
            stem = name[:-4]
            self.assertRegex(stem, r'^[0-9a-f]{12}$')

    def test_12_flag_questions_mapping_and_no_name_leak(self):
        flag_qs = self.qp.get_pack('world_flag')['questions']
        self.assertEqual(len(flag_qs), 24)
        self.assertEqual({q['flag'] for q in flag_qs}, {flag_code(c) for c in FLAG_COUNTRIES})
        code_to_country = {flag_code(c): c for c in FLAG_COUNTRIES}
        letters = Counter()
        for q in flag_qs:
            self.assertEqual(q['type'], '单选')
            correct_country = code_to_country[q['flag']]
            self.assertNotIn(correct_country, q['stem'])
            idx = bank.LABELS.index(q['answer'])
            self.assertEqual(q['options'][idx], correct_country)
            self.assertTrue(set(q['options']) <= set(FLAG_COUNTRIES))
            letters[q['answer']] += 1
        for letter in 'ABCD':
            self.assertGreaterEqual(letters[letter], 4, letters)

    def test_13_trivia_and_geography_fact_spot_checks(self):
        by_stem = {}
        for pack_id in ('world_capital', 'accounting_finance', 'speed_logic', 'world_trivia'):
            for q in self.qp.get_pack(pack_id)['questions']:
                by_stem[q['stem']] = q
        self.assertEqual(len(by_stem), 24 + 36 + 28 + 24)
        expected_facts = {
            '澳大利亚的首都是哪座城市？': '堪培拉',
            '加拿大的首都是哪座城市？': '渥太华',
            '土耳其的首都是哪座城市？': '安卡拉',
            '巴西的首都是哪座城市？': '巴西利亚',
        }
        for stem, expected in expected_facts.items():
            if stem in by_stem:
                q = by_stem[stem]
                self.assertEqual(q['options'][bank.LABELS.index(q['answer'])], expected)
        cap_blob = json.dumps(self.qp.get_pack('world_capital')['questions'], ensure_ascii=False)
        self.assertIn('堪培拉', cap_blob)
        self.assertNotIn('悉尼', ''.join(
            q['options'][bank.LABELS.index(q['answer'])]
            for q in self.qp.get_pack('world_capital')['questions']
            if q['type'] == '单选'
        ))

    def test_14_arithmetic_spot_checks_independent_recomputation(self):
        # 独立重算若干核心公式，确保程序生成的答案与题干数字一致而非错位。
        found_margin = []
        found_equation = []
        for q in self.qp.get_pack('accounting_finance')['questions']:
            m = re.search(r'单价\s*(\d+)\s*元，单位变动成本\s*(\d+)\s*元', q['stem'])
            if m and ('单位边际贡献' in q['stem'] or '每件贡献' in q['stem']):
                expected = int(m.group(1)) - int(m.group(2))
                correct_text = q['options'][bank.LABELS.index(q['answer'])] if q['type'] == '单选' else q['answer']
                found_margin.append((expected, correct_text))
            m2 = re.search(r'资产总额\s*(\d+)\s*万元，负债总额\s*(\d+)\s*万元', q['stem'])
            if m2:
                equity = int(m2.group(1)) - int(m2.group(2))
                found_equation.append((equity, q['answer']))
        self.assertGreaterEqual(len(found_margin), 2)
        for expected, text in found_margin:
            self.assertIn(str(expected), text)
        self.assertGreaterEqual(len(found_equation), 1)
        for expected, text in found_equation:
            self.assertIn(str(expected), text)

    def test_15_icon_svg_and_json_serializable(self):
        icon_path = ROOT / 'web' / 'assets' / 'icon.svg'
        raw = icon_path.read_text(encoding='utf-8')
        self.assertIn('xmlns="http://www.w3.org/2000/svg"', raw)
        self.assertNotIn('<script', raw.lower())
        self.assertNotIn('href=', raw.lower())
        root = ET.fromstring(raw)
        self.assertEqual(root.attrib.get('viewBox'), '0 0 64 64')
        encoded = json.dumps({'packs': self.qp.packs(), 'chapters': self.qp.chapters()}, ensure_ascii=False, allow_nan=False)
        self.assertTrue(len(encoded) > 20000)


if __name__ == '__main__':
    unittest.main()
