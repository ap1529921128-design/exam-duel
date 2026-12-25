from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from server import Store


class WikiTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / '备考'
        self.root.mkdir()
        self.db = self.base / 'personal.db'
        self.store = Store(self.db)

    def create(self, root, name='中会'):
        return self.store.call(dict(action='wiki_create', path=str(root), name=name))

    def test_build_read_and_reopen(self):
        raw = self.root / '财务管理.md'
        raw.write_text('单位边际贡献等于单价减去单位变动成本。', encoding='utf8')
        created = self.create(self.root)
        key = created['id']
        folder = self.root / 'wiki'
        wiki = self.store.call(dict(action='wiki', library=key))
        self.assertIn('index.md', wiki['files'])
        self.assertIn('topics/财务管理.md', wiki['files'])
        source = next(f for f in wiki['files'] if f.startswith('sources/'))
        self.assertIn('单位边际贡献', self.store.call(dict(action='wiki', library=key, file=source))['content'])
        self.assertEqual(raw.read_text('utf8'), '单位边际贡献等于单价减去单位变动成本。')
        self.assertEqual(self.store.call(dict(action='list'))['projects'], [])
        self.assertTrue((folder / 'log.md').exists())
        self.assertEqual(len(json.loads((folder / '.wiki-cache.json').read_text('utf8'))['files']), 1)
        (folder / 'index.md').write_text('人工笔记', encoding='utf8')
        self.assertEqual(self.create(self.root)['id'], key)
        reopened = Store(self.db).call(dict(action='wiki', library=key, file='index.md'))
        self.assertEqual(reopened['content'], '人工笔记')
        libraries = self.store.call(dict(action='wiki_list'))['libraries']
        self.assertEqual([lib['id'] for lib in libraries], [key])

    def test_scoped_search_and_traversal(self):
        first = self.create(self.root)
        other = self.base / '第二套资料'
        (other / 'wiki').mkdir(parents=True)
        (other / 'wiki' / 'index.md').write_text('专属文字', encoding='utf8')
        second = self.create(other, '另一科')
        self.assertNotEqual(first['id'], second['id'])
        for key, expected in [(first['id'], []), (second['id'], ['index.md'])]:
            reply = self.store.call(dict(action='wiki', library=key, query='专属文字'))
            self.assertEqual(reply['files'], expected)
        for file in ['../笔记.md', '../../第二套资料/wiki/index.md', 'G:/x.md', 'log.md/../index.md']:
            with self.subTest(file=file), self.assertRaises(ValueError):
                self.store.call(dict(action='wiki', library=first['id'], file=file))
        with self.assertRaises(ValueError):
            self.store.call(dict(action='wiki', library='编造的库'))
        for folder in ['.', '', str(self.base / '不存在'), str(self.db)]:
            with self.subTest(folder=folder), self.assertRaises(ValueError):
                self.create(folder)

    def test_duplicate_files_and_failed_source(self):
        from wiki_builder import build_wiki

        for part in ('讲义甲', '讲义乙'):
            source = self.root / part / '会计实务.md'
            source.parent.mkdir()
            source.write_text('同一份资料', encoding='utf8')
        (self.root / '损坏.pdf').write_bytes(b'invalid')
        result = build_wiki(self.root, '中会')
        self.assertEqual(result['total'], 3)
        self.assertEqual(result['failed'], 1)
        self.assertEqual(result['duplicates'], 1)
        self.assertIn('损坏.pdf', (self.root / 'wiki' / 'index.md').read_text('utf8'))
        self.assertEqual(len(list((self.root / 'wiki' / 'sources').rglob('*.md'))), 1)

    def test_page_markers_and_mixed_scan(self):
        from wiki_builder import render_page

        text = render_page(15, '单价与销量', 'ocr', '../../卷.pdf')
        self.assertIn('PDF 第 15 页', text)
        self.assertIn('OCR', text)
        self.assertIn('#page=15', text)
        self.assertIn('单价与销量', text)
        self.assertIn('待核', render_page(16, '', 'empty', '../../卷.pdf'))

    def test_failure_leaves_no_half_built_wiki(self):
        from wiki_builder import build_wiki
        from unittest.mock import patch

        (self.root / '笔记.md').write_text('原始资料', encoding='utf8')
        with patch('wiki_builder.write_index', side_effect=OSError('写入中断')):
            with self.assertRaises(OSError):
                build_wiki(self.root, '测试')
        self.assertFalse((self.root / 'wiki').exists())
        build_wiki(self.root, '测试')
        self.assertTrue((self.root / 'wiki' / 'index.md').exists())

    def test_unreadable_collection_can_be_retried(self):
        from unittest.mock import patch

        (self.root / '扫描.pdf').write_bytes(b'pdf')
        with patch('wiki_builder.pdf_pages', return_value=[(1, '', 'empty')]):
            with self.assertRaisesRegex(ValueError, '未能读取'):
                self.create(self.root)
        self.assertFalse((self.root / 'wiki').exists())
        self.assertIsNone(self.store.building)
        with patch('wiki_builder.pdf_pages', return_value=[(1, '练习正文', 'ocr')]):
            self.assertEqual(self.create(self.root)['summary']['ocr'], 1)

    def test_never_reads_parent_workspace_wiki_or_raw(self):
        """与用户工作区解耦：知识库与原件只在本游戏目录内解析。"""
        import server

        parent = self.base / '工作区'
        (parent / 'wiki' / 'topics').mkdir(parents=True)
        (parent / 'raw').mkdir()
        (parent / 'wiki' / 'index.md').write_text('私人知识库首页', encoding='utf8')
        (parent / 'wiki' / 'topics' / '私密.md').write_text('私人条目内容', encoding='utf8')
        (parent / 'raw' / '原件.pdf').write_bytes(b'%PDF-1.7\nprivate')

        self.assertEqual(server.WIKI, server.ROOT / 'wiki')
        self.assertEqual(server.RAW, server.ROOT / 'raw')
        for folder in (server.WIKI, server.RAW):
            self.assertTrue(folder.is_relative_to(server.ROOT))
            self.assertFalse(folder.is_relative_to(parent))

        # 游戏目录内没有 wiki/ 时，不提供任何默认库，更不会回退到上一级工作区。
        libraries = self.store.call(dict(action='wiki_list'))['libraries']
        self.assertEqual(libraries, [])
        for lib in libraries:
            self.assertNotIn('私密', lib['folder'])

        # 未接入知识库时，讲解降级为纯题库解析，不去读上一级目录。
        made = self.store.call(dict(action='create', name='解耦检查', text='单选|考点|10|题干？|甲/乙|B|解析|20', limit=10, goal=10))
        self.store.call(dict(action='start', mode='续卷', id=made['id'], rev=0, key='open'))
        self.store.call(dict(action='skip', id=made['id'], rev=1, key='skip'))
        self.store.call(dict(action='reveal', id=made['id'], index=0, rev=2, key='show'))
        data = self.store.call(dict(action='explain', id=made['id'], index=0))
        self.assertEqual(data['evidence'], [])
        self.assertNotIn('私密', json.dumps(data, ensure_ascii=False))
        self.assertNotIn('私人', json.dumps(data, ensure_ascii=False))

        # 上级目录里的页面一律取不到：既没有 default 库，也不接受越界路径。
        for target in ('../工作区/wiki/index.md', 'topics/私密.md'):
            with self.subTest(target=target), self.assertRaises(ValueError):
                self.store.call(dict(action='wiki', library='default', file=target))

        # 即便游戏目录内自建了 wiki/，默认库也只指向游戏目录本身。
        server.WIKI.mkdir(parents=True, exist_ok=True)
        (server.WIKI / 'index.md').write_text('游戏内置资料', encoding='utf8')
        try:
            default = next(
                lib for lib in self.store.call(dict(action='wiki_list'))['libraries']
                if lib['id'] == 'default'
            )
            self.assertEqual(Path(default['folder']), server.ROOT / 'wiki')
            self.assertNotIn('工作区', default['name'])
            self.assertEqual(
                self.store.call(dict(action='wiki', library='default', file='index.md'))['content'],
                '游戏内置资料',
            )
            for target in ('../wiki/index.md', '../raw/原件.pdf'):
                with self.subTest(target=target), self.assertRaises(ValueError):
                    self.store.call(dict(action='wiki', library='default', file=target))
        finally:
            (server.WIKI / 'index.md').unlink()
            server.WIKI.rmdir()

