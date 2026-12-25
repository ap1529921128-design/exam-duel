"""使用自编题生成 Word 包，供解析和浏览器回归复用。"""

from io import BytesIO
import unittest
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

SAMPLE = """业务自测卷
（共5题，满分5分）
一、单项选择题（每题1分，共1分）
1．提交（含附件）应选（　Ｂ　）。
A．纸质/电子　　B．电子
二、多项选择题（每题1.5分，共1.5分。错选、漏选不得分）
2．必选项（　AC　）。(可能要更新）
A．日期
B．签字
C．部门
三、判断题（每题0.5分，共0.5分）
3．可以代办。（　×　）
四、填空题（每题1分，共2分）
4．比例（1–2岁）为＿1：80＿＿＿。
5．费率为＿＿2%＿＿。
参考答案
一、单项选择题
1.B　　2.ABC　　3.×
4.1:80　　5.0.5%
答案依据
1．B——办事指南第一条
2．ABC——办事指南第二条
3．错——办事指南第三条
4．1:80——附表
5．0.5%——附表"""


def package(xml):
    data = BytesIO()
    with ZipFile(data, 'w', ZIP_DEFLATED) as archive:
        archive.writestr('word/document.xml', xml)
    return data.getvalue()


def docx(text=SAMPLE):
    paragraphs = []
    for line in text.splitlines():
        body = escape(line).replace('　　', '</w:t><w:tab/><w:t>')
        body = body.replace('AC　', 'A</w:t></w:r><w:r><w:t>C　')
        paragraphs.append(
            f'<w:p><w:r><w:rPr><w:color w:val="FF0000"/></w:rPr><w:t>{body}</w:t></w:r></w:p>'
        )
    return package(
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:body>' + ''.join(paragraphs) + '</w:body></w:document>'
    )


class WordPaper(unittest.TestCase):
    def setUp(self):
        from word_paper import read_docx

        self.read = read_docx

    def test_originals_are_not_part_of_questions(self):
        data = self.read(docx())
        self.assertEqual(data['title'], '业务自测卷')
        self.assertEqual(data['total'], 5)
        self.assertEqual(data['prior'].splitlines(), ['1|B', '2|AC', '3|错', '4|1：80', '5|2%'])
        items = data['items']
        self.assertEqual([q['points'] for q in items], [1, 1.5, 0.5, 1, 1])
        self.assertEqual([q['answer'] for q in items], ['B', 'ABC', '错', '1:80', '0.5%'])
        self.assertEqual(items[0]['options'], ['纸质/电子', '电子'])
        self.assertEqual(items[0]['stem'], '提交（含附件）应选（　）。')
        self.assertEqual(items[1]['stem'], '必选项（　）。')
        self.assertIn('可能要更新', items[1]['note'])
        self.assertEqual(items[1]['source'], '办事指南第二条')
        self.assertEqual(items[3]['stem'], '比例（1–2岁）为______。')

    def test_gaps_in_answers_are_not_renumbered(self):
        text = (
            SAMPLE.split('答案依据')[0].replace('　AC　', '　').replace('＿1：80＿＿＿', '＿＿＿＿')
        )
        data = self.read(docx(text.replace('2.ABC　　', '')))
        self.assertEqual(data['prior'].splitlines(), ['1|B', '3|错', '5|2%'])
        self.assertEqual(data['items'][1]['answer'], '')
        self.assertEqual(data['items'][2]['answer'], '错')
        self.assertEqual(self.read(docx(text.split('参考答案')[0]))['items'][4]['answer'], '')

    def test_decimal_answer_with_space_and_source_title(self):
        text = SAMPLE.replace('5.0.5%', '5. 0.5%').replace('办事指南第二条', '采购、维修指南第二条')
        data = self.read(docx(text))
        self.assertEqual(data['items'][4]['answer'], '0.5%')
        self.assertEqual(data['items'][1]['topic'], '采购、维修指南')

    def test_unrecognized_sections_are_not_marked_as_previous_kind(self):
        text = SAMPLE.replace('四、填空题', '四、简答题')
        with self.assertRaisesRegex(ValueError, '题型'):
            self.read(docx(text))

    def test_ambiguous_numbering_or_answers_block_import(self):
        for old, new, why in [
            ('3．可以代办', '2．可以代办', '题号'),
            ('2.ABC', '2.AB', '第 2 题'),
            ('1.B', '1.B　　1.B', '重复'),
            ('1.B', '6.B', '题号'),
            ('B．签字', 'D．签字', '选项'),
            ('　AC　', '　AZ　', '第 2 题'),
            ('＿1：80＿＿＿', '＿1＿、＿2＿', '填空'),
            ('共5题', '共6题', '题数'),
            ('满分5分', '满分8分', '分值'),
            ('共1.5分', '共3分', '分值'),
            ('每题1.5分', '每题1.5分，少选得0.5分', '计分'),
        ]:
            with self.subTest(old=old), self.assertRaisesRegex(ValueError, why):
                self.read(docx(SAMPLE.replace(old, new)))

    def test_invalid_or_oversized_package(self):
        for raw in [
            b'PKnot-a-file',
            package('<w:document>'),
            package('<!DOCTYPE bad><bad/>'),
            package(b' ' * 12_000_000),
            docx('随笔\n这是普通文档。'),
        ]:
            with self.subTest(size=len(raw)), self.assertRaises(ValueError):
                self.read(raw)
