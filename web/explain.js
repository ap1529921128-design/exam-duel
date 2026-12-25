'use strict';

function needsReview(a) {
  return (!a.skip || a.revealed_at != null) && a.step == null &&
    (state.review?.includes(a.id) || /可能要更新|待复核|有争议/.test(a.note || ''));
}

function reviewIndex(rows) {
  const flagged = rows.filter(needsReview);
  if (!flagged.length) return '';
  const buttons = flagged.map((a) =>
    button('check-source', String(a.id + 1), `data-index="${a.index}" aria-label="复核第 ${a.id + 1} 题依据"`)
  );
  return `<h3 class="review-flag">依据待复核 · ${flagged.length} 题</h3>
    <div class="review-index">${buttons.join('')}</div>`;
}

function revealReview(index) {
  const row = page.querySelector(`details[data-attempt="${Number(index)}"]`);
  if (!row) return;
  const parent = row.parentElement.closest('details');
  if (parent) parent.open = true;
  row.open = true;
  row.querySelector('.knowledge').open = true;
  row.querySelector('summary').focus({ preventScroll: true });
  row.scrollIntoView({ block: 'start' });
}

function knowledgePanel(a, live) {
  const uncertain = ['没把握', '纯蒙的'].includes(a.confidence);
  const expand = uncertain || a.score == null || a.score < a.points || needsReview(a);
  return `<details class="knowledge" data-index="${a.index}" ${expand ? 'data-auto' : ''} ${live && expand ? 'open' : ''}>
    <summary><span>知识点展开</span></summary>
    <div class="knowledge-body" aria-live="polite"></div>
  </details>`;
}

