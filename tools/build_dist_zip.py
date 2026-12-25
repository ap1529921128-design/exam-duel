"""生成外发压缩包 dist/粉衣少女挑战做题王-v1.0.0.zip。

硬性排除：
* 任何 `wiki/`、`raw/` 顶层目录（防止把个人/工作区知识库打进包里）；
* 任何 `__pycache__`、`*.pyc`、`*.db` / `*.db-wal` / `*.db-shm` / `*.db-journal`；
* `.port`、`.bak`、`*.explanations.json`、`.wiki-cache.json`、`dist/`、虚拟环境目录。

同时把 `dist/粉衣少女挑战做题王-单文件版.html` 放到压缩包顶层目录，
解压后既能双击单个 HTML 直玩，也能用「启动游戏.cmd」跑完整服务端版。
"""

import os
from pathlib import Path
import sys
import zipfile


ROOT = Path(__file__).resolve().parent.parent
ARC_ROOT = '粉衣少女挑战做题王'
DEFAULT_OUT = ROOT / 'dist' / '粉衣少女挑战做题王-v1.0.0.zip'
SINGLE_HTML = ROOT / 'dist' / '粉衣少女挑战做题王-单文件版.html'

EXCLUDE_TOP_DIRS = {'dist', 'wiki', 'raw', '.git', '.venv', '.venv-test'}
EXCLUDE_ANY_DIRS = {'__pycache__', '.git', '.venv', '.venv-test', 'node_modules'}
EXCLUDE_NAMES = {'.DS_Store', 'Thumbs.db', '.wiki-cache.json'}
EXCLUDE_SUFFIX = ('.db', '.db-wal', '.db-shm', '.db-journal', '.port', '.bak', '.pyc')


def skip(rel):
    if rel.parts and rel.parts[0] in EXCLUDE_TOP_DIRS:
        return True
    if any(part in EXCLUDE_ANY_DIRS for part in rel.parts):
        return True
    if rel.name in EXCLUDE_NAMES or rel.name.startswith('.venv'):
        return True
    low = rel.name.lower()
    if low.endswith('.explanations.json') or low.endswith('.pyc'):
        return True
    return any(low.endswith(suffix) for suffix in EXCLUDE_SUFFIX)


def build_zip(out_path=DEFAULT_OUT, single_html=SINGLE_HTML):
    out_path = Path(out_path).resolve()
    single_html = Path(single_html).resolve()
    if not single_html.is_file():
        raise RuntimeError(f'缺少单文件 HTML：{single_html}（请先运行 tools/build_single_html.py）')
    out_path.parent.mkdir(parents=True, exist_ok=True)

    entries = {}
    for base, dirs, names in os.walk(ROOT):
        rel_base = Path(base).relative_to(ROOT)
        dirs[:] = sorted(d for d in dirs if not skip(rel_base / d if str(rel_base) != '.' else Path(d)))
        for name in names:
            rel = Path(rel_base) / name if str(rel_base) != '.' else Path(name)
            if skip(rel):
                continue
            entries[f'{ARC_ROOT}/{rel.as_posix()}'] = ROOT / rel

    top_single = f'{ARC_ROOT}/{single_html.name}'
    entries[top_single] = single_html

    if out_path.exists():
        out_path.unlink()
    tmp = out_path.with_suffix('.zip.part')
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for arcname in sorted(entries):
            archive.write(entries[arcname], arcname)
    os.replace(tmp, out_path)

    with zipfile.ZipFile(out_path) as check:
        names = check.namelist()
        for name in names:
            inner = name.split('/', 1)[1]
            parts = Path(inner).parts
            assert parts[0] not in ('wiki', 'raw', 'dist'), f'禁止打包目录进入 zip：{name}'
            assert '__pycache__' not in parts, f'__pycache__ 混入 zip：{name}'
            assert not inner.lower().endswith(EXCLUDE_SUFFIX), f'数据/临时文件混入 zip：{name}'
        assert top_single in names
    return out_path, len(entries)


if __name__ == '__main__':
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT
    path, count = build_zip(target)
    mb = path.stat().st_size / 1024 / 1024
    print(f'[zip] OK {path} ({count} 个文件, {mb:.2f} MB, {path.stat().st_size} bytes)')
