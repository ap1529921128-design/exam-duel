"""答后从本机资料定位证据。题库答案、独立核对意见和资料摘录各自保留。"""

import hashlib
import json
from pathlib import Path
import re

from bank import normalize

DOCUMENT = re.compile(r'[\u4e00-\u9fff]{1,12}〔\d{4}〕\d+号')
ARTICLE = re.compile(r'第\s*([零〇一二三四五六七八九十百千\d]+)\s*条')
BLANK = re.compile(r'_{2,}|[（(]\s*[）)]')
PDF_PAGE = re.compile(r'^## PDF 第 (\d+) 页 · (.+)$', re.M)


def question_key(q):
    values = [q[k] for k in ('type', 'stem', 'options', 'answer', 'source')]
    if q.get('rubric'):
        values.append(q['rubric'])
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def read_cards(db_path):
    path = db_path.with_suffix('.explanations.json')
    try:
        cards = json.loads(path.read_text('utf-8-sig'))
    except (OSError, ValueError):
        return {}
    if not isinstance(cards, dict):
        return {}
    return {key: card for key, card in cards.items() if isinstance(card, dict)}


def citation(source, libraries):
    """兼容旧版选词题的「库名 · 相对路径 · PDF 第 n 页 · 提取方式」。"""
    suffix = re.search(r' · PDF 第 (\d+) 页(?: · .*)?$', source)
    path = source[:suffix.start()] if suffix else source
    if not path.lower().endswith('.md'):
        return 'default', '', None
    matches = [lib for lib in libraries if path.startswith(lib['name'] + ' · ')]
    if len(matches) > 1:
        return None, '', None
    key = 'default'
    if matches:
        key = matches[0]['id']
        path = path[len(matches[0]['name']) + 3:]
    return key, path, int(suffix[1]) if suffix else None


def pages(text, number):
    parts = list(PDF_PAGE.finditer(text))
    if not parts and number is None:
        yield None, 'Wiki 摘要', text
    for i, heading in enumerate(parts):
        current = int(heading[1])
        if number is not None and number != current:
            continue
        end = parts[i + 1].start() if i + 1 < len(parts) else len(text)
        yield current, 'PDF · ' + heading[2], text[heading.end():end]


def article_numbers(line):
    units = {'十': 10, '百': 100, '千': 1000}
    numbers = set()
    for part in ARTICLE.findall(line):
        total = digit = 0
        for char in part.replace('〇', '零'):
            if char in units:
                total += (digit or 1) * units[char]
                digit = 0
            else:
                digit = digit * 10 + (int(char) if char.isdecimal() else '零一二三四五六七八九'.index(char))
        numbers.add(total + digit)
    return numbers


def segments(body, articles):
    """保留条款标题后的正文和表格。遇到下一条时停止。"""
    heading = ''
    rows = body.splitlines()
    for idx, row in enumerate(rows):
        line = row.strip()
        if not line or line.startswith(('[查看原页]', '[[', '|---')):
            continue
        if line.startswith('#'):
            heading = line.lstrip('# ').strip()
        if articles:
            if not articles.intersection(article_numbers(line)):
                continue
            if line.startswith('#') or ARTICLE.fullmatch(line):
                block = []
                for part in rows[idx + 1:]:
                    if part.startswith('#') or ARTICLE.search(part):
                        break
                    if part.strip():
                        block.append(part.strip())
                    if len(block) >= 8:
                        break
                line = '\n'.join([line, *block])
        elif line.startswith('#'):
            continue
        yield heading, line


def completions(q):
    if q['type'] != '单选' or not BLANK.search(q['stem']):
        return {}
    if len(normalize(BLANK.sub('', q['stem']))) < 5:
        return {}
    return {chr(65 + i): BLANK.sub(lambda _: opt, q['stem']) for i, opt in enumerate(q['options'])}


