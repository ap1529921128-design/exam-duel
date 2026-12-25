"""将本地原件转为独立的 Markdown 资料库。已有 Wiki 只接入，不重建。"""

from collections import defaultdict
from contextlib import closing
from datetime import date
from functools import cache
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import quote


def subject(path):
    for label, tokens in (
        ('财务管理', ('财管', '财务管理')),
        ('经济法', ('经济法',)),
        ('中级会计实务', ('实务', '中级会计', '斯尔会计')),
    ):
        if any(token in path.stem for token in tokens):
            return label
    return '综合资料'


def _process_pool_available():
    """浏览器（Pyodide）里没有 _multiprocessing，只能退回单进程顺序提取。"""
    try:
        import _multiprocessing  # noqa: F401
    except ImportError:
        return False
    return True


def source_paths(root):
    for directory, folders, files in os.walk(root):
        base = Path(directory)
        folders[:] = sorted(
            name for name in folders
            if not name.startswith('.') and name.lower() != 'wiki'
            and not (base / name).is_symlink() and not (base / name).is_junction()
        )
        for name in sorted(files):
            path = base / name
            if (not name.startswith(('.', '~$')) and path.suffix.lower() in ('.md', '.txt', '.pdf')
                    and not path.is_symlink() and path.is_file()):
                yield path


@cache
def chinese_ocr():
    from winrt.windows.globalization import Language
    from winrt.windows.media.ocr import OcrEngine

    return OcrEngine.try_create_from_language(Language('zh-Hans-CN'))


def recognize(page):
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.storage.streams import DataWriter
    import winrt.windows.foundation.collections  # noqa: F401

    engine = chinese_ocr()
    if engine is None:
        return ''
    scale = 1900 / max(page.get_size())
    with closing(page.render(scale=scale, grayscale=True)) as bitmap, closing(DataWriter()) as writer:
        writer.write_bytes(bytes(bitmap.buffer))
        image = SoftwareBitmap.create_copy_from_buffer(
            writer.detach_buffer(), BitmapPixelFormat.GRAY8, bitmap.width, bitmap.height
        )
        with closing(image):
            result = engine.recognize_async(image).get()
            return '\n'.join(''.join(line.text.split()) for line in result.lines)


def render_page(number, text, method, url):
    label = {'ocr': 'OCR · 待核', 'text': '文字层', 'empty': '待核原页'}[method]
    return f'## PDF 第 {number} 页 · {label}\n\n[查看原页]({url}#page={number})\n\n{text}\n'


def pdf_pages(path):
    import pypdfium2 as pdf

    with closing(pdf.PdfDocument(path)) as document:
        for number in range(1, len(document) + 1):
            try:
                with closing(document[number - 1]) as page, closing(page.get_textpage()) as layer:
                    text = layer.get_text_bounded().strip().replace('\r\n', '\n')
                    method = 'text'
                    if len(re.findall(r'[\w一-龥]', text)) < 12:
                        try:
                            scanned = recognize(page)
                        except (ImportError, OSError, RuntimeError, ValueError):
                            scanned = ''
                        if len(scanned) > len(text):
                            text, method = scanned, 'ocr'
                    if not text:
                        method = 'empty'
            except (pdf.PdfiumError, OSError, ValueError):
                text, method = '', 'empty'
            yield number, text, method


def metadata(kind, refs, topic):
    today = date.today().isoformat()
    sources = json.dumps(refs, ensure_ascii=False)
    labels = json.dumps([topic], ensure_ascii=False)
    navigation = 'navigation: true\n' if kind == 'topic' else ''
    return (f'---\ntype: {kind}\nstatus: review\nconfidence: medium\n'
            f'created: {today}\nupdated: {today}\ntags: {labels}\ntopic: {labels}\nsources: {sources}\n'
            f'{navigation}---\n')


def extract(root, relative, title):
    """每个进程独立打开 PDF，逐页保留页码和提取方式。"""
    path = root / relative
    link = '../../../' + quote(relative, safe='/')
    record = dict(path=relative, topic=subject(path), pages=0, ocr=0, empty=[], outputs=[])
    pages = []
    try:
        before = path.stat()
        record['bytes'] = before.st_size
        with path.open('rb') as stream:
            record['sha256'] = hashlib.file_digest(stream, 'sha256').hexdigest()
        if path.suffix.lower() == '.pdf':
            for number, text, method in pdf_pages(path):
                record['pages'] += 1
                record['ocr'] += method == 'ocr'
                if method == 'empty':
                    record['empty'].append(number)
                pages.append(render_page(number, text, method, link))
        else:
            pages.append(path.read_text('utf-8-sig'))
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError('提取时原件有变动')
        if not pages or len(record['empty']) == len(pages) or not any(part.strip() for part in pages):
            raise ValueError('没有可提取的内容')
    except Exception as error:
        record['error'] = f'{type(error).__name__} · {str(error)[:120]}'
        return record, []
    bodies = []
    header = metadata('source', [relative], record['topic']).replace(
        '\n---\n', f'\nsource_type: {path.suffix[1:].lower()}\n'
        f'source_path: {json.dumps(relative, ensure_ascii=False)}\nimages: 0\nimage_paths: []\n---\n'
    )
    header += f'\n# {path.stem}\n\n[[topics/{record["topic"]}]] · [打开原件]({link})\n\n'
    if record['pages']:
        header += f'共 {record["pages"]} 页。表格、数字和公式请对照原页。\n\n'
    block = []
    size = 0
    for page in pages:
        if block and size + len(page) > 420000:
            bodies.append(header + '\n'.join(block))
            block, size = [], 0
        block.append(page)
        size += len(page)
    bodies.append(header + '\n'.join(block))
    for i in range(len(bodies)):
        suffix = f' · {i+1:02d}' if len(bodies) > 1 else ''
        record['outputs'].append(f'sources/{record["topic"]}/{title}{suffix}.md')
    return record, bodies


