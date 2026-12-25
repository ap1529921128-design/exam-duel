'use strict';

const $ = (selector) => document.querySelector(selector);
const page = $('#page');
const projects = $('#projects');
const notice = $('#notice');
const titles = {
  home: '今日看板',
  paper: '选题与范围',
  errors: '错因专项',
  history: '复盘记录',
  create: '导入资料',
};
const template = [
  '单选|移交流程|2|交接前要完成复核。下一步是？|直接入库/先复核|B|看清先后条件|40',
  '多选|移交流程|4|要求登记编号和日期。应登记什么？|编号/备注/日期|AC|逐项核对|60|自编|1',
  '判断|单据审核|1|要求双签时，一人签字即可。||错|注意双签|25',
  '填空|单据审核|1|演练中登记的下一步为复核，请填下一步。||复核|按次序回忆|35',
  '简答|移交流程|2|题设要求先复核后移交。写出顺序。||先复核，再移交|两个动作各 1 分|60',
].join('\n');

let state = null;
let timer = null;
let clockOffset = 0;
let busy = false;
let saving = Promise.resolve();
let pendingDraft = null;
let draftTimer = null;
let conflictVersion = 0;
let imported = '';
let wordDraft = null;
let previewText = '';
let visibleRows = 40;

function esc(value) {
  const node = document.createElement('span');
  node.textContent = String(value ?? '');
  return node.innerHTML.replaceAll('"', '&quot;').replaceAll("'", '&#39;');
}
const fmt = (value) => (value == null ? '待核' : String(Number(value.toFixed(2))));
const when = (unix) => new Date(unix * 1000).toLocaleString('zh-CN', { hour12: false });
const totalOf = (items) => items.reduce((sum, q) => sum + q.points, 0);
const option = (value, label, current) =>
  `<option value="${esc(value)}" ${value === current ? 'selected' : ''}>${esc(label)}</option>`;
const field = (title, body) => `<label class="field">${title}${body}</label>`;
const button = (name, label, extra = '', style = '') =>
  `<button type="button" class="${style}" data-action="${name}" ${extra}>${esc(label)}</button>`;
const pair = (key, value) => `<li>${esc(key)}<span class="note">${esc(value)}</span></li>`;
const header = (caption, title, aside = '') =>
  `<div class="page-top"><div><p class="eyebrow">${esc(caption)}</p><h1>${esc(title)}</h1></div>${aside}</div>`;
const startButton = (mode, label, extra = '', style = '') =>
  button('start', label, `data-mode="${mode}" ${extra}`, style);
const topicLabel = (q) => `${q.type} · ${q.topic} · ${fmt(q.points)} 分`;
const captionFor = (a) => {
  if (a.skip) return a.revealed_at != null ? '跳过 · 已看讲解' : '跳过 · 待独立验证';
  if (a.step != null) return '单步训练';
  if (a.mode === '拆题') return '拆题训练';
  if (a.mode === '已看解析') return '原卷录入 · 已看解析';
  if (a.correction) return '短时订正';
  if (a.score === null) return '待复核';
  if (a.mode === '独立') return '独立考核';
  return a.mode + ' · ' + (a.valid ? '独立记录' : '训练记录');
};

function showMessage(value) {
  notice.textContent = value;
  notice.hidden = !value;
  if (value) notice.scrollIntoView({ block: 'nearest' });
}

async function api(action, fields = {}) {
  const res = await fetch('/api', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    keepalive: action === 'draft' && fields.answer.length < 15000,
    body: JSON.stringify({ action, ...fields }),
  });
  return readResponse(res);
}

async function readResponse(res) {
  const output = await res.json();
  if (!res.ok) {
    const error = new Error(output.error);
    error.status = res.status;
    throw error;
  }
  return output;
}

function use(data) {
  state = data;
  clockOffset = Date.now() / 1000 - data.now;
  localStorage.setItem('currentExam', data.id);
}

async function listProjects() {
  const { projects: rows } = await api('list');
  $('#exam-options').innerHTML = rows.map((r) => option(r.id, r.name)).join('');
  $('#exam-options').hidden = !rows.length;
  return rows;
}

function setLibraryOptions(rows) {
  const group = $('#library-options');
  const previous = projects.value;
  group.innerHTML = rows.map((row) => option('wiki/' + row.id, row.name, previous)).join('');
  rows.forEach((row, index) => { group.children[index].title = row.folder; });
}

function syncSwitcher() {
  const importing = Boolean($('#wiki-panel:not(.library-view)'));
  projects.options[0].text = importing ? '导入资料' : '请选择';
  projects.value = importing ? '' : state?.id || '';
  if ($('.library-view')) projects.value = location.hash.slice(1);
  if (projects.selectedIndex === -1) projects.value = '';
  projects.title = projects.selectedOptions[0]?.text || '选择素材库';
  projects.disabled = state?.run?.mode === '模考';
  $('#switcher').hidden = false;
}

async function load(id) {
  use(await api('load', { id }));
}

function changePage(name) {
  history.replaceState(null, '', '#' + name);
  render();
}

async function mutate(action, fields = {}) {
  const update = { id: state.id, rev: state.rev, key: crypto.randomUUID(), ...fields };
  use(await api(action, update));
}

async function handleError(error) {
  if (error.status === 409) {
    conflictVersion++;
    pendingDraft = null;
    await load(state.id);
    render();
  }
  showMessage(
    error.message === 'Failed to fetch'
      ? '本机连接中断，请双击桌面的“考前复习突击小助手”，再回到此页重试。'
      : error.message
  );
}

function enqueueDraft() {
  const current = state.run;
  if (!current || current.feedback !== null || busy) return;
  pendingDraft = { run: current, answer: readAnswer() };
  const status = $('#save-state');
  if (status) status.textContent = '保存中…';
  clearTimeout(draftTimer);
  if ($('#choices')) flushDraft();
  else draftTimer = setTimeout(flushDraft, 180);
}

function flushDraft() {
  if (!pendingDraft) return saving;
  clearTimeout(draftTimer);
  const { run, answer } = pendingDraft;
  pendingDraft = null;
  const save = async () => {
    if (state?.run !== run) return;
    if (run.draft !== answer) {
      const result = await api('draft', {
        id: state.id,
        rev: state.rev,
        key: crypto.randomUUID(),
        brief: true,
        answer,
      });
      if (result.id) {
        use(result);
        changePage(state.run ? 'practice' : 'summary');
        return;
      }
      state.rev = result.rev;
      run.draft = result.draft;
    }
    const status = $('#save-state');
    if (status && readAnswer() === run.draft) status.textContent = '草稿已保存';
  };
  saving = saving.then(save).catch(async (error) => {
    const status = $('#save-state');
    if (status) status.textContent = '保存失败，请重试';
    if (error.status !== 409) {
      conflictVersion++;
      if (!pendingDraft && state.run === run) pendingDraft = { run, answer };
    }
    await handleError(error);
  });
  return saving;
}

async function operate(fn) {
  if (busy) return;
  busy = true;
  showMessage('');
  try {
    const version = conflictVersion;
    const run = state?.run;
    await flushDraft();
    if (version !== conflictVersion || run !== state?.run) return;
    await fn();
  } catch (error) {
    await handleError(error);
  } finally {
    busy = false;
  }
}

