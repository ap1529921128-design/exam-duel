'use strict';

function wikiPanel(standalone = false) {
  const draft = standalone ? `<details id="wiki-draft" ${imported || wordDraft ? 'open' : ''}>
    <summary>组卷草稿</summary>
    ${paperEditor()}
  </details>` : '';
  return `<section id="wiki-panel" class="${standalone ? 'library-view split' : 'controls'}">
    <div class="controls">
    <div class="line-heading">
      <h2>${standalone ? '查找资料' : '从 Wiki 出题'}</h2>
      <button type="button" class="simple" id="wiki-new" aria-expanded="false" aria-controls="wiki-create">新建 Wiki</button>
    </div>
    <form id="wiki-create" hidden>
      <div class="controls">
        ${field('知识库名称（选填）', '<input id="wiki-name" maxlength="80" placeholder="默认使用文件夹名">')}
        ${field('本机资料文件夹', '<input id="wiki-path" required placeholder="粘贴文件夹的完整路径">')}
        <p class="note">读取 PDF、Markdown 和 UTF-8 文本，在该文件夹内创建 wiki。已有 Wiki 可直接接入。</p>
        <button type="submit" class="action">创建或接入</button>
      </div>
    </form>
    <p class="note blue" id="wiki-progress" role="status" hidden></p>
    <select id="wiki-library" aria-label="选择 Wiki" ${standalone ? 'hidden' : ''}><option>正在读取知识库…</option></select>
    <form id="wiki-search">
      <input type="search" id="wiki-query" aria-label="搜索当前 Wiki" placeholder="搜索标题或正文">
      <button type="submit">搜索</button>
    </form>
    <p class="note" id="wiki-result" role="status" hidden></p>
    <select id="wiki-files" aria-label="Wiki 页面"><option>正在读取目录…</option></select>
    ${draft}
    </div>
    <div class="controls">
    <button class="simple" id="wiki-back" type="button" hidden>返回目录</button>
    <div id="wiki-directory" hidden></div>
    <div id="wiki-pdf" hidden>
      <select id="wiki-number" aria-label="选择 PDF 页码"></select>
      <a id="wiki-original" class="line-link blue" target="_blank" rel="noopener">查看原页</a>
    </div>
    <div id="wiki-reading" hidden>
      <textarea id="wiki-content" aria-label="Wiki 原文" readonly rows="10" placeholder="这一页需要查看 PDF 原件"></textarea>
      <p class="note tight">在同一行选中要回忆的词语，保留题干提示。</p>
      ${button('cloze', '加入选词填空', '', 'wide tight')}
    </div>
    </div>
  </section>`;
}

