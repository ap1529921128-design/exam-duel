"""从有题型标题和连续题号的 Word 文字卷提取题目、原答和卷末答案。"""

from io import BytesIO
from math import isclose
import re
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
import zlib

from bank import LABELS, checked_choice, clean_question, normalize

WORD = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
MAX_FILE = 4_500_000
MAX_XML = 10_000_000
SECTION = re.compile(
    r'^(?:[一二三四五六七八九十\d]+[、.．]\s*)?'
    r'(单项选择|多项选择|单选|多选|判断|填空)题(.*)$'
)
NUMBERED = re.compile(r'^(\d{1,6})[.．、]\s*(.+)$')
OPTION = re.compile(r'(?<!\S)([A-ZＡ-Ｚ])[.．、）)]\s*')
SLOT = re.compile(r'[（(]([A-Za-zＡ-Ｚａ-ｚ,，、;；√✓×对错正确错误是否\s]*)[）)]')
ANNOTATION = re.compile(r'[（(]([^（）()]{0,30}(?:更新|待核|存疑|有疑问)[^（）()]{0,30})[）)]\s*$')
DECIMAL = r'(\d+(?:\.\d+)?)'


def word_lines(data):
    if len(data) > MAX_FILE:
        raise ValueError('Word 试卷请控制在 4.5 MB 以内')
    try:
        with ZipFile(BytesIO(data)) as archive:
            info = archive.getinfo('word/document.xml')
            if info.file_size > MAX_XML or info.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
                raise ValueError('Word 正文过大或压缩格式不受支持，请拆分后重试')
            with archive.open(info) as stream:
                xml = stream.read(MAX_XML + 1)
        if len(xml) > MAX_XML or b'<!DOCTYPE' in xml.replace(b'\x00', b''):
            raise ValueError('Word 文档结构异常，请另存为普通 .docx 后重试')
        root = ET.fromstring(xml)
    except (
        BadZipFile,
        KeyError,
        RuntimeError,
        OSError,
        EOFError,
        zlib.error,
        ET.ParseError,
        LookupError,
        UnicodeError,
    ) as error:
        raise ValueError('无法读取 Word 试卷，请选择完整、未加密的 .docx 文件') from error
    body = root.find(WORD + 'body')
    if body is None:
        raise ValueError('无法读取 Word 正文')
    if any(
        body.find('.//' + WORD + name) is not None
        for name in ('tbl', 'drawing', 'pict', 'ins', 'del', 'object', 'altChunk')
    ):
        raise ValueError('正文含表格、图片、对象或修订，请先整理为普通文字题卷')
    whitespace = {WORD + 'tab': '\t', WORD + 'br': '\n', WORD + 'cr': '\n'}
    lines = []
    for paragraph in body.iter(WORD + 'p'):
        text = ''.join(
            (node.text or '') if node.tag == WORD + 't' else whitespace.get(node.tag, '')
            for node in paragraph.iter()
        )
        lines.extend(line.strip() for line in text.splitlines() if line.strip())
    return lines


def parse_sections(lines):
    preamble, sections, references, sources = [], [], [], []
    output = preamble
    for line in lines:
        heading = normalize(line).rstrip(':')
        if heading in ('参考答案', '标准答案', '答案依据'):
            output = sources if heading == '答案依据' else references
            continue
        match = SECTION.match(line)
        if match:
            if output is references or output is sources:
                continue
            kind, rule = match.groups()
            kind = kind.replace('项选择', '选')
            points = re.search(r'每(?:小)?题\s*' + DECIMAL + r'\s*分', rule)
            if not points:
                raise ValueError(f'{kind}题标题中请注明每题分值')
            output = []
            sections.append((kind, float(points[1]), rule, output))
        elif re.match(r'^(?:[一二三四五六七八九十]+[、.．]\s*)?[\u4e00-\u9fff]{1,10}题[（(]', line):
            raise ValueError('Word 题型支持单选、多选、判断和单空填空，请检查题型标题')
        else:
            output.append(line)
    if not sections:
        raise ValueError('未识别到 Word 题型，请使用“单选题（每题1分）”等标题和连续题号')
    return preamble, sections, references, sources


def question_rows(lines):
    rows = []
    for line in lines:
        match = NUMBERED.match(line)
        if match:
            rows.append((int(match[1]), [match[2]]))
        elif rows:
            rows[-1][1].append(line)
        else:
            raise ValueError('请给每道题标上连续题号，例如“1．题干”')
    if not rows:
        raise ValueError('题型标题后缺少题目，请核对题号')
    return rows


def read_blank(stem):
    marks = list(re.finditer(r'[_＿]+', stem))
    if len(marks) not in (1, 2):
        raise ValueError('请使用单空填空格式，例如“＿＿答案＿＿”')
    value = stem[marks[0].end() : marks[-1].start()].strip()
    if any(ch in value for ch in '|\n'):
        raise ValueError('填空原答含换行或竖线，请核对')
    return stem[: marks[0].start()] + '______' + stem[marks[-1].end() :], value