function render(initialWiki) {
  clearInterval(timer);
  let route = location.hash.slice(1) || 'home';
  const libraryId = route.startsWith('wiki/') ? route.slice(5) : '';
  if (route.startsWith('wiki/')) route = 'wiki';
  if (!state && route !== 'create' && route !== 'wiki') route = 'home';
  if (state?.run?.mode === '模考') route = 'practice';
  if (!state?.run && route === 'practice') route = 'home';
  if (route === 'summary' && !state?.last_round?.length) route = 'home';
  if (route === 'original' && !state.attempts.some((a) => a.mode === '原卷录入')) route = 'home';
  const views = {
    home: state ? dashboard : welcome,
    create: setup,
    wiki: libraryView,
    errors: weaknesses,
    history: records,
    paper: paperView,
    practice: practice,
    summary: summary,
    original: originalPaper,
  };
  if (!Object.hasOwn(views, route)) route = 'home';
  let links = state ? titles : { home: '开始', create: '导入资料' };
  if (route === 'wiki' && state) links = { home: '试卷看板', create: '导入资料' };
  if (state?.run?.mode === '模考') links = { practice: '限时模考' };
  $('#nav').innerHTML = Object.entries(links)
    .map(([id, name]) => `<a href="#${id}" ${id === route ? 'aria-current="page"' : ''}>${name}</a>`)
    .join('');
  const editor = $('#paper-editor');
  page.innerHTML = views[route]();
  syncSwitcher();
  window.scrollTo(0, 0);
  if (route === 'create' || route === 'wiki') {
    // 在导入和查资料之间切换时保留预览表单、已选文件与未提交的字段。
    if (editor) $('#paper-editor').replaceWith(editor);
    else if (wordDraft) showPreview(wordDraft);
    initWiki(libraryId, initialWiki).catch(handleError);
  }
  if (route === 'practice' && state.run.deadline) {
    timer = setInterval(updateTimer, 500);
    updateTimer();
  }
  if (state && !state.run && (route === 'home' || route === 'errors')) {
    const next = state.summary.next_due;
    const gap = next - state.now;
    if (gap > 0) {
      timer = setInterval(
        () => {
          if (busy || Date.now() / 1000 - clockOffset < next) return;
          clearInterval(timer);
          operate(async () => {
            await load(state.id);
            render();
          });
        },
        Math.min(gap, 60) * 1000
      );
    }
  }
}

function welcome() {
  return (
    header('本机备考', '先从一张卷子开始') +
    `
    <div class="split hero">
      <div class="scoreblock ruled">
        <h2>带着你的题来练</h2>
        <p class="prompt">设好通过线，接着上次的进度做。助手会把重复丢分的地方挑出来，安排下一轮。</p>
        <div class="buttons">
          <a class="action" href="#create">导入我的试卷</a>
          ${button('wiki', '从 Wiki 选材料')}
        </div>
      </div>
      <div class="start">
        <div class="line-heading"><span>自编单位业务卷</span><span>约 3 分钟</span></div>
        <h2>先练 3 题</h2>
        <p>从 12 道题里挑一组，试试答题、信心反馈和失分专项。演练规则仅用于本卷。</p>
        ${button('sample', '立即开练', 'data-sample="unit"', 'action')}
      </div>
    </div>
    <div class="bottom ruled">
      <div class="line-heading"><h2>练习主观题</h2><span class="note">中级会计 · 自编样题</span></div>
      <p class="prompt">算对了销量，步骤分能拿全吗？</p>
      ${button('sample', '从拆题到独立作答', 'data-sample="math"')}
    </div>`
  );
}

function budgetOptions(minimum = 0) {
  const minutes = Math.max(5, Math.ceil(minimum / 60));
  const choices = [3, 5, 10, 15, 30, 60];
  if (minutes > 60) choices.push(minutes);
  const initial = choices.find((t) => t >= minutes);
  return `<select id="budget" aria-label="本轮时间">${choices.map((m) => option(m, m + ' 分钟', initial)).join('')}</select>`;
}

function deadline() {
  if (!state.exam) return '开考时间待定';
  const minutes = Math.ceil((new Date(state.exam) - Date.now()) / 60000);
  if (minutes <= 0) return '已到开考时间';
  return minutes >= 1440
    ? '距考试 ' + Math.ceil(minutes / 1440) + ' 天'
    : '剩余 ' + Math.floor(minutes / 60) + ' 小时 ' + (minutes % 60) + ' 分';
}

function resumePaper() {
  if (state.can_resume) return startButton('续卷', '按原卷续做');
  if (state.attempts.some((a) => a.mode === '原卷录入')) {
    return '<a class="line-link" href="#original">查看原卷判分</a>';
  }
  return '';
}

function dashboard() {
  const r = state.summary;
  const known = r.low === r.high;
  const band = known ? fmt(r.low) : fmt(r.low) + '–' + fmt(r.high);
  const score = r.first_n ? band : '待首测';
  let gap = '待补测';
  if (r.low >= state.limit) gap = '估分达线';
  else if (known) gap = '还差 ' + fmt(state.limit - r.low) + ' 分';
  else if (r.high < state.limit) gap = '至少差 ' + fmt(state.limit - r.high) + ' 分';
  if (!r.full) gap = '部分范围';
  const pick = state.suggest[0];
  const weak = r.weak.find((w) => w.id === pick);
  let recommendation = '按卷面分值和用时选题，先测一组能在本轮完成的题。';
  if (pick !== undefined) {
    const q = state.items[pick];
    const value = weak?.lost ? '上次少拿 ' + fmt(weak.lost) + ' 分' : '卷面 ' + fmt(q.points) + ' 分';
    recommendation = `先练第 ${pick + 1} 题「${q.topic}」，${value}，预计 ${q.seconds} 秒。`;
    if (weak) recommendation += weak.tip;
  } else if (state.shortest) {
    recommendation = '先补一个能单独拿分的步骤，或延长时间完成整题。';
  }
  const due = r.weak.filter((w) => w.cause !== '待复核').length;
  const pending = r.weak.length - due;
  const nextReview = r.next_due ? '下次复习在 ' + when(r.next_due) + '。' : '';
  const scope = state.items.filter((q) => state.scope.includes(q.topic));
  const available = state.suggest.length || state.shortest;
  const firstCount = Math.min(3, state.suggest.length || 1);
  const plan = state.run
    ? `
      <span>${state.run.mode} · 第 ${state.run.pos + 1} / ${state.run.ids.length} 题</span>
      <h2>接着上次练</h2>
      <p>${esc(state.items[state.run.ids[state.run.pos]].topic)}</p>
      <a href="#practice" class="action">继续作答</a>`
    : available
      ? `
      <div class="line-heading">${budgetOptions(state.shortest)}<span>范围内 ${scope.length} 题 · 每组最多 3 题</span></div>
      <h2>${r.first_n ? '再练一组' : '先练 ' + firstCount + ' 题'}</h2>
      <p id="reason">${esc(recommendation)}</p>
      ${startButton('快练', '立即开练', '', 'action')}`
      : `
      <span>本轮复习安排</span>
      <h2>${pending ? '先核对得分' : due ? '等待复测' : '本组已练完'}</h2>
      <p>${pending ? pending + ' 题需要核分。' : ''}${nextReview}也可随时自选一道整题。</p>
      <a class="action" href="${pending ? '#history' : due ? '#errors' : '#paper'}">${pending ? '去复核' : due ? '立即练专项' : '自选题目'}</a>`;
  const bars = Object.entries(r.groups)
    .map(
      ([type, g]) =>
        `<div class="bar"><span>${type}题</span>
      <meter value="${g.earned}" max="${g.measured || 1}" aria-label="${type}已测得分"></meter>
      <strong>${g.measured ? fmt(g.earned) + '/' + fmt(g.measured) : '待测'}</strong></div>`
    )
    .join('');
  const hot = r.weak
    .slice()
    .sort((a, b) => b.lost - a.lost)
    .slice(0, 3);
  const problems = hot.length
    ? hot
        .map((w) =>
          pair(state.items[w.id].topic, w.cause + (w.lost ? ' · 少 ' + fmt(w.lost) + ' 分' : ''))
        )
        .join('')
    : [
        pair('当前范围', state.items.filter((q) => state.scope.includes(q.topic)).length + ' 题'),
        pair('错题与猜对题', r.first_n ? '暂时没有' : '完成首组后显示'),
      ].join('');
  return (
    header(
      r.full ? '考前冲刺' : '专项范围',
      state.name,
      `<a class="line-link" href="#paper">${deadline()}</a>`
    ) +
    `
    <div class="split hero">
      <div class="ruled scoreblock">
        <div class="line-heading"><h2>${r.full ? '当前估分' : '范围内估分'}</h2><span class="note">${r.first_n} 题有独立记录</span></div>
        <div class="score"><span class="${known && score.length <= 3 ? 'num-mega' : 'home-stat'}">${score}</span><span class="scale">/ ${fmt(r.total)}</span></div>
        <p class="note score-basis">同卷实得 ${fmt(r.earned)} 分 · 尚缺 ${scope.length - r.first_n} 题独立得分${pending ? ' · ' + pending + ' 题待复核' : ''}</p>
        <dl class="metrics">
          <div><dt>整卷通过线</dt><dd>${fmt(state.limit)}</dd></div>
          <div><dt>目标分</dt><dd>${fmt(state.goal)}</dd></div>
          <div><dt>通过缺口</dt><dd>${gap}</dd></div>
        </dl>
      </div>
      <div class="start">${plan}</div>
    </div>
    <div class="switch">
      <div class="buttons">${state.run ? '' : resumePaper() + button('mock', '限时模考')}
        <a class="line-link" href="#paper">选题与考试设置</a></div>
      <span class="note">${r.passed === null ? '正式成绩待录入' : '正式成绩 ' + fmt(state.actual) + ' 分 · ' + (r.passed ? '通过' : '未通过')}</span>
    </div>
    <div class="split bottom">
      <div class="ruled">
        <div class="line-heading"><h2>独立得分</h2><span class="note">实得 / 已测</span></div>
        <div class="chart">${bars}</div>
        <details><summary>估分与目标差距</summary>
          <p class="note">按各题型最近一次有效作答的得分率折算该题型卷面分值。整类未测或答卷待核时，未确定的部分保留零分至满分的范围。提示下作答与 6 小时内同题订正单独记录。</p>
          <p>${r.gap === null ? '增加独立作答后再核对整卷目标。' : '距目标分还差 ' + fmt(r.gap) + ' 分。'} 估分只供本次备考参考。</p>
        </details>
      </div>
      <div class="ruled">
        <div class="line-heading"><h2>优先复习</h2><span class="note">${due} 题需加强</span></div>
        <ul class="listing">${problems}</ul>
        <a href="#errors" class="line-link">查看错因专项 →</a>
      </div>
    </div>
    <details class="account" open>
      <summary>近期练习与独立复测</summary>
      <div class="split"><ul class="listing">
        ${pair('首次独立答对', r.first_correct + ' / ' + r.first_n)}
        ${pair('短时订正正确', r.corrected + ' 次')}
        ${pair('独立复测净变化', fmt(r.regained) + ' 分')}
      </ul><ul class="listing">
        ${pair('已独立验证', r.verified + ' 题')}
        ${pair('到期复习', r.due + ' 题')}
        ${pair('当前项目累计作答', state.attempts.filter((a) => !a.skip).length + ' 次')}
      </ul></div>
    </details>`
  );
}

