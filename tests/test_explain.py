import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from server import Store


class Explanations(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.wiki = self.root / 'wiki'
        self.wiki.mkdir()
        bound = patch('server.WIKI', self.wiki)
        bound.start()
        self.addCleanup(bound.stop)
        self.store = Store(self.root / 'test.db')
        self.q = dict(type='多选', stem='交接时应做什么？', topic='交接', points=2,
                      source='校办〔2026〕1号第十条', options=['复核', '转发', '登记'], answer='AC')

    def create(self, prior='1|AB|没把握'):
        result = self.store.call(dict(action='create', text=json.dumps([self.q]), prior=prior,
                                      name='交接检查', goal=2, limit=1))
        self.project = result['id']
        return result

    def explain(self, **params):
        return self.store.call(dict(action='explain', id=self.project, index=0) | params)

    def test_article_is_exact_and_read_only(self):
        (self.wiki / '校办〔2026〕1号.md').write_text(
            '第十一条 交接时不转发。\n第十条 交接时复核并登记。\n第二十条 另行通知。', 'utf8')
        (self.wiki / '校办〔2026〕11号.md').write_text('第十条 交接时转发。', 'utf8')
        before = self.create()
        data = self.explain()
        self.assertEqual(data['evidence'][0]['kind'], 'Wiki 摘要')
        self.assertEqual(data['evidence'][0]['text'], '第十条 交接时复核并登记。')
        self.assertNotIn('转发。', str(data['evidence']))
        after = self.store.call(dict(action='load', id=self.project))
        self.assertEqual((after['rev'], after['attempts']), (before['rev'], before['attempts']))

    def test_missing_document_and_manual_search(self):
        (self.wiki / '校办〔2025〕1号.md').write_text('第十条 交接时转发。', 'utf8')
        self.create()
        self.assertEqual(self.explain()['evidence'], [])
        data = self.explain(query='交接')
        self.assertIn('转发', data['evidence'][0]['text'])
        with self.assertRaises(ValueError):
            self.explain(library='../')

    def test_pdf_is_scoped_to_document_page_and_library(self):
        other = self.root / '第二库' / 'wiki'
        other.mkdir(parents=True)
        text = ('## PDF 第 1 页 · 文字层\n\n[查看原页](u)\n\n交接第一条。\n'
                '## PDF 第 2 页 · OCR · 待核\n\n[查看原页](u)\n\n交接要复核。')
        (other / '讲义.md').write_text(text, 'utf8')
        (self.wiki / '讲义.md').write_text('交接在另一个库。', 'utf8')
        library = self.store.call(dict(action='wiki_create', path=str(other)))
        self.q.update(source='第二库 · 讲义.md · PDF 第 2 页 · OCR · 待核',
                      type='填空', stem='交接要______。', answer='复核')
        self.create('1|复核|很确定')
        data = self.explain()
        self.assertEqual(data['library'], library['id'])
        row = data['evidence'][0]
        self.assertIn('OCR', row['kind'])
        self.assertEqual((row['page'], row['text']), (2, '交接要复核。'))
        self.assertIn('复核', data['explanation'])
        (other / '讲义.md').write_text(text.split('## PDF 第 2')[0], 'utf8')
        self.assertEqual(self.explain()['evidence'], [])

    def test_answer_protection(self):
        self.create()
        for index in (-1, True, 1, '0'):
            with self.assertRaises(ValueError):
                self.explain(index=index)
        self.store.call(dict(action='start', mode='模考', id=self.project, rev=0, key='start'))
        with self.assertRaisesRegex(ValueError, '交卷'):
            self.explain()

    def test_review_is_bound_to_question_and_current_evidence(self):
        from explain import question_key
        p = self.wiki / '制度.md'
        p.write_text('交接时复核和转发。', 'utf8')
        card = dict(explanation='核对交接对象。', issue='C 与原文冲突', choices={'C': '登记有争议'},
                    evidence=[dict(file='制度.md', text='交接时复核和转发。', kind='Wiki 摘要')])
        path = self.root / 'test.explanations.json'
        path.write_text(json.dumps({question_key(self.q): card}), 'utf8')
        self.create()
        self.assertEqual(self.explain()['issue'], card['issue'])
        self.assertEqual(self.explain()['choices'], card['choices'])
        p.write_text('已修订。', 'utf8')
        self.assertIn('变化', self.explain()['issue'])
        self.assertNotIn('交接时复核和转发。', str(self.explain()['evidence']))
        self.q['answer'] = 'AB'
        self.create()
        self.assertNotIn('冲突', self.explain()['issue'])
        self.assertEqual(self.explain()['choices'], {})

    def test_no_answered_attempt(self):
        self.create('')
        with self.assertRaises(ValueError):
            self.explain()
        self.store.call(dict(action='start', mode='独立', pick=0, id=self.project, rev=0, key='begin'))
        self.store.call(dict(action='skip', id=self.project, rev=1, key='skip'))
        with self.assertRaises(ValueError):
            self.explain()

    def test_original_is_bound_to_the_reviewed_file_and_answer(self):
        from explain import question_key
        raw = self.root / 'raw'
        raw.mkdir()
        bound_raw = patch('server.RAW', raw)
        bound_raw.start()
        self.addCleanup(bound_raw.stop)
        pdf = raw / '细则.pdf'
        pdf.write_bytes(b'%PDF-1.7\nexample')
        digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
        evidence = dict(raw_pdf=pdf.name, page=2, digest=digest, kind='PDF 原件摘录', text='交接')
        path = self.root / 'test.explanations.json'
        path.write_text(json.dumps({question_key(self.q): dict(evidence=[evidence])}), 'utf8')
        self.create()
        row = self.explain()['evidence'][0]
        self.assertNotIn('raw_pdf', row)
        self.assertEqual(row['digest'], digest)
        with self.store.review_pdf(self.project, 0, digest) as stream:
            self.assertEqual(stream.read(), pdf.read_bytes())
        with self.assertRaises(ValueError):
            self.store.review_pdf(self.project, 0, 'not-in-card')
        pdf.write_bytes(b'%PDF-1.7\nchanged')
        with self.assertRaises(ValueError):
            self.store.review_pdf(self.project, 0, digest)
        self.store.call(dict(action='start', mode='模考', id=self.project, rev=0, key='start'))
        with self.assertRaisesRegex(ValueError, '交卷'):
            self.store.review_pdf(self.project, 0, digest)

    def test_fill_blank_prefers_exact_line_instead_of_topic(self):
        self.q.update(type='填空', answer='登记', source='交接.md', topic='交接',
                      stem='移交前先______姓名。')
        (self.wiki / '交接.md').write_text('交接记录\n移交前先登记姓名。\n交接记录已存档。', 'utf8')
        self.create('1|复核|没把握')
        self.assertEqual([r['text'] for r in self.explain()['evidence']], ['移交前先登记姓名。'])

    def test_wording_conflict_is_not_silently_graded_as_proof(self):
        self.q.update(type='单选', stem='交接记录保存（　）年。', options=['1', '3'], answer='A')
        (self.wiki / '校办〔2026〕1号.md').write_text('第十条 交接记录保存3年。', 'utf8')
        before = self.create('1|B|很确定')
        data = self.explain()
        self.assertIn('B', data['issue'])
        self.assertIn('保存3年', data['explanation'])
        self.assertEqual(before['attempts'][0]['reference'], 'A')
        self.assertEqual(self.store.call(dict(action='load', id=self.project))['attempts'][0]['score'], 0)

    def test_different_clause_number_and_empty_topic_are_not_proof(self):
        self.q.update(source='校办[2026]1号第10条', topic='未分类')
        (self.wiki / '校办〔2026〕1号.md').write_text(
            '第十条 交接时复核并登记。\n第十一条 交接时转发。', 'utf8')
        self.create()
        data = self.explain()
        self.assertEqual([r['text'] for r in data['evidence']], ['第十条 交接时复核并登记。'])
        self.assertIn('复核', data['choices']['A'])
        self.assertNotIn('B', data['choices'])

    def test_short_numeric_option_does_not_pull_in_unrelated_pages(self):
        self.q.update(type='单选', stem='交接记录保存（　）年。', topic='未分类',
                      source='', options=['10', '30'], answer='A')
        (self.wiki / '报销.md').write_text('餐费限制为 30 元，车费 10 元。', 'utf8')
        self.create('1|B|很确定')
        self.assertEqual(self.explain()['evidence'], [])