def read_question(text, kind, points):
    options = []
    if kind in ('单选', '多选'):
        parts = OPTION.split(text)
        text = parts[0].strip()
        for label, option in zip(parts[1::2], parts[2::2]):
            if len(options) >= len(LABELS) or normalize(label).upper() != LABELS[len(options)]:
                raise ValueError('选项须按 A、B、C 顺序排列')
            options.append(option.strip())
    note = ''
    annotation = ANNOTATION.search(text)
    if annotation:
        note = '原卷备注 · ' + annotation[1]
        text = text[: annotation.start()].strip()
    if kind == '填空':
        text, value = read_blank(text)
    else:
        slots = list(SLOT.finditer(text))
        if len(slots) > 1:
            raise ValueError('有多个可能的作答括号，请核对原答')
        value = slots[0][1].strip() if slots else ''
        if value:
            value = checked_choice(value, kind, len(options))
        text = SLOT.sub('（　）', text)
    q = clean_question(dict(type=kind, stem=text, options=options, points=points, note=note))
    return q, value


def answer_rows(lines, basis):
    for line in lines:
        if basis:
            match = NUMBERED.match(line)
            if not match or '——' not in match[2]:
                raise ValueError('答案依据需写成“1．答案——出处”')
            key, source = match[2].split('——', 1)
            yield int(match[1]), key.strip(), source.strip()
        else:
            # 将“5. 0.5%”合为“5.0.5%”，避免把小数的整数部分当作下一题号。
            line = re.sub(r'(?<!\S)(\d{1,6}[.．、])\s+(?=\d+[.．]\d)', r'\1', line)
            parts = re.split(r'(?<!\S)(\d{1,6})[.．、]\s*', line)
            if parts[0] or len(parts) < 3:
                raise ValueError('请核对参考答案的题号和分隔符')
            for label, key in zip(parts[1::2], parts[2::2]):
                yield int(label), key.strip(), ''


def attach_keys(items, lines, basis=False):
    seen = set()
    for index, key, source in answer_rows(lines, basis):
        if not 1 <= index <= len(items) or index in seen:
            raise ValueError(f'答案题号 {index} 重复或超出题目范围')
        seen.add(index)
        q = items[index - 1]
        if key and q['options']:
            try:
                key = checked_choice(key, q['type'], len(q['options']))
            except ValueError as error:
                raise ValueError(f'第 {index} 题参考答案 · {error}') from None
        if q['answer'] and key and normalize(q['answer']) != normalize(key):
            raise ValueError(f'第 {index} 题参考答案和答案依据冲突，请核对原卷')
        q['answer'] = key or q['answer']
        if source:
            q['source'] = source
            q['topic'] = (
                re.split(r'(?<=号)、|第[一二三四五六七八九十百零〇\d]+条', source, 1)[0] or source
            )


def check_totals(rule, count, total):
    expected = re.search(r'共\s*(\d+)\s*题', rule)
    points = re.search(r'(?:满分|共|合计)\s*' + DECIMAL + r'\s*分', rule)
    if expected and int(expected[1]) != count:
        raise ValueError(f'题数与卷面不符，实际识别 {count} 题，标注 {expected[1]} 题')
    if points and not isclose(float(points[1]), total):
        raise ValueError(f'分值与卷面不符，实际合计 {total:g} 分，标注 {points[1]} 分')


def read_docx(data):
    preamble, sections, references, sources = parse_sections(word_lines(data))
    items, prior = [], []
    header = '\n'.join(preamble)
    for kind, points, rule, lines in sections:
        if re.search(
            r'(?:少选|漏选|部分)[^。；\n]{0,10}(?:得|给|计)\s*\d|倒扣|扣分', header + rule
        ):
            raise ValueError('本卷含特殊计分规则，请使用文本或 JSON 指定分值和少选分')
        rows = question_rows(lines)
        check_totals(rule, len(rows), points * len(rows))
        for index, parts in rows:
            if index != len(items) + 1 or index > 5000:
                raise ValueError(f'题号须从 1 连续递增，预期第 {len(items) + 1} 题，读到 {index}')
            try:
                q, value = read_question('\n'.join(parts), kind, points)
            except ValueError as error:
                raise ValueError(f'第 {index} 题 · {error}') from None
            items.append(q)
            if value:
                prior.append(f'{index}|{value}')
    total = sum(q['points'] for q in items)
    check_totals(header, len(items), total)
    attach_keys(items, references)
    attach_keys(items, sources, basis=True)
    title = preamble[0][:100] if preamble else '我的单位考试'
    return dict(title=title, items=items, total=total, prior='\n'.join(prior))