function paperEditor() {
  return `<div id="paper-editor" class="ruled controls">
        <div class="line-heading"><h2>选择试卷或粘贴题目</h2><span id="import-mode">${button('template', '填入示例', '', 'simple')}</span></div>
        <input type="file" id="upload" accept=".docx,.txt,.csv,.tsv,.md,.json" aria-label="选择试卷文件">
        <p class="note">Word（.docx）可直接核对题目和原答。请使用连续题号，在题型标题注明每题分值，卷末列出参考答案。</p>
        <div id="text-editor"><div class="controls">
        ${field('试卷内容', `<textarea id="paper-text" rows="9" spellcheck="false" placeholder="判断|材料移交|2|演练要求双方签收。一人签字即可。||错|注意双方|30">${esc(imported)}</textarea>`)}
        <div class="buttons">${button('preview', '核对试卷', '', 'action')}</div>
        <details open>
          <summary>文本格式 · UTF-8、CSV、TSV 或 JSON</summary>
          <p class="readback note">题型 | 考点 | 分值 | 题干 | 选项 | 答案 | 解析 | 预计秒数 | 出处 | 少选分</p>
          <p class="note">前六列必留。选项用 / 分隔，多选答案写 AC，判断写对或错，填空等价答案用 ~ 分隔。缺答案留空，待复核后判分。简答题可对照参考答案逐题复核。</p>
        </details>
        </div></div>
        <div id="preview"></div>
      </div>`;
}

function libraryView() {
  const back = state ? `<div class="return-exam">
    <span class="note">${esc(state.name)}</span>
    <a class="line-link" href="${state.run ? '#practice' : '#home'}">${state.run ? '继续作答' : '返回试卷'}</a>
  </div>` : '';
  const active = [...$('#library-options').children].find((item) => item.value === location.hash.slice(1));
  return header('素材库', active?.text || '正在打开素材库…', back) + wikiPanel(true);
}

function setup() {
  return (
    header('本地资料', '导入一张试卷') +
    `
    <div class="split body-grid">
      ${paperEditor()}
      <aside class="ruled">
        ${wikiPanel()}
        <div class="ruled bottom controls">
          <h2>自编练习</h2>
          ${button('sample', '试用单位业务卷', 'data-sample="unit"')}
          ${button('sample', '练习中会计算题', 'data-sample="math"')}
        </div>
      </aside>
    </div>`
  );
}

async function readPaperFile(input) {
  const file = input.files[0];
  resetWord();
  if (!file.size || file.size > 4500000) throw new Error('请选择 4.5 MB 以内的非空试卷。');
  if (/\.doc$/i.test(file.name)) throw new Error('请用 Word 将旧版 .doc 卷另存为 .docx 后再导入。');
  if (/\.docx$/i.test(file.name)) {
    const response = await fetch('/api/docx', {
      method: 'POST',
      headers: { 'Content-Type': 'application/octet-stream' },
      body: file,
    });
    wordDraft = await readResponse(response);
    showPreview(wordDraft);
    return;
  }
  if (!/\.(txt|csv|tsv|md|json)$/i.test(file.name)) {
    throw new Error('请选择 .docx 试卷或 UTF-8 文本文件。');
  }
  const bytes = await file.arrayBuffer();
  let content;
  try {
    content = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
  } catch {
    throw new Error('无法读取 UTF-8 文本，请检查文件类型或另存为 UTF-8。');
  }
  if (content.includes('\x00') || content.startsWith('PK\x03\x04')) {
    throw new Error('检测到二进制文件，请直接选择 .docx 或 UTF-8 文本。');
  }
  imported = content;
  $('#paper-text').value = content;
}

function resetWord() {
  wordDraft = null;
  $('#preview').innerHTML = '';
  $('#text-editor').hidden = false;
  $('#import-mode').innerHTML = button('template', '填入示例', '', 'simple');
}