function wikiDirectory(text) {
  // 只把库内双链转换成按钮。资料中的 HTML 和其他链接按普通文字处理。
  return text.split('\n').filter(Boolean).map((line) => {
    const heading = line.startsWith('## ');
    const label = line.replace(/^(?:#{1,3}|-) /, '');
    const parts = label.split(/(\[\[[^\]]+\]\])/g);
    const content = parts.map((part, index) => {
      if (index % 2 === 0) return esc(part);
      const [target, alias] = part.slice(2, -2).split('|');
      const [path, section = ''] = target.split('#');
      const number = section.match(/^PDF 第 (\d+) 页/)?.[1] || '';
      const name = alias || path.split('/').pop();
      return `<button type="button" class="simple" data-file="${esc(path)}.md" data-number="${number}">${esc(name)}</button>`;
    }).join('');
    return heading ? `<h3>${content}</h3>` : `<p>${content}</p>`;
  }).join('');
}

function wikiPdfPages(text) {
  const pattern = /^## PDF 第 (\d+) 页 · (.+)\n\n\[查看原页\]\([^\n]+\)\n\n/gm;
  const matches = Array.from(text.matchAll(pattern));
  return matches.map((match, index) => ({
    number: match[1],
    method: match[2],
    text: text.slice(match.index + match[0].length, matches[index + 1]?.index).trim(),
  }));
}

function pdfQuestionLine(text, start, end, answer) {
  const line = text.slice(start, end).replace(/^[●•\s①-⑳]+/, '');
  if (!line.includes(answer)) return text.slice(start, end);
  // 分栏排版可能把重复出现的考词留在行末，优先采用完整的前一句。
  const comma = line.lastIndexOf('，');
  if (comma > 0 && line.slice(0, comma).includes(answer) && line.slice(comma + 1).trim() === answer) {
    return line.slice(0, comma) + '。';
  }
  if (/[。！？；]$/.test(line) || !/[\u4e00-\u9fff，]$/.test(line)) return line;
  const continuation = text.slice(end + 1).match(/^[\u4e00-\u9fff][^\n。！？；]{0,90}[。！？；]/);
  return continuation ? line + continuation[0] : line;
}

async function initWiki(libraryId, initialWiki) {
  const panel = $('#wiki-panel');
  const standalone = panel.classList.contains('library-view');
  const library = $('#wiki-library');
  const files = $('#wiki-files');
  const query = $('#wiki-query');
  const result = $('#wiki-result');
  const form = $('#wiki-create');
  const submit = $('#wiki-create button');
  const progress = $('#wiki-progress');
  const directory = $('#wiki-directory');
  const back = $('#wiki-back');
  const source = $('#wiki-content');
  const numbers = $('#wiki-number');
  const original = $('#wiki-original');
  const reading = $('#wiki-reading');
  const pdf = $('#wiki-pdf');
  let version = 0;
  let search = '';
  let poll;
  let creating = false;

  function status(element, message) {
    element.textContent = message;
    element.hidden = !message;
  }

  function clearPage() {
    source.value = '';
    source.dataset.file = '';
    source.dataset.citation = '';
    directory.innerHTML = '';
    back.hidden = true;
    directory.hidden = reading.hidden = pdf.hidden = true;
    numbers.onchange = null;
    original.removeAttribute('href');
    return ++version;
  }

  function showText(text, pageInfo = '') {
    const label = library.value === 'default' ? '' : library.selectedOptions[0].text + ' · ';
    source.dataset.file = files.value;
    source.dataset.citation = label + files.value + pageInfo;
    reading.hidden = false;
    const pos = search ? text.toLowerCase().indexOf(search) : -1;
    let scroll = 0;
    if (pos >= 0) {
      // 用相同宽度的文本框测量折行后的命中位置。
      source.value = text.slice(0, pos);
      if (source.scrollHeight > source.clientHeight) {
        scroll = source.scrollHeight - source.clientHeight / 2;
      }
    }
    source.value = text;
    if (pos >= 0) {
      source.focus({ preventScroll: true });
      source.setSelectionRange(pos, pos + search.length);
    }
    source.scrollTop = scroll;
  }

  async function readPage(number = '') {
    const request = clearPage();
    const file = files.value;
    if (!file) return;
    const { content } = await api('wiki', { library: library.value, file });
    if (!panel.isConnected || request !== version) return;
    const markdown = content.replace(/\r\n?/g, '\n');
    const frontmatter = markdown.match(/^---\n[\s\S]*?\n---\n/)?.[0] || '';
    const text = markdown.slice(frontmatter.length).trim();
    const navigation = file === 'index.md' || /^navigation: true$/m.test(frontmatter);
    if (library.value !== 'default' && navigation && text.includes('[[')) {
      const title = '# ' + library.selectedOptions[0].text + '\n';
      const repeated = standalone && file === 'index.md' && text.startsWith(title);
      directory.innerHTML = wikiDirectory(repeated ? text.slice(title.length) : text);
      directory.hidden = false;
      directory.scrollTop = 0;
      return;
    }
    const pages = wikiPdfPages(text);
    if (!pages.length) {
      showText(text);
      return;
    }
    const matched = (p) => search && p.text.toLowerCase().includes(search);
    const first = pages.find((p) => p.number === number) || pages.find(matched) || pages[0];
    numbers.innerHTML = pages.map((p) =>
      option(p.number, `第 ${p.number} 页 · ${p.method}${matched(p) ? ' · 命中' : ''}`, first.number)
    ).join('');
    numbers.onchange = () => {
      const part = pages[numbers.selectedIndex];
      const params = new URLSearchParams({ library: library.value, file });
      original.href = `/wiki-pdf?${params}#page=${part.number}`;
      showText(part.text, ` · PDF 第 ${part.number} 页 · ${part.method}`);
    };
    pdf.hidden = false;
    numbers.onchange();
  }

  async function listFiles(target, number) {
    const request = clearPage();
    search = query.value.trim().toLowerCase();
    status(result, search ? '正在搜索…' : '');
    files.innerHTML = option('', '正在读取…');
    try {
      const data = await api('wiki', { library: library.value, query: search });
      if (!panel.isConnected || request !== version) return;
      const rows = data.files;
      const first = target || (search || standalone ? rows[0] : 'index.md');
      files.innerHTML = option('', '选择知识页面') + rows.map((file) => {
        const title = file === 'index.md' ? '知识库首页' : file.replace(/^sources\//, '').replace(/\.md$/, '');
        return option(file, title, first);
      }).join('');
      if (!rows.length) status(result, search ? '没有匹配的页面，请换个关键词。' : '此知识库还没有可读页面。');
      else if (search) status(result, `找到 ${rows.length} 个页面`);
      if (target && !files.value) status(result, '找不到链接指向的知识页。');
      await readPage(number);
    } catch (error) {
      if (request === version) files.innerHTML = option('', '无法读取目录');
      if (panel.isConnected) status(result, error.message);
    }
  }

  function selectLibrary() {
    library.title = library.selectedOptions[0].title;
    localStorage.setItem('currentWiki', library.value);
    if (standalone) {
      history.replaceState(null, '', '#wiki/' + library.value);
      $('h1').textContent = library.selectedOptions[0].text;
      syncSwitcher();
    }
    query.value = '';
    return listFiles();
  }

  function showLibraries(rows, preferred) {
    setLibraryOptions(rows);
    query.disabled = false;
    $('#wiki-search button').disabled = false;
    library.innerHTML = rows.map((item) => option(item.id, item.name, preferred)).join('');
    rows.forEach((item, index) => { library.options[index].title = item.folder; });
    return selectLibrary();
  }

  function monitor(building) {
    clearTimeout(poll);
    submit.disabled = creating || Boolean(building);
    if (building) status(progress, `正在创建「${building.name}」 · ${building.done} / ${building.total} 份`);
    if (!submit.disabled) return;
    poll = setTimeout(async () => {
      if (!panel.isConnected) return;
      try {
        const data = await api('wiki_list');
        if (!panel.isConnected || !submit.disabled) return;
        if (!creating && !data.building) {
          status(progress, '');
          await showLibraries(data.libraries, standalone ? library.value : data.libraries[0].id);
        }
        monitor(data.building);
      } catch (error) {
        status(progress, error.message);
        submit.disabled = creating;
      }
    }, 1200);
  }

  function toggleForm(open) {
    form.hidden = !open;
    $('#wiki-new').setAttribute('aria-expanded', String(open));
    if (open) $('#wiki-path').focus();
  }

  $('#wiki-new').onclick = () => toggleForm(form.hidden);
  form.onsubmit = async (event) => {
    event.preventDefault();
    event.stopPropagation();
    if (submit.disabled) return;
    creating = true;
    status(progress, '正在读取本机资料…');
    monitor(null);
    try {
      const created = await api('wiki_create', { name: $('#wiki-name').value, path: $('#wiki-path').value });
      const data = await api('wiki_list');
      if (!panel.isConnected) {
        setLibraryOptions(data.libraries);
        return;
      }
      showMessage('');
      toggleForm(false);
      form.reset();
      const stats = created.summary;
      status(progress, created.reused ? `已接入「${created.name}」` :
        `已创建「${created.name}」 · ${stats.total} 份资料，${stats.failed} 份读取失败`);
      await showLibraries(data.libraries, created.id);
    } catch (error) {
      status(progress, error.message);
    } finally {
      creating = false;
      monitor(null);
    }
  };
  $('#wiki-search').onsubmit = (event) => {
    event.preventDefault();
    event.stopPropagation();
    listFiles();
  };
  query.oninput = () => {
    if (!query.value && search) listFiles();
  };
  directory.onclick = async (event) => {
    const link = event.target.closest('button[data-file]');
    if (!link) return;
    const previous = files.value;
    const scroll = directory.scrollTop;
    query.value = '';
    await listFiles(link.dataset.file, link.dataset.number);
    if (!panel.isConnected || reading.hidden || files.value !== link.dataset.file) return;
    back.hidden = false;
    back.onclick = async () => {
      await listFiles(previous);
      directory.scrollTop = scroll;
    };
  };
  files.onchange = () => readPage().catch(handleError);
  const data = initialWiki || await api('wiki_list');
  if (!panel.isConnected) return;
  if (libraryId && !data.libraries.some((row) => row.id === libraryId)) {
    showMessage('这台电脑上找不到该素材库，请在右上角选择其他库，或点击“新建 Wiki”接入。');
    $('h1').textContent = '请选择素材库';
    files.innerHTML = option('', '请先选择素材库');
    query.disabled = true;
    $('#wiki-search button').disabled = true;
    return;
  }
  library.onchange = () => {
    if (!submit.disabled) status(progress, '');
    selectLibrary();
  };
  monitor(data.building);
  await showLibraries(data.libraries, libraryId || localStorage.getItem('currentWiki'));
}