def write_index(stage, name, records):
    topics = defaultdict(list)
    failed = []
    for item in records:
        if item.get('error'):
            failed.append(item)
        else:
            topics[item['topic']].append(item)
    pages = sum(r['pages'] for r in records if not r.get('error'))
    scans = sum(r['ocr'] for r in records if not r.get('error'))
    empty = sum(len(r['empty']) for r in records if not r.get('error'))
    duplicates = sum('duplicate' in r for r in records)
    summary = dict(total=len(records), pages=pages, ocr=scans, empty=empty,
                   failed=len(failed), duplicates=duplicates)
    stats = (f'共 {len(records)} 份原件，PDF 合计 {pages} 页，其中本机 OCR {scans} 页，'
             f'未提取文字 {empty} 页。重复 {duplicates} 份，读取失败 {len(failed)} 份。')
    index = [f'# {name}', stats, '## 按主题复习']
    for topic, rows in sorted(topics.items()):
        index.append(f'- [[topics/{topic}]] · {len(rows)} 份原件')
        body = [metadata('topic', [r['path'] for r in rows], topic), f'# {topic}', '[[index|返回首页]]']
        grouped = defaultdict(list)
        for row in rows:
            parent = Path(row['path']).parts[0] if '/' in row['path'] else '本目录'
            grouped[parent].append(row)
        for group, entries in grouped.items():
            body.append('## ' + group)
            for item in entries:
                links = '、'.join(f'[[{f[:-3]}|{Path(f).stem}]]' for f in item['outputs'])
                note = f' · {item["pages"]} 页' if item['pages'] else ''
                if item['ocr']:
                    note += f' · OCR {item["ocr"]} 页'
                if item['empty']:
                    note += ' · 待核原页 ' + '、'.join(map(str, item['empty']))
                if 'duplicate' in item:
                    note += ' · 重复原件 ' + item['path']
                body.append(f'- {links}{note}')
        (stage / 'topics' / (topic + '.md')).write_text('\n\n'.join(body) + '\n', 'utf8')
    if not records:
        index.append('在 topics 目录新建 Markdown 笔记后，刷新助手即可选用。')
    if failed:
        index.append('## 待读取的原件')
        index.extend(f'- {r["path"]} · {r["error"]}' for r in failed)
    (stage / 'index.md').write_text('\n\n'.join(index) + '\n', 'utf8')
    (stage / 'log.md').write_text(f'# 建库日志\n\n{date.today()} · 初始化及提取。{stats}\n', 'utf8')
    manifest = dict(name=name, summary=summary, files=records)
    (stage / '.wiki-cache.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), 'utf8')
    return summary


def build_wiki(root, name, progress=None):
    target = root / 'wiki'
    if target.exists():
        raise ValueError('所选目录已有 Wiki，请直接接入已有库')
    inputs = list(source_paths(root))
    if any(path.suffix.lower() == '.pdf' for path in inputs):
        try:
            import pypdfium2  # noqa: F401
        except ImportError:
            raise ValueError('请在助手虚拟环境安装 PDF 建库依赖后重试') from None
    jobs = []
    titles = set()
    for path in inputs:
        relative = path.relative_to(root).as_posix()
        title = re.sub(r'[#[\]^|]', ' ', path.stem).strip()[:90] or '原件'
        if title.casefold() in titles:
            title += ' · ' + hashlib.sha256(relative.encode()).hexdigest()[:10]
        titles.add(title.casefold())
        jobs.append((root, relative, title))
    if progress:
        progress(0, len(jobs))
    with TemporaryDirectory(prefix='.exam-wiki-', dir=root) as temp:
        stage = Path(temp) / 'wiki'
        (stage / 'topics').mkdir(parents=True)
        (stage / 'sources').mkdir()
        records = []
        seen = {}

        def save(result):
            record, bodies = result
            records.append(record)
            if not record.get('error'):
                digest = record['sha256']
                if digest in seen:
                    record.update(duplicate=seen[digest]['path'], outputs=seen[digest]['outputs'])
                else:
                    for output, content in zip(record['outputs'], bodies, strict=True):
                        page = stage / output
                        page.parent.mkdir(exist_ok=True)
                        with page.open('x', encoding='utf8', newline='\n') as stream:
                            stream.write(content)
                    seen[digest] = record
            if progress:
                progress(len(records), len(jobs))

        if len(jobs) < 4 or not _process_pool_available():
            for job in jobs:
                save(extract(*job))
        else:
            from concurrent.futures import ProcessPoolExecutor, as_completed

            with ProcessPoolExecutor(max_workers=3) as pool:
                futures = [pool.submit(extract, *job) for job in jobs]
                for future in as_completed(futures):
                    save(future.result())
        records.sort(key=lambda row: row['path'])
        if records and not seen:
            raise ValueError(f'未能读取任何资料，请检查文件及文字识别组件。{records[0]["error"]}')
        summary = write_index(stage, name, records)
        if target.exists():
            raise ValueError('目录已由另一个任务建库，请重新接入')
        stage.rename(target)
        return summary