async function addCloze() {
  const source = $('#wiki-content');
  const selectedPage = source.dataset.file;
  const start = source.selectionStart;
  const end = source.selectionEnd;
  if (!selectedPage || start === end || end - start > 60)
    throw new Error('请先在原文中选取 1 到 60 个字');
  const lineStart = source.value.lastIndexOf('\n', start - 1) + 1;
  const nextBreak = source.value.indexOf('\n', end);
  const lineEnd = nextBreak < 0 ? source.value.length : nextBreak;
  const answer = source.value.slice(start, end).trim();
  const line = $('#wiki-pdf').hidden
    ? source.value.slice(lineStart, lineEnd)
    : pdfQuestionLine(source.value, lineStart, lineEnd, answer);
  if (!answer || answer.includes('\n') || answer.includes('~') || line.length <= answer.length + 2) {
    throw new Error('请选择一句话中的部分内容，在同一行保留提示条件。');
  }
  const topic = selectedPage.split('/').pop().replace(/\.md$/i, '');
  const question = {
    type: '填空',
    topic,
    points: 2,
    stem: line.replaceAll(answer, '______'),
    options: '',
    answer,
    note: '原句见资料出处',
    seconds: 40,
    source: source.dataset.citation,
  };
  if (wordDraft) {
    const data = await api('preview', { text: JSON.stringify([...wordDraft.items, question]) });
    const form = $('#create-form');
    const saved = new FormData(form);
    const onlyQuestions = $('#only-questions')?.checked;
    Object.assign(wordDraft, data);
    showPreview(wordDraft);
    for (const [name, value] of saved) $('#create-form').elements[name].value = value;
    if (onlyQuestions) $('#only-questions').click();
    showMessage('已将选词填空加入卷末。请核对新的总分和目标分。');
    return;
  }
  const text = $('#paper-text');
  const current = text.value.trimStart().replace(/[\r\n ]+$/, '');
  if (current.startsWith('[') || current.startsWith('{')) {
    let data;
    try {
      data = JSON.parse(current);
    } catch {
      throw new Error('请先核对试卷 JSON 格式。');
    }
    const items = Array.isArray(data) ? data : data.items;
    if (!Array.isArray(items)) throw new Error('请先核对试卷题目数组。');
    items.push(question);
    text.value = JSON.stringify(data, null, 2);
  } else {
    const delimiter = current.split('\n')[0].match(/[\t|,]/)?.[0] || '|';
    const record = Object.values(question)
      .map((value) => {
        const part = String(value);
        return part.includes(delimiter) || part.includes('"')
          ? '"' + part.replaceAll('"', '""') + '"'
          : part;
      })
      .join(delimiter);
    text.value = [current, record].filter(Boolean).join('\n');
  }
  imported = text.value;
  $('#preview').innerHTML = '';
  showMessage('已加入草稿，请检查题干和原文依据。');
}

function fields(name, limit, goal, exam) {
  return `<div class="form-grid">
    ${field('考试名称', `<input name="name" maxlength="100" value="${esc(name)}" required>`)}
    ${field('开考时刻（选填）', `<input name="exam" type="datetime-local" value="${esc(exam)}">`)}
    ${field('整卷通过线', `<input name="limit" type="number" step="any" min="0.01" required value="${fmt(limit)}">`)}
    ${field('目标分', `<input name="goal" type="number" step="any" min="0.01" required value="${fmt(goal)}">`)}
  </div>`;
}

async function preview() {
  const text = $('#paper-text').value;
  const data = await api('preview', { text });
  previewText = text;
  showPreview(data);
}

function previewQuestion(q, index) {
  const options = q.type.endsWith('选')
    ? q.options.map((opt, n) => String.fromCharCode(65 + n) + '．' + esc(opt)).join('　')
    : '';
  const note = wordDraft && q.note ? '<br>' + esc(q.note) : '';
  return `<p class="readback">${index + 1}. ${esc(q.stem)} <span class="note">${esc(topicLabel(q))}</span>${options ? '<br>' + options : ''}${note}</p>`;
}