function readableQuote(text) {
  return text.replace(/^\|[ |:-]+\|\n/gm, '').replaceAll('**', '').replace(/\[\[([^\]]+)\]\]/g, (_, name) =>
    name.split('|').pop().split('/').pop()
  ).replace(/^\|\s*|\s*\|$/gm, '').replace(/\s+\|\s+/g, '　').replace(/^[-#>]+\s+/gm, '');
}

function evidenceHtml(row, library, index, request) {
  const links = [];
  if (row.file) {
    links.push(`<button type="button" class="simple" data-context="${index}">查看上下文</button>`);
  }
  if (row.original) {
    const params = new URLSearchParams({ library, file: row.file });
    links.push(`<a class="blue" target="_blank" rel="noopener" href="/wiki-pdf?${params}#page=${Number(row.page)}">查看 PDF 原页</a>`);
  }
  if (row.digest && row.page) {
    const params = new URLSearchParams({ ...request, digest: row.digest });
    links.push(`<a class="blue" target="_blank" rel="noopener" href="/review-pdf?${params}#page=${Number(row.page)}">查看 PDF 原页</a>`);
  }
  if (row.url && /^https:\/\//i.test(row.url)) {
    links.push(`<a class="blue" href="${esc(row.url)}" target="_blank" rel="noopener noreferrer">查看发布原文</a>`);
  }
  const source = [row.title || row.file, row.location].filter(Boolean).join(' · ');
  const text = row.file && !row.page ? readableQuote(row.text) : row.text;
  return `<figure class="evidence">
    <figcaption class="note"><b>${esc(row.kind)}</b>　${esc(source)}</figcaption>
    <blockquote class="readback">${esc(text)}</blockquote>
    ${links.length ? `<div class="buttons">${links.join('')}</div>` : ''}
  </figure>`;
}

async function showContext(button, row, library) {
  const box = button.closest('figure');
  const existing = box.querySelector('textarea');
  if (existing) {
    existing.remove();
    button.textContent = '查看上下文';
    return;
  }
  button.disabled = true;
  try {
    const { content } = await api('wiki', { library, file: row.file });
    const area = document.createElement('textarea');
    area.readOnly = true;
    area.rows = 9;
    area.setAttribute('aria-label', row.file);
    const pdf = row.page && wikiPdfPages(content).find((p) => Number(p.number) === row.page);
    const text = pdf ? pdf.text : content;
    const quote = row.text.split('\n')[0].replace(/^…|…$/g, '');
    const start = text.indexOf(quote);
    box.append(area);
    area.value = text.slice(0, Math.max(0, start));
    const offset = area.scrollHeight > area.clientHeight ? area.scrollHeight - area.clientHeight / 2 : 0;
    area.value = text;
    if (start >= 0) area.setSelectionRange(start, start + quote.length);
    area.focus({ preventScroll: true });
    area.scrollTop = offset;
    button.textContent = '收起上下文';
  } catch (error) {
    button.textContent = error.message + ' · 重试';
  } finally {
    button.disabled = false;
  }
}

function choiceReasons(a, choices) {
  const options = state.items[a.id].options;
  const rows = Object.entries(choices).map(([key, reason]) => {
    const mine = a.answer.includes(key);
    const bank = a.reference.includes(key);
    const diff = Boolean(a.answer) && mine !== bank;
    const label = diff ? (mine ? '比题库多选' : '比题库少选') : '';
    const optionText = options[key.charCodeAt(0) - 65];
    return { diff, html: `<li class="${diff ? 'disputed' : ''}">
      <b>${esc([label, key, optionText].filter(Boolean).join(' · '))}</b>
      <div>${esc(reason)}</div></li>` };
  });
  if (!rows.length) return '';
  rows.sort((a, b) => Number(b.diff) - Number(a.diff));
  return `<ul class="reasons">${rows.map((row) => row.html).join('')}</ul>`;
}

function renderEvidence(box, data, request) {
  box.innerHTML = data.evidence.length
    ? data.evidence.map((row, i) => evidenceHtml(row, data.library, i, request)).join('')
    : '<p class="note">没有定位到对应段落。可换用文号、关键词或其他知识库查证。</p>';
  box.querySelectorAll('[data-context]').forEach((button) => {
    button.onclick = () => showContext(button, data.evidence[Number(button.dataset.context)], data.library);
  });
}

function addLookup(body, request, libraries, key, open) {
  const control = document.createElement('details');
  control.open = open;
  control.innerHTML = `<summary>另查依据</summary>
    <form class="lookup">
      <select aria-label="核对知识库">${libraries.map((lib) => option(lib.id, lib.name, key)).join('')}</select>
      <input type="search" maxlength="100" required aria-label="查证关键词" placeholder="输入文号或关键词">
      <button type="submit">查找原文</button>
    </form><div role="status"></div>`;
  body.append(control);
  const form = control.querySelector('form');
  const result = control.lastElementChild;
  form.onsubmit = async (event) => {
    event.preventDefault();
    event.stopPropagation();
    const query = form.querySelector('input').value.trim();
    if (!query) return;
    const submit = form.querySelector('button');
    submit.disabled = true;
    result.textContent = '正在查找…';
    try {
      const data = await api('explain', { ...request, query, library: form.querySelector('select').value });
      renderEvidence(result, data, request);
    } catch (error) {
      result.textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  };
}

async function loadKnowledge(panel) {
  const body = panel.querySelector('.knowledge-body');
  if (body.childNodes.length) return;
  const index = Number(panel.dataset.index);
  const request = { id: state.id, index };
  const a = state.attempts[index];
  body.textContent = '正在核对题目出处…';
  const [response, catalog] = await Promise.allSettled([api('explain', request), api('wiki_list')]);
  if (!panel.isConnected) return;
  const data = response.value;
  if (!data) {
    body.innerHTML = `<p class="note">${esc(response.reason.message)}</p><button type="button" class="simple">重新加载</button>`;
    body.querySelector('button').onclick = () => {
      body.replaceChildren();
      loadKnowledge(panel);
    };
  } else {
    body.innerHTML = `${data.issue ? `<p class="review-alert"><b>待复核</b>　${esc(data.issue)}</p>` : ''}
      ${data.explanation ? `<p class="readback">${esc(data.explanation)}</p>` : ''}
      ${choiceReasons(a, data.choices)}
      <h3>${data.reviewed ? '命题依据' : '相关段落'}</h3><div class="evidence-list"></div>`;
    renderEvidence(body.querySelector('.evidence-list'), data, request);
  }
  if (catalog.value) addLookup(body, request, catalog.value.libraries, data?.library, !data?.evidence.length);
}

document.addEventListener('toggle', (event) => {
  const panel = event.target;
  if (!panel.open) return;
  if (panel.matches('details[data-attempt]')) {
    const knowledge = panel.querySelector('.knowledge[data-auto]');
    if (knowledge) knowledge.open = true;
  }
  if (panel.matches('details.knowledge')) loadKnowledge(panel);
}, true);