def locate(q, filenames, read, file, page, query):
    source = q['source']
    articles = set() if query else article_numbers(source)
    brackets = str.maketrans('[]', '〔〕')
    documents = [] if query or file else DOCUMENT.findall(normalize(source).translate(brackets))
    restored = normalize(BLANK.sub(lambda _: q['answer'], q['stem']))
    options = [normalize(sentence) for sentence in completions(q).values()]
    topic = q['topic'] if q['topic'] != '未分类' else ''
    phrases = re.split(r'[\W_]+', q['stem'])
    terms = {normalize(term) for term in [topic, *phrases, *q['options']]
             if len(term) >= 2 and re.search(r'[^\W\d_]', term)}
    needle = normalize(query)
    candidates = []
    for name in filenames:
        title = normalize(Path(name).stem).translate(brackets)
        if documents and not any(doc in title for doc in documents):
            continue
        try:
            text = read(name)
        except (ValueError, OSError):
            continue
        text = re.sub(r'\A---\n.*?\n---\n', '', text, count=1, flags=re.S)
        if needle and needle not in normalize(text):
            continue
        for number, kind, body in pages(text, page):
            for heading, line in segments(body, articles):
                compact = normalize(line.replace('**', ''))
                if needle and needle not in compact:
                    continue
                score = sum(min(len(term), 16) for term in terms if term in compact)
                exact = len(restored) >= 3 and restored in compact
                if any(sentence in compact for sentence in options):
                    score += 100
                if not (score or exact or needle or articles):
                    continue
                label = f'PDF 第 {number} 页' if number else heading
                if len(line) > 800:
                    pos = compact.find(needle or restored)
                    start = max(0, pos - 250)
                    line = ('…' if start else '') + line[start:start + 800] + ('…' if start + 800 < len(line) else '')
                row = dict(kind=kind, file=name, title=Path(name).stem, location=label,
                           text=line, page=number)
                if exact and not query and not options and len(articles) <= 1:
                    return [row]
                candidates.append((score, row))
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    return [row for _, row in candidates[:max(3, len(articles))]]


def study_note(q, evidence, hits):
    if q['rubric']:
        return '按采分顺序核对每一步。' + ' → '.join(
            f'{step["label"]}（{step["points"]:g} 分）' for step in q['rubric']
        )
    if q['type'] == '填空' and q['answer']:
        sentence = BLANK.sub(lambda _: q['answer'], q['stem'])
        if BLANK.search(q['stem']) and any(normalize(sentence) in normalize(row['text']) for row in evidence):
            return f'把「{q["answer"]}」放回原句，可以在资料中定位到同一句话。'
    if hits:
        return '把选项代回题干，资料中能找到下列完整表述。' + '　'.join(
            f'{key} · {sentence}' for key, sentence in hits.items()
        )
    if q['note'] and q['note'] != '原句见资料出处':
        return '题库解析见上方，可对照下方资料核查适用条件。' if evidence else ''
    if not evidence:
        return ''
    return '请对照下方相关段落，核对题干的适用条件和例外。'


def compare_options(q, evidence):
    matches = {}
    reasons = {}
    if q['type'] not in ('单选', '多选'):
        return matches, reasons
    sentences = completions(q)
    for row in evidence:
        text = normalize(row['text'].replace('**', ''))
        for i, opt in enumerate(q['options']):
            key = chr(65 + i)
            if key in sentences and normalize(sentences[key]) in text:
                matches[key] = sentences[key]
            elif len(opt) >= 2 and not opt.isnumeric() and normalize(opt) in text:
                reasons.setdefault(key, '相关表述见「' + row['text'][:180] + '」')
    return matches, {} if matches else reasons


def explanation(q, card, read, filenames, file='', page=None, query=''):
    evidence = []
    issue = card.get('issue', '')
    stale = False
    for row in card.get('evidence', []):
        if row.get('file'):
            try:
                text = read(row['file'])
            except (ValueError, OSError):
                text = ''
            if row['text'] not in text:
                stale = True
                continue
        evidence.append(row)
    if stale:
        issue = '引用的知识页有变化或暂不可读，请重新核对。'
    if not evidence:
        evidence = locate(q, filenames, read, file, page, query)
    if not issue and re.search('可能要更新|待复核|有争议', q['note']):
        issue = '原题备注提示需要复核，请确认版本与适用范围。'
    if stale:
        card = {}
    hits, choices = compare_options(q, evidence) if not card and not query else ({}, {})
    if hits and q['answer'] and q['answer'] not in hits and not issue:
        issue = f'资料中的完整表述对应选项 {"、".join(hits)}，与题库答案 {q["answer"]} 有差异，请核对上下文。'
    return dict(evidence=evidence, issue=issue, choices=card.get('choices', choices),
                explanation=card.get('explanation') or study_note(q, evidence, hits),
                reviewed=bool(card), search=bool(query))