function showPreview(data) {
  const count = data.prior ? data.prior.split('\n').length : 0;
  if (wordDraft) {
    $('#text-editor').hidden = true;
    $('#import-mode').innerHTML = button('reset-word', '切换到文本', '', 'simple');
  }
  const missing = data.items.filter((q) => !q.answer && !q.rubric.length).length;
  const total = data.total;
  const wikiName = data.items[0].source.match(/^(.+) · (?:sources|topics|synthesis)\//)?.[1];
  const examName = data.title || (wikiName ? wikiName + ' · 练习' : '我的单位考试');
  const notes = wordDraft
    ? data.items.map((q, i) => q.note ? `第 ${i + 1} 题 · ${q.note}` : '').filter(Boolean)
    : [];
  const progress = count
    ? `<p class="blue">已识别 ${count} 题原答，保存后自动判分。续做时跳过已有作答。</p>
       <label class="checklist"><input type="checkbox" id="only-questions">仅导入题目，重新作答</label>`
    : `${field('此前已经做完的题数', `<input name="done" type="number" min="0" max="${data.items.length}" value="0">`)}
       <p class="note">按原卷续做时，会从已完成的题目之后开始。有原答时，可以直接找出失分点。</p>`;
  const form = $('#preview');
  form.innerHTML = `<form class="controls ruled" id="create-form">
    <h2>${data.items.length} 题 · 满分 ${fmt(total)} 分</h2>
    ${notes.length ? `<p class="readback">${esc(notes.join('\n'))}</p>` : ''}
    <p class="note">${missing ? '有 ' + missing + ' 道题缺少答案，提交后需人工复核。' : ''}通过线与目标分为预设值，可按考试规则修改。</p>
    ${fields(examName, Math.max(0.01, total * 0.6), Math.max(0.01, total * 0.8), '')}
    ${progress}
    <details>
      <summary>录入已有作答（选填）</summary>
      <div class="controls">
        ${field('每行填写题号、原答和把握程度', `<textarea name="prior" rows="5" placeholder="1|B|很确定&#10;2|AC|没把握&#10;3|错|纯蒙的&#10;4|复核|已看解析">${esc(data.prior)}</textarea>`)}
        <p class="note">用竖线分隔。独立完成的原答计入首测，把握可留空。参考过答案的写“已看解析”，仅作为练习。未答可写“5||完全不会”。</p>
      </div>
    </details>
    <details><summary>核对题目与分值</summary>${data.items.map(previewQuestion).join('')}</details>
    <button class="action">保存并进入看板</button>
  </form>`;
  form.scrollIntoView({ block: 'center' });
}

function paperView() {
  const topics = [...new Set(state.items.map((q) => q.topic))];
  const questions = state.items
    .slice(0, visibleRows)
    .map((q, i) => {
      const active = state.scope.includes(q.topic);
      const tried = state.attempts.some((a) => !a.skip && a.id === i);
      const seen = state.attempts.some((a) => a.mode === '已看解析' && a.id === i);
      const status = state.summary.verified_ids.includes(i)
        ? '已独立验证'
        : seen
          ? '已看解析'
          : tried
            ? '已作答'
            : i < state.done
              ? '此前已做'
              : '待练';
      return `<div class="item">
      <div class="tagline">${i + 1}　${esc(topicLabel(q))} · ${active ? status : '范围外'}</div>
      <p>${esc(q.stem)}</p>
      ${
        active && !state.run
          ? `<div class="buttons">
        ${startButton('独立', '独立作答', `data-pick="${i}"`)}
        ${startButton('拆题', '拆题练习', `data-pick="${i}"`)}
        <span class="note">预计 ${q.seconds} 秒</span></div>`
          : ''
      }
    </div>`;
    })
    .join('');
  const minutes = Math.ceil(state.items.reduce((sum, q) => sum + q.seconds, 0) / 60);
  return (
    header(
      '原卷 · ' + state.items.length + ' 题',
      state.name,
      `<span class="note">整卷 ${fmt(totalOf(state.items))} 分 · 约 ${minutes} 分钟 · 可分组续做</span>`
    ) +
    `
    <div class="split">
      <div class="ruled">
        <div class="line-heading"><h2>试卷顺序</h2>${state.run ? '<a class="line-link" href="#practice">继续本轮</a>' : resumePaper()}</div>
        ${questions}
        ${visibleRows < state.items.length ? button('more', '再显示 40 题') : ''}
      </div>
      <aside class="ruled controls">
        <h2>目标与命题范围</h2>
        ${
          state.run
            ? `<p>结束当前轮次后可修改项目设置。</p>`
            : `
        <form id="config-form" class="controls">
          ${fields(state.name, state.limit, state.goal, state.exam)}
          <div class="checklist">${topics.map((t) => `<label><input type="checkbox" name="scope" value="${esc(t)}" ${state.scope.includes(t) ? 'checked' : ''}>${esc(t)}</label>`).join('')}</div>
          <p class="note">勾选本轮要练的考点。只选部分时，按所选范围展示估分。正式分数仍按整卷判定。</p>
          <button class="action">保存考试设置</button>
        </form>
        <div class="ruled controls">
          <h2>考后回填</h2>
          <form class="controls" id="result-form">
            ${field('正式成绩', `<input type="number" step="any" name="score" value="${state.actual ?? ''}" min="0" max="${totalOf(state.items)}" required>`)}
            <button>记录正式成绩</button>
          </form>
        </div>`
        }
      </aside>
    </div>`
  );
}

function weaknesses() {
  const groups = new Map();
  const latest = new Map(state.attempts.map((a) => [a.id, a]));
  for (const item of state.summary.weak) {
    if (!groups.has(item.cause)) groups.set(item.cause, []);
    groups.get(item.cause).push(item);
  }
  const lost = (group) => group.reduce((sum, w) => sum + w.lost, 0);
  const sections = [...groups.entries()]
    .sort((a, b) => lost(b[1]) - lost(a[1]))
    .map(
      ([cause, group]) =>
        `<div class="ruled bottom">
      <div class="line-heading"><h2>${esc(cause)} · ${group.length} 题</h2>
        <span class="blue">${lost(group) ? '曾丢 ' + fmt(lost(group)) + ' 分' : '需要核对'}</span></div>
      <p class="inline-gap">${esc(group[0].tip)}</p>
      ${!state.run && cause !== '待复核' ? `<div class="inline-gap">${startButton('专项', '开始这一专项', `data-cause="${esc(cause)}"`, 'action')}</div>` : ''}
      <ul class="listing weak-questions">${group
        .map((w) => {
          let due = !w.due ? '考前可自选练习' : w.due <= state.now ? '已到期' : '复习 ' + when(w.due);
          if (w.independent_at > state.now) {
            const late = state.exam && w.independent_at >= new Date(state.exam) / 1000;
            due += late ? ' · 考前仅可订正' : ' · ' + when(w.independent_at) + ' 起可独立复测';
          }
          if (cause === '待复核') due = '请到复盘记录核分';
          const misses = w.misses > 1 ? ' · 连续失分 ' + w.misses + ' 次' : '';
          const ready = !state.run && w.independent_at <= state.now && cause !== '待复核';
          const verify = ready ? startButton('独立', '独立复测', `data-pick="${w.id}"`) : '';
          const a = latest.get(w.id);
          return `<li><div>第 ${w.id + 1} 题 · ${esc(state.items[w.id].topic)}${misses}
                <div class="note">${esc(due)}</div></div>
                <div class="buttons">${button('reveal', '查看答案与讲解', `data-index="${a.index}"`, 'simple')}${verify}</div></li>`;
        })
        .join('')}</ul>
    </div>`
    )
    .join('');
  return (
    header(
      '按题去重 · 同一失分只计一次',
      '错因专项',
      `<a class="line-link" href="#history">核对原答与错因</a>`
    ) +
    `<div class="split"><div>${sections || '<p class="prompt">当前还没有需要追练的错题。先做一组，看看哪里容易丢分。</p>'}</div>
       <aside class="ruled controls"><h2>独立复测净变化</h2>
       <div class="home-stat blue">${fmt(state.summary.regained)} 分</div>
       <p class="note">每题最新独立得分减首次独立得分。查看答案后，6 小时内重做同题计为短时订正。</p>
       ${state.run ? '<a href="#practice" class="action">继续当前轮次</a>' : `${budgetOptions()}<a href="#home" class="line-link">回到看板</a>`}
       </aside></div>`
  );
}

function readAnswer() {
  if ($('#response')) return $('#response').value;
  const steps = [...document.querySelectorAll('.step-answer')];
  if (steps.length) return steps.map((f) => f.value).join('\n');
  return [...document.querySelectorAll('#choices input:checked')].map((x) => x.value).join('');
}

function inputs(q, run) {
  if (q.options.length) {
    const multiple = q.type === '多选';
    return `<fieldset class="question-choices" id="choices" aria-label="答案">${q.options
      .map((o, i) => {
        const letter = String.fromCharCode(65 + i);
        const code = q.type === '判断' ? o : letter;
        return `<label><input type="${multiple ? 'checkbox' : 'radio'}" name="choice" value="${code}" ${run.draft.includes(code) ? 'checked' : ''}>
        <span class="letter">${letter}</span>${esc(o)}</label>`;
      })
      .join('')}</fieldset>`;
  }
  if (run.mode === '拆题' && q.type === '简答') {
    const steps = run.steps.length ? run.steps : ['判断条件', '写出关键步骤', '说明结果'];
    return `<div class="controls">${steps
      .map((title, i) =>
        field(
          esc(title),
          `<input class="step-answer" value="${esc(run.draft.split('\n')[i])}" maxlength="${Math.floor(29999 / steps.length) - 1}" autocomplete="off">`
        )
      )
      .join('')}</div>`;
  }
  if (q.type === '填空')
    return field(
      '你的回答',
      `<input id="response" value="${esc(run.draft)}" maxlength="30000" autocomplete="off">`
    );
  return field(
    '完整答卷',
    `<textarea rows="7" id="response" maxlength="30000" placeholder="写下你的思路、过程与结论">${esc(run.draft)}</textarea>`
  );
}

function updateTimer() {
  const deadline = state.run?.deadline;
  if (!deadline || !$('#timer')) return;
  const left = Math.max(0, Math.ceil(deadline - Date.now() / 1000 + clockOffset));
  $('#timer').textContent = Math.floor(left / 60) + ':' + String(left % 60).padStart(2, '0');
  if (!left && !busy) {
    clearInterval(timer);
    operate(async () => {
      await load(state.id);
      changePage(state.run ? 'practice' : 'summary');
    });
  }
}

function practice() {
  const run = state.run;
  if (run.feedback !== null) return feedback(state.attempts[run.feedback]);
  const i = run.ids[run.pos];
  const q = state.items[i];
  const guided = run.mode === '拆题';
  const exam = run.mode === '模考';
  const focused = run.step != null;
  const retry = run.retry_of != null;
  const label = exam ? '限时模考' : retry ? '本题订正' : focused ? '单步练习' : run.mode;
  const count = `第 ${run.pos + 1} / ${run.ids.length} 题`;
  const cause = state.summary.weak.find((w) => w.id === i);
  const allowed = ['快练', '专项'].includes(run.mode);
  const why = cause
    ? cause.cause + ' · ' + cause.tip
    : `本题 ${fmt(q.points)} 分，预计 ${q.seconds} 秒，优先检查范围内能在本轮拿到的分。`;
  const exposure = run.independent_at > state.now;
  return (
    header(state.name + '　/　' + label, q.topic, `<span class="context">${count}</span>`) +
    `
    <div class="split body-grid">
      <div class="ruled" id="answer-panel">
        <div class="line-heading"><h2>${q.type}题</h2><span class="note">${fmt(run.points ?? q.points)} 分${q.type === '多选' ? ' · 少选无错得 ' + fmt(q.partial) + ' 分' : ''}</span></div>
        <p class="prompt readback">${esc(q.stem)}</p>
        ${focused ? `<p class="blue">本轮只练「${esc(run.steps[0])}」这一步。整题 ${q.points} 分，留待独立作答。</p>` : ''}
        ${retry ? '<p class="blue score-basis">本次只记短时订正。独立复测请在 6 小时后进行。</p>'
          : exposure && !exam ? `<p class="blue score-basis">本次为短时订正，${when(run.independent_at)} 起可独立复测。再次查看反馈后重新计时。</p>` : ''}
        ${guided && !retry ? `<div class="summary inline-gap"><b>练习提示</b><p>${esc(run.hint || '先找限定条件，再逐步写出依据。')}</p></div><br>` : ''}
        ${inputs(q, run)}
        <fieldset class="confidence">
          <legend>${exam ? '选择把握并保存本题，交卷后统一查看' : '选择把握并提交本题'}</legend>
          ${['很确定', '没把握', '纯蒙的'].map((c) => button('submit', c, `data-confidence="${c}"`)).join('')}
          ${button('submit', exam ? '完全不会' : '不会，看答案', 'data-confidence="完全不会"', exam ? '' : 'blue')}
        </fieldset>
        ${exam ? '' : '<p class="note tight">「没把握」和「纯蒙的」也可以留空提交，按未作答计分并展开讲解。</p>'}
        <div class="switch">
          ${button('skip', exam ? '本题留空' : '跳过，稍后做', '', 'simple')}
          <span class="note" id="save-state">${run.draft ? '草稿已保存' : '作答时自动保存'}</span>
        </div>
      </div>
      <aside class="ruled controls">
        <div class="line-heading"><h2>${label}</h2>${exam ? '<span id="timer"></span>' : '<span class="note">预计 ' + (run.seconds ?? q.seconds) + ' 秒</span>'}</div>
        ${allowed ? `<p>${esc(why)}</p>` : ''}
        ${exam ? '<p>答完最后一题或时间结束时自动交卷。提前交卷会按现有草稿计分，未答题记零分。</p>' : ''}
        ${guided ? '<p>分步练习保留训练记录，稍后换一道整题独立检验。</p>' : ''}
        ${run.mode === '独立' && !retry ? '<p>用完整答卷验证能拿到的分数。跳过后可另选时间再做。</p>' : ''}
        <ol class="steps">${run.ids
          .slice(run.pos, run.pos + 3)
          .map(
            (id, n) =>
              `<li class="${n === 0 ? 'active' : ''}"><strong>第 ${id + 1} 题 · ${state.items[id].type}</strong>
          <span>${esc(state.items[id].topic)}</span></li>`
          )
          .join('')}</ol>
        ${button('end', exam ? '提前交卷' : run.resuming ? '退出订正，返回原轮次' : '结束本轮')}
      </aside>
    </div>`
  );
}

function displayAnswer(q, value) {
  if (!value) return '未作答';
  if (!['单选', '多选'].includes(q.type)) return value;
  return [...value]
    .map((letter) => letter + ' ' + (q.options[letter.charCodeAt(0) - 65] || ''))
    .join('、');
}

function reviewAction(a, live = false) {
  const index = `data-index="${a.index}"`;
  if (a.skip && a.revealed_at == null) {
    return button('reveal', '查看答案与讲解', index, live ? 'action wide' : '');
  }
  if (!state.scope.includes(state.items[a.id].topic)) return '';
  if (state.run?.resuming && state.run.feedback !== a.index) return '';
  return button('retry', '立即重做本题', index);
}

function referenceInfo(a, live) {
  const q = state.items[a.id];
  const reference = a.reference ? displayAnswer(q, a.reference) : a.rubric
    ?.map((step) => step.label + ' · ' + step.accept[0]).join('\n');
  return `<h3 class="inline-gap">${needsReview(a) ? '题库答案 · 待复核' : '参考答案'}</h3>
    <p class="readback">${esc(reference || '缺少标准答案，请核对来源。')}</p>
    ${a.note ? `<p class="inline-gap readback">${esc(a.note)}</p>` : ''}
    ${a.source ? `<p class="note tight readback">出处 · ${esc(a.source)}</p>` : ''}
    ${a.rubric?.length ? '<p class="note tight">分项按示例算式匹配。请复核推理与其他等价解法。</p>' : ''}
    ${knowledgePanel(a, live)}`;
}

function scoreInfo(a, live = false) {
  const q = state.items[a.id];
  if (a.skip && a.revealed_at == null) return '<p class="note tight">跳过的题暂不计分。</p>';
  if (a.skip) return referenceInfo(a, live);
  const difference = [];
  if (q.type === '多选' && a.reference && a.answer && a.score < a.points) {
    const missing = [...a.reference].filter((key) => !a.answer.includes(key)).join('');
    const extra = [...a.answer].filter((key) => !a.reference.includes(key)).join('');
    if (missing) difference.push((needsReview(a) ? '按题库漏选 ' : '漏选 ') + displayAnswer(q, missing));
    if (extra) difference.push((needsReview(a) ? '按题库多选 ' : '错选 ') + displayAnswer(q, extra));
  }
  if (a.delta != null) {
    const change = a.delta > 0 ? '+' + fmt(a.delta) : fmt(a.delta);
    difference.push('较上次独立得分 ' + change + ' 分');
  }
  if (a.correction) difference.push('短时订正，独立复测分数另计');
  let steps = '';
  if (a.rubric?.length) {
    const confirmed = a.changes.length && a.score === a.points;
    const caveat =
      a.changes.length && !confirmed
        ? '<p class="note tight">以下保留初次匹配结果，核定总分见复核记录。</p>'
        : '';
    steps =
      caveat +
      `<dl class="rubric">${a.rubric
        .map((item, i) => {
          const hit = confirmed || a.hits[i];
          let explain = a.hits[i] ? '找到依据 · ' + a.hits[i] : '可补写 · ' + item.accept[0];
          if (confirmed) explain = '人工确认 · ' + a.changes.at(-1).reason;
          return `<div class="${hit ? '' : 'miss'}">
        <dt>${esc(item.label)}</dt><dd>${a.original === null && !confirmed ? '待核' : hit ? item.points : 0} / ${item.points}</dd>
        <dd class="explain">${esc(explain)}</dd></div>`;
        })
        .join('')}</dl>`;
  }
  const revisions = a.changes
    .map(
      (change) =>
        `<p class="note">复核 ${fmt(change.old)} → ${fmt(change.score)}　${esc(change.reason)}</p>`
    )
    .join('');
  const correction = `<details>
      <summary>${a.score === null ? '对照依据补录得分' : '复核本题分数'}</summary>
      <form class="controls regrade" data-index="${a.index}">
        ${field('核定得分', `<input type="number" name="score" required step="any" min="0" max="${a.points}" value="${a.score ?? ''}">`)}
        ${a.rubric?.length ? '<p class="note">核定满分表示你已逐项确认所有步骤，包括关键步骤。</p>' : ''}
        ${field('复核依据', '<input name="reason" required placeholder="填写支持这次改分的依据">')}
        <button>保存复核</button>
      </form>
    </details>`;
  return `<div class="answerline inline-gap">
      <div class="line-heading"><b>你的作答</b><span class="note">${esc(a.confidence)}${a.seconds ? ' · ' + Math.round(a.seconds) + ' 秒' : ''}</span></div>
      <p class="readback tight">${esc(displayAnswer(q, a.answer))}</p>
      ${difference.length ? `<p class="blue tight">${esc(difference.join(' · '))}</p>` : ''}
    </div>
    ${steps}
    ${referenceInfo(a, live)}${revisions}${correction}`;
}

function feedback(a) {
  const q = state.items[a.id];
  const last = state.run.pos + 1 >= state.run.ids.length;
  const hidden = a.skip && a.revealed_at == null;
  let title = '先看这次丢分的原因';
  if (needsReview(a)) title = '先核对这道题的依据';
  else if (a.skip) title = hidden ? '本题已跳过' : '补看答案与讲解';
  else if (a.score === null) title = '请核对评分依据';
  else if (a.score === a.points) title = '本题得满分';
  else if (!a.answer) title = '先看答案，再试一次';
  else if (a.score) title = '还有得分点可补';

  let tip = state.tips[a.cause] || '下次延长复习间隔，优先练其他容易丢分的题。';
  if (a.skip) {
    tip = hidden ? '可以现在查看讲解，也可以稍后从复盘记录补看。' : '看完讲解后，合上答案再做一遍。';
  } else if (a.score === null) {
    tip = '请对照参考答案和原文核定得分。';
  } else if (a.correction && a.score === a.points) {
    tip = '当场改对了。稍后再独立做一次，核实能否拿回这几分。';
  } else if (a.mode === '拆题' && !a.cause) {
    tip = '换一道完整题，独立写出所有能得分的步骤。';
  }
  const next = state.items.findIndex(
    (item, i) =>
      item.topic === q.topic && i !== a.id && !state.attempts.some((x) => x.id === i && !x.skip)
  );
  const transfer =
    next >= 0 && a.mode === '拆题' && a.step == null && !a.skip && !state.run.resuming
      ? button('transfer', '换题独立验证', `data-pick="${next}"`, 'action wide')
      : '';
  const proceed = state.run.resuming ? '返回原轮次' : last ? '本轮小结' : '下一题';
  return (
    header(`第 ${a.id + 1} 题 · ${captionFor(a)}　/　${q.topic}`, title) +
    `
    <div class="split feedback-layout ${!a.answer && !hidden ? 'answer-first' : ''}">
      <div class="ruled"><p class="readback">${esc(q.stem)}</p>${scoreInfo(a, true)}</div>
      <aside class="ruled controls">
        ${a.skip ? '' : `<h2>${a.correction ? '订正结果' : '本题得分'}</h2>
        <div class="home-stat blue">${fmt(a.score)} <span class="scale">/ ${a.points}</span></div>`}
        <div class="grading-note">${needsReview(a) && !a.skip
          ? '<h3>依据待复核</h3><p>本次按题库答案计分。核对下方资料后，可在「复核本题分数」中记录依据和得分。</p>'
          : `<h3>${esc(a.cause || '下一步')}</h3><p>${esc(tip)}</p>`}</div>
        ${reviewAction(a, true)}
        ${transfer}
        ${button('next', proceed, '', transfer || hidden ? '' : 'action wide')}
        ${last ? '' : button('end', '结束本轮')}
      </aside>
    </div>`
  );
}

function historyRows(rows, showOriginal = false) {
  return rows
    .map((a) => {
      const q = state.items[a.id];
      const tag =
        a.cause && a.score !== null
          ? `<form class="buttons retag" data-index="${a.index}">
      <select name="cause" aria-label="调整错因">${Object.keys(state.tips)
        .map((c) => option(c, c, a.cause))
        .join('')}</select>
      <button>更新错因</button></form>`
          : '';
      const score = a.skip ? '跳过' : fmt(a.score) + ' / ' + fmt(a.points);
      const detail = showOriginal
        ? `<br><span class="note">原答 ${esc(a.answer || '留白')} · 卷末答案 ${esc(a.reference || '待核')}</span>`
        : '　' + esc([a.retry_of != null ? '重做' : '', a.cause].filter(Boolean).join(' · '));
      return `<details data-attempt="${a.index}">
      <summary><span>第 ${a.id + 1} 题 · ${esc(q.topic)}　${score}${needsReview(a) ? '　<b class="review-flag">依据待复核</b>' : ''}${detail}</span></summary>
      <p class="note">${when(a.at)} · ${captionFor(a)}</p>
      <p class="readback">${esc(q.stem)}</p>${scoreInfo(a)}
      <div class="buttons inline-gap">${reviewAction(a)}${tag}</div></details>`;
    })
    .join('');
}

function records() {
  return (
    header(state.name, '复盘记录', state.run ? '<a class="line-link" href="#practice">继续当前轮次</a>' : '') +
    `
    <div class="split">
      <div class="ruled"><h2>最近作答</h2>
        ${historyRows(state.attempts.slice(-visibleRows).reverse()) || '<p class="inline-gap">提交第一题后，原答和判分依据会出现在这里。</p>'}
        ${visibleRows < state.attempts.length ? button('more', '再显示 40 条') : ''}</div>
      <aside class="ruled"><h2>限时模考</h2>
        ${
          state.exams
            .slice()
            .reverse()
            .map((exam) => {
              const rows = exam.indices.map((i) => state.attempts[i]);
              return `<p class="item">${when(exam.at)} ${exam.timeout ? '到时交卷' : ''}<br>${roundScore(rows)}</p>`;
            })
            .join('') || '<p class="note inline-gap">完成模考后，成绩和未判题量会在这里显示。</p>'
        }
      </aside>
    </div>`
  );
}

function roundScore(rows) {
  const indices = new Set(rows.map((a) => a.index));
  const first = rows.filter((a) => !indices.has(a.retry_of));
  const repeated = rows.length - first.length;
  const skipped = first.filter((a) => a.skip).length;
  rows = first.filter((a) => !a.skip);
  const extra = (skipped ? ` · 跳过 ${skipped} 题` : '') + (repeated ? ` · 重做 ${repeated} 次` : '');
  if (!rows.length) return '暂无得分' + extra;
  const earned = rows.reduce((sum, a) => sum + (a.score || 0), 0);
  const pending = rows.filter((a) => a.score === null).length;
  const full = rows.reduce((sum, a) => sum + a.points, 0);
  const seen = rows.filter((a) => a.mode === '模考' && a.correction).length;
  const exposure = seen ? ` · 含 ${seen} 道近期已见题，仅计卷面分` : '';
  const mock = rows[0]?.mode === '模考';
  const result =
    mock && !pending && rows.length === state.items.length
      ? earned >= state.limit
        ? ' · 模考达线'
        : ' · 距通过线差 ' + fmt(state.limit - earned) + ' 分'
      : '';
  return `${fmt(earned)} / ${fmt(full)} 分${pending ? ' · ' + pending + ' 题待复核' : ''}${result}${exposure}${extra}`;
}

function originalPaper() {
  const rows = state.attempts.filter((a) => a.mode === '原卷录入').sort((a, b) => a.id - b.id);
  const pending = rows.filter((a) => a.score === null);
  const missed = rows.filter((a) => a.score !== null && a.score < a.points);
  const correct = rows.filter((a) => a.score === a.points);
  return header(state.name, '原卷判分') + `
    <div class="split original-paper">
      <div class="ruled">
        <h2>失分题 · ${missed.length} 题</h2>
        ${historyRows(missed, true)}
        ${pending.length ? `<h2 class="bottom">待复核 · ${pending.length} 题</h2>${historyRows(pending, true)}` : ''}
        <details><summary>满分题 · ${correct.length} 题</summary>${historyRows(correct, true)}</details>
      </div>
      <aside class="ruled controls">
        <h2>原卷独立作答 · ${rows.length} 题</h2>
        <p class="prompt blue">${roundScore(rows)}</p>
        <p class="note">按导入时的原答和已复核的分数统计。展开题目可查看原答、参考答案及出处。</p>
        ${reviewIndex(rows)}
        <a class="action" href="#errors">查看失分专项</a>
        <a class="line-link" href="#home">回到今日看板</a>
      </aside>
    </div>`;
}

function summary() {
  const rows = state.last_round.map((i) => state.attempts[i]);
  const mock = rows[0]?.mode === '模考';
  return (
    header(state.name, mock ? '模考已交卷' : '本轮小结') +
    `
    <div class="split">
      <div class="ruled"><h2>逐题复盘</h2>${historyRows(rows)}</div>
      <aside class="ruled controls">
        <h2>${mock ? '本次模考' : rows[0]?.retry_of != null ? '订正得分' : '本轮卷面得分'}</h2>
        <p class="prompt blue">${roundScore(rows)}</p>
        <p class="note">辅导和短时订正单独记录。展开题目可核对得分、修订错因。</p>
        <a class="action" href="#errors">查看失分专项</a>
        <a class="line-link" href="#home">回到今日看板</a>
      </aside>
    </div>`
  );
}

async function create(fields) {
  const data = await api('create', fields);
  use(data);
  await listProjects();
  imported = '';
  wordDraft = null;
  visibleRows = 40;
  changePage('home');
  if (data.duplicate) showMessage('这张同名卷已有记录，已接续原进度。');
}

async function start(mode, params = {}) {
  const minutes = Number($('#budget')?.value || 60);
  await mutate('start', { mode, seconds: minutes * 60, ...params });
  changePage('practice');
}

async function sample(type) {
  const unit = type === 'unit';
  const fields = unit
    ? { name: '单位业务考试 · 演练', limit: 60, goal: 85 }
    : { name: '中会计算 · 演练', limit: 12, goal: 16 };
  await create({ ...fields, sample: type });
  if (state.run) changePage('practice');
  else if (!state.attempts.length) {
    if (unit) await start('快练', { seconds: 300 });
    else await start('拆题', { pick: 0 });
  }
}

async function clickAction(el) {
  const { action, mode, pick, cause, confidence } = el.dataset;
  switch (action) {
    case 'check-source':
      revealReview(el.dataset.index);
      break;
    case 'reveal': {
      const index = Number(el.dataset.index);
      await mutate('reveal', { index });
      if (location.hash === '#practice') {
        render();
      } else {
        if (location.hash === '#errors') {
          visibleRows = Math.max(visibleRows, state.attempts.length - index);
          changePage('history');
        } else render();
        revealReview(index);
      }
      break;
    }
    case 'retry':
      await mutate('retry', { index: Number(el.dataset.index) });
      changePage('practice');
      break;
    case 'sample':
      await sample(el.dataset.sample);
      break;
    case 'wiki':
      changePage('create');
      $('#wiki-library').focus();
      break;
    case 'cloze':
      await addCloze();
      if ($('#wiki-draft')) $('#wiki-draft').open = true;
      break;
    case 'reset-word':
      $('#upload').value = '';
      resetWord();
      break;
    case 'template':
      imported = [$('#paper-text').value.trim(), template].filter(Boolean).join('\n');
      $('#paper-text').value = imported;
      $('#preview').innerHTML = '';
      break;
    case 'preview':
      await preview();
      break;
    case 'more':
      visibleRows += 40;
      render();
      break;
    case 'mock': {
      const minutes = prompt('本次限时模考用多少分钟？计时开始后关闭页面仍会计时。', '30');
      if (minutes !== null) await start('模考', { seconds: Number(minutes) * 60 });
      break;
    }
    case 'start':
      await start(mode, { pick: pick === undefined ? undefined : Number(pick), cause: cause || '' });
      break;
    case 'transfer':
      await mutate('end');
      changePage('home');
      await start('独立', { pick: Number(pick) });
      break;
    case 'end':
      if (state.run.mode === '模考' && !confirm('现在交卷吗？剩余未作答的题目按零分处理。')) return;
      if (
        state.run.mode !== '模考' &&
        state.run.draft &&
        !confirm(state.run.resuming
          ? '放弃这次订正的草稿并返回原轮次？'
          : '结束本轮并放弃当前未提交的草稿？也可以回到看板保留进度。')
      )
        return;
      await mutate('end');
      changePage(state.run ? 'practice' : state.last_round.length ? 'summary' : 'home');
      break;
    case 'skip':
    case 'submit': {
      const answer = readAnswer();
      if (action === 'submit' && confidence === '很确定' && !answer.trim()) {
        throw new Error('请先作答，或选择“没把握”“纯蒙的”留空提交。');
      }
      await mutate(action, { answer, confidence: confidence || '未填' });
      changePage(state.run ? 'practice' : 'summary');
      break;
    }
    case 'next':
      await mutate('next');
      changePage(state.run ? 'practice' : 'summary');
      break;
  }
}

async function onForm(form) {
  const fd = new FormData(form);
  const values = Object.fromEntries(fd);
  if (form.id === 'create-form') {
    if (!wordDraft && previewText !== $('#paper-text').value) throw new Error('内容已改变，请重新核对试卷。');
    await create({ ...values, text: wordDraft ? JSON.stringify(wordDraft.items) : previewText });
  } else if (form.id === 'config-form') {
    await mutate('config', { ...values, scope: fd.getAll('scope') });
    await listProjects();
    changePage('home');
  } else if (form.id === 'result-form') {
    await mutate('result', values);
    changePage('home');
  } else {
    const command = form.classList.contains('regrade') ? 'regrade' : 'retag';
    await mutate(command, { index: Number(form.dataset.index), ...values });
    render();
    showMessage(command === 'retag' ? '错因已更新，专项练习已同步。' : '复核已记录，得分和专项已更新。');
  }
}

page.addEventListener('click', (event) => {
  const target = event.target.closest('button[data-action]');
  if (target) operate(() => clickAction(target));
});
page.addEventListener('submit', (event) => {
  event.preventDefault();
  operate(() => onForm(event.target));
});
page.addEventListener('input', (event) => {
  if (event.target.closest('#answer-panel')) enqueueDraft();
  if (event.target.id === 'paper-text') {
    imported = event.target.value;
    $('#preview').innerHTML = '';
  }
});
page.addEventListener('change', (event) => {
  const target = event.target;
  if (target.id === 'upload' && target.files.length) {
    operate(async () => {
      try {
        await readPaperFile(target);
      } catch (error) {
        target.value = '';
        throw error;
      }
    });
  }
  if (target.id === 'only-questions') {
    const prior = $('[name=prior]');
    const title = $('#create-form [name=name]');
    const blankTitle = wordDraft.title.slice(0, 95) + ' · 重做';
    if (target.checked && title.value === wordDraft.title) title.value = blankTitle;
    if (!target.checked && title.value === blankTitle) title.value = wordDraft.title;
    prior.disabled = target.checked;
    prior.closest('details').hidden = target.checked;
  }
  if (target.id === 'budget' && $('#reason')) {
    $('#reason').textContent = '按 ' + target.value + ' 分钟筛选可完成的题，再按失分和用时排序。';
  }
});
projects.addEventListener('change', () => {
  const target = projects.value;
  syncSwitcher();
  if (!target || projects.disabled) return;
  operate(async () => {
    if (target.startsWith('wiki/')) {
      changePage(target);
      return;
    }
    const fromLibrary = Boolean($('.library-view'));
    await load(target);
    visibleRows = 40;
    changePage(fromLibrary && state.run ? 'practice' : 'home');
  });
});
window.addEventListener('hashchange', () => operate(async () => render()));
window.addEventListener('pagehide', flushDraft);
document.addEventListener('visibilitychange', () => {
  if (document.hidden) flushDraft();
});
window.addEventListener('pageshow', (event) => {
  if (event.persisted && state)
    operate(async () => {
      await load(state.id);
      render();
    });
});
window.addEventListener('focus', () => {
  if (
    state &&
    !state.run &&
    Date.now() / 1000 - state.now > 60 &&
    ['', '#home', '#errors'].includes(location.hash)
  ) {
    operate(async () => {
      await load(state.id);
      render();
    });
  }
});
async function openProject() {
  const [rows, wiki] = await Promise.all([listProjects(), api('wiki_list').catch(() => null)]);
  if (wiki) setLibraryOptions(wiki.libraries);
  const last = localStorage.getItem('currentExam');
  if (rows.length) await load(rows.find((r) => r.id === last)?.id || rows[0].id);
  render(wiki);
  if (!wiki && !$('#wiki-panel')) showMessage('素材库列表暂时无法读取，请打开“导入资料”重试。');
}

async function connectFromFile() {
  const base = 'http://127.0.0.1:18768/';
  page.textContent = '正在连接本机助手…';
  try {
    const res = await fetch(base + 'health', {
      credentials: 'omit',
      redirect: 'error',
      signal: AbortSignal.timeout(2500),
    });
    if (res.ok && (await res.json()).service === 'ExamDuel') {
      location.replace(base + 'study.html' + (location.hash || '#practice'));
      return;
    }
  } catch {
    // 电脑刚登录或助手已退出时，仍可直接从桌面打开。
  }
  page.innerHTML = `<div class="ruled">
    <h1>请启动本机助手</h1>
    <p class="prompt">请先双击游戏文件夹中的“启动游戏.cmd”启动本机服务，再点击“重新连接”。</p>
    <div class="buttons">
      <button class="action" id="reconnect" type="button">重新连接</button>
      <a class="line-link" href="../">打开助手文件夹</a>
    </div></div>`;
  $('#reconnect').onclick = connectFromFile;
}

if (location.protocol === 'file:') {
  document.querySelector('.brand').href = './study.html';
  connectFromFile();
} else {
  operate(openProject);
}
