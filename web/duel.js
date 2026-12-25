'use strict';

const LOCAL_SERVER_ORIGIN = 'http://127.0.0.1:18768';
const ASSETS_NOTICE_TEXT = `【素材来源与使用说明】
本作当前版本的 6 张人物肖像卡（挑战者小舟与做题王各 3 种状态）和 4 张教室/烟花场景背景图，全部为围绕本作原创角色设定、由 AI 图像生成模型全新绘制的水墨漫画风插画，不截取、不使用任何参考视频的画面或帧。
角色均采用通用的中国男高中生原创形象（蓝白运动校服、短发或方框眼镜），不沿用任何特定动漫角色 IP。为避开第三方动漫女性角色形象风险，本作挑战者设定为原创男生小舟，全部人物与背景画面中均不含女性角色。
本项目代码与上述原创美术素材统一按仓库 LICENSE 的 MIT-NC（仅限非商业用途）协议开放使用，允许个人学习与非营利教学，商用需另行取得著作权人书面许可。

【玩法参考说明】
对战节奏与题库领域参考公开网页游戏 Smartest Country（https://smartestcountry.com/）的限时短局问答、Elo 积分与多学科范围思路；本作题库均为自编/公开常识整理，未抓取或复制其私有题库、代码、商标或排行数据，亦不存在真实联网陌生人匹配。`;

const LABELS = 'ABCDEFGHIJ';
const VALID_ROUTES = new Set(['home', 'battle', 'records', 'study', 'settings']);
const PREFS_STORAGE_KEY = 'examDuel.prefs';
const AI_STORAGE_KEY = 'examDuel.aiPrefs';
const SESSION_KEY_STORAGE = 'examDuel.sessionApiKey';

const DIFFICULTY_LABELS = { easy: '轻松', normal: '标准', hard: '高手', expert: '巅峰' };
const ASSIST_LABELS = {
  standard: '标准限时（计排位）',
  relaxed: '宽松限时 +60%（不计排位）',
  untimed: '无压不限时（不计排位）',
};
const ASSIST_SHORT = { standard: '标准限时', relaxed: '宽松限时', untimed: '无压练习' };
const OPPONENT_META = {
  standard: {
    title: '标准答案化身',
    short: '标准答案',
    icon: '标',
    desc: '严格使用本机标准答案，永不答错，按公开基准速度落笔。你满分且更快，就能先手破防。',
    meta: '完全离线 · 判分只认本机标准答案',
  },
  ai: {
    title: 'AI 做题王',
    short: 'AI 做题王',
    icon: 'AI',
    desc: '接入你自己的 OpenAI 兼容 API，开局批量真实作答。答案仍由本机判分，失败题明示回退基准替身。',
    meta: 'Key 默认只存页面内存 · 需主动配置',
  },
  ghost: {
    title: '过去的我 · 历史影子',
    short: '过去的我',
    icon: '影',
    desc: '同题复现你过去的答案与用时，其余按你的中位速度和正确率推演，亲手击败曾经踩坑的自己。',
    meta: '由自习与对战历史共同塑造',
  },
};
const SKILL_META = {
  hint: { name: '排除 / 提示', key: '1', cost: 1, flag: 'canHint', used: 'hintUsed', desc: '排除干扰项或给线索；本题按辅助作答' },
  rewind: { name: '时间回溯', key: '2', cost: 1, flag: 'canRewind', used: 'rewindUsed', desc: '已用时间最多回退 6 秒；每题一次' },
  flow: { name: '心流爆发', key: '3', cost: 3, flag: 'canFlow', used: null, desc: '做题王减速 30%，我方伤害 +25%' },
};
const BADGE_INFO = [
  { id: 'first_win', title: '首胜破防', desc: '赢下第 1 场对战', mark: '胜' },
  { id: 'speed_3', title: '闪电落笔', desc: '单次 3 秒内满分答对', mark: '速' },
  { id: 'combo_5', title: '五连击破', desc: '单场最高连击达到 5', mark: '连' },
  { id: 'perfect', title: '零失误满贯', desc: '无辅助全满分获胜', mark: '满' },
  { id: 'champion', title: '烟花见证者', desc: '通关全部 5 章剧情', mark: '章' },
  { id: 'self_study', title: '自习启航', desc: '在自习教室完成至少 1 次已判分作答', mark: '习' },
  { id: 'ghost_hunter', title: '超越过去', desc: '在「过去的我」模式获胜', mark: '影' },
  { id: 'ai_battler', title: '人机切磋', desc: '完成一场 AI 对手对战', mark: '智' },
];
const REPORT_CATEGORIES = ['答案有误', '题目歧义', '出处过时', '表述不清', '其他'];
const AI_PRESETS = {
  openai: { label: 'OpenAI', baseUrl: 'https://api.openai.com/v1', model: 'gpt-4o-mini', allowLocal: false },
  deepseek: { label: 'DeepSeek', baseUrl: 'https://api.deepseek.com/v1', model: 'deepseek-chat', allowLocal: false },
  kimi: { label: 'Kimi', baseUrl: 'https://api.moonshot.cn/v1', model: 'moonshot-v1-8k', allowLocal: false },
  ollama: { label: '本地 Ollama', baseUrl: 'http://127.0.0.1:11434/v1', model: 'qwen2.5:7b', allowLocal: true },
};

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function appendNodes(node, children) {
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    if (Array.isArray(child)) {
      appendNodes(node, child);
    } else if (child instanceof Node) {
      node.appendChild(child);
    } else {
      node.appendChild(document.createTextNode(String(child)));
    }
  }
}

function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  if (attrs) {
    for (const [key, value] of Object.entries(attrs)) {
      if (value === undefined || value === null || value === false || key === 'style') continue;
      if (key === 'class') node.className = String(value);
      else if (key === 'text') node.textContent = String(value);
      else if (key === 'dataset' && typeof value === 'object') {
        for (const [dk, dv] of Object.entries(value)) {
          if (dv !== undefined && dv !== null) node.dataset[dk] = String(dv);
        }
      } else if (key === 'value') {
        node.value = value;
        if (tag === 'progress') node.setAttribute('value', String(value));
      } else if (key === 'checked') node.checked = Boolean(value);
      else if (key === 'disabled') node.disabled = Boolean(value);
      else if (key === 'hidden') node.hidden = Boolean(value);
      else if (key === 'selected') node.selected = Boolean(value);
      else if (key === 'readOnly') node.readOnly = Boolean(value);
      else if (key === 'multiple') node.multiple = Boolean(value);
      else if (key === 'required') node.required = Boolean(value);
      else if (key.startsWith('on') && typeof value === 'function') {
        node.addEventListener(key.slice(2).toLowerCase(), value);
      } else if (value === true) node.setAttribute(key, '');
      else node.setAttribute(key, String(value));
    }
  }
  appendNodes(node, children);
  return node;
}

function svgEl(tag, attrs = {}, ...children) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value !== undefined && value !== null && key !== 'style') node.setAttribute(key, String(value));
  }
  appendNodes(node, children);
  return node;
}

function newKey() {
  try {
    if (window.crypto && typeof window.crypto.randomUUID === 'function') return window.crypto.randomUUID();
  } catch {
    // Fall through to random hex for non-secure contexts.
  }
  const bytes = new Uint8Array(16);
  try {
    window.crypto.getRandomValues(bytes);
  } catch {
    for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  }
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

function clamp(value, low, high) {
  const n = Number(value);
  if (!Number.isFinite(n)) return low;
  return Math.min(high, Math.max(low, n));
}

function safeLocalGet(key) {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function safeLocalSet(key, value) {
  try {
    window.localStorage.setItem(key, value);
    return true;
  } catch {
    return false;
  }
}

function safeSessionGet(key) {
  try {
    return window.sessionStorage.getItem(key);
  } catch {
    return null;
  }
}

function safeSessionSet(key, value) {
  try {
    if (value === null) window.sessionStorage.removeItem(key);
    else window.sessionStorage.setItem(key, value);
  } catch {
    // Session storage can be disabled; in-memory key still works.
  }
}

function readJsonObject(key) {
  const raw = safeLocalGet(key);
  if (!raw) return {};
  try {
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {};
  } catch {
    return {};
  }
}

function cleanPrefs(raw) {
  const out = { instantSubmit: false, sound: true, volume: 0.5, reducedMotion: false, highContrast: false };
  if (!raw || typeof raw !== 'object') return out;
  for (const key of ['instantSubmit', 'sound', 'reducedMotion', 'highContrast']) {
    if (typeof raw[key] === 'boolean') out[key] = raw[key];
  }
  if (typeof raw.volume === 'number' && Number.isFinite(raw.volume)) out.volume = clamp(raw.volume, 0, 1);
  return out;
}

function loadSavedPrefs() {
  return cleanPrefs(readJsonObject(PREFS_STORAGE_KEY));
}

function hasValidSavedPrefs() {
  const raw = safeLocalGet(PREFS_STORAGE_KEY);
  if (!raw) return false;
  try {
    const parsed = JSON.parse(raw);
    return Boolean(parsed && typeof parsed === 'object' && !Array.isArray(parsed));
  } catch {
    return false;
  }
}

function saveLocalPrefs() {
  safeLocalSet(PREFS_STORAGE_KEY, JSON.stringify(state.prefs));
}

function saveLocalAiPrefs() {
  const safe = {
    baseUrl: String(state.aiConfig.baseUrl || ''),
    model: String(state.aiConfig.model || ''),
    allowLocal: state.aiConfig.allowLocal === true,
    timeoutSec: clamp(Number(state.aiConfig.timeoutSec) || 12, 3, 20),
    rememberKey: state.rememberKey === true,
  };
  safeLocalSet(AI_STORAGE_KEY, JSON.stringify(safe));
}

function loadInitialAiState() {
  const saved = readJsonObject(AI_STORAGE_KEY);
  const aiConfig = {
    baseUrl: typeof saved.baseUrl === 'string' && saved.baseUrl ? saved.baseUrl : 'https://api.openai.com/v1',
    model: typeof saved.model === 'string' && saved.model ? saved.model : 'gpt-4o-mini',
    allowLocal: saved.allowLocal === true,
    timeoutSec: clamp(Number(saved.timeoutSec) || 12, 3, 20),
  };
  const rememberKey = saved.rememberKey === true;
  return { aiConfig, rememberKey, apiKey: rememberKey ? String(safeSessionGet(SESSION_KEY_STORAGE) || '') : '' };
}

const initialAi = loadInitialAiState();

const state = {
  booted: false,
  bootstrapPromise: null,
  route: 'home',
  serverOffset: 0,
  profile: null,
  packs: [],
  chapters: [],
  projects: [],
  recentBattles: [],
  ghostInfo: { sampleCount: 0, medianSeconds: null, accuracy: 0.65, ready: false },
  activeBattle: null,
  legacyAvailable: false,
  legacyLabel: '',
  battle: null,
  battleRevisions: {},
  roundLocalKey: '',
  selectedChoices: new Set(),
  textAnswer: '',
  draftDirty: false,
  draftTimer: null,
  submitting: false,
  recalibrating: false,
  lastClockMs: 0,
  pingFailures: 0,
  pauseOptimistic: false,
  pausePromise: null,
  autoTimeoutSent: false,
  lastTickSecond: null,
  battleWriteChain: Promise.resolve(),
  profileWriteChain: Promise.resolve(),
  starting: false,
  lastStartConfig: null,
  prefs: loadSavedPrefs(),
  localPrefsLoaded: hasValidSavedPrefs(),
  aiConfig: initialAi.aiConfig,
  rememberKey: initialAi.rememberKey,
  apiKey: initialAi.apiKey,
  aiTestResult: null,
  aiExplainText: '',
  aiExplainError: '',
  aiExplainLoading: false,
  freeForm: {
    sourceType: 'packs',
    packIds: ['accounting_finance'],
    projectId: '',
    category: '',
    count: 5,
    opponentMode: 'standard',
    assist: 'standard',
    difficulty: 'normal',
    allowRubric: false,
  },
  storyForm: { opponentMode: 'standard', assist: 'standard' },
  recordsFilter: 'unmastered',
  unlockInfo: null,
  legacyImportText: '',
  importStatusText: '',
  freeStartStatus: '',
  recordsStatusText: '',
  studyIframeInit: false,
  fileCheckTimer: null,
};

function setStatusText(stateKey, selector, text) {
  state[stateKey] = String(text || '');
  const box = $(selector);
  if (box) box.textContent = state[stateKey];
}

class SoundFX {
  constructor() {
    this.ctx = null;
    this.unlocked = false;
  }

  unlock() {
    if (this.unlocked && this.ctx) {
      if (this.ctx.state === 'suspended') this.ctx.resume().catch(() => {});
      return;
    }
    try {
      const Ctor = window.AudioContext || window.webkitAudioContext;
      if (!Ctor) return;
      this.ctx = this.ctx || new Ctor();
      if (this.ctx.state === 'suspended') this.ctx.resume().catch(() => {});
      this.unlocked = true;
    } catch {
      this.ctx = null;
    }
  }

  tone(freq, startOffset, duration, gainValue, type = 'sine') {
    if (!this.ctx) return;
    try {
      const now = this.ctx.currentTime + startOffset;
      const osc = this.ctx.createOscillator();
      const gain = this.ctx.createGain();
      osc.type = type;
      osc.frequency.setValueAtTime(freq, now);
      gain.gain.setValueAtTime(0.0001, now);
      gain.gain.exponentialRampToValueAtTime(Math.max(0.0002, gainValue), now + 0.012);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + duration);
      osc.connect(gain);
      gain.connect(this.ctx.destination);
      osc.start(now);
      osc.stop(now + duration + 0.02);
    } catch {
      // Ignore audio graph errors.
    }
  }

  play(kind) {
    if (!state.prefs.sound || state.prefs.volume <= 0 || document.hidden) return;
    try {
      this.unlock();
      if (!this.ctx) return;
      const v = 0.11 * clamp(state.prefs.volume, 0, 1);
      if (kind === 'select') {
        this.tone(520, 0, 0.07, v, 'triangle');
      } else if (kind === 'correct') {
        this.tone(523.25, 0, 0.12, v);
        this.tone(659.25, 0.08, 0.13, v);
        this.tone(783.99, 0.16, 0.2, v);
      } else if (kind === 'wrong') {
        this.tone(220, 0, 0.18, v, 'triangle');
        this.tone(164.81, 0.12, 0.24, v, 'triangle');
      } else if (kind === 'skill') {
        this.tone(440, 0, 0.1, v, 'triangle');
        this.tone(660, 0.07, 0.14, v, 'sine');
        this.tone(880, 0.14, 0.2, v * 0.8, 'sine');
      } else if (kind === 'tick') {
        this.tone(880, 0, 0.045, v * 0.55, 'square');
      } else if (kind === 'win') {
        [523.25, 659.25, 783.99, 1046.5].forEach((f, i) => this.tone(f, i * 0.11, 0.3, v));
      } else if (kind === 'lose') {
        [392, 349.23, 293.66].forEach((f, i) => this.tone(f, i * 0.14, 0.26, v, 'triangle'));
      }
    } catch {
      // Audio must never break gameplay.
    }
  }
}

const sound = new SoundFX();

function redactSecrets(text) {
  let out = String(text ?? '发生未知错误');
  const candidates = [state.apiKey];
  const keyInput = $('#ai-api-key');
  if (keyInput) candidates.push(keyInput.value);
  for (const secret of candidates) {
    if (typeof secret === 'string' && secret.length >= 3) out = out.split(secret).join('***');
  }
  return out;
}

async function api(action, fields = {}, options = {}) {
  const request = { action, ...fields };
  const init = {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'same-origin',
    body: JSON.stringify(request),
  };
  if (options.keepalive) init.keepalive = true;
  if (options.timeoutMs) init.signal = AbortSignal.timeout(options.timeoutMs);
  let res;
  try {
    res = await fetch('/api', init);
  } catch (error) {
    if (error && error.name === 'TimeoutError') throw new Error('请求本机服务超时，请稍后重试');
    throw new Error('无法连接本机游戏服务，请确认「启动游戏.cmd」正在运行');
  }
  let data = {};
  try {
    data = await res.json();
  } catch {
    data = {};
  }
  if (!res.ok) {
    const err = new Error(redactSecrets(data.error || `请求失败（${res.status}）`));
    err.status = res.status;
    if (data && typeof data === 'object') {
      for (const [key, value] of Object.entries(data)) {
        if (key !== 'error') err[key] = value;
      }
    }
    throw err;
  }
  return data;
}

let toastTimer = null;
function showToast(message, kind = 'info', duration = 3600) {
  const region = $('#toast-region');
  const live = $('#live-region');
  const text = redactSecrets(message);
  if (live) live.textContent = text;
  if (!region) return;
  clearTimeout(toastTimer);
  region.replaceChildren(h('div', { class: `toast ${kind === 'error' ? 'toast-error' : kind === 'ok' ? 'toast-ok' : ''}`, text }));
  toastTimer = setTimeout(() => {
    region.replaceChildren();
  }, duration);
}

function announce(message) {
  const live = $('#live-region');
  if (live) live.textContent = redactSecrets(message);
}

/* Accessible modal stack */
const modalStack = [];
let modalSeq = 0;

function focusableIn(container) {
  return $$('button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])', container)
    .filter((node) => !node.hidden && node.getClientRects().length > 0);
}

function openModal(options) {
  modalSeq += 1;
  const titleId = `modal-title-${modalSeq}`;
  const previousFocus = document.activeElement;
  const dismissible = options.dismissible !== false;
  const body = h('div', { class: 'modal-body' });
  appendNodes(body, [options.body || []]);
  const closeBtn = dismissible
    ? h('button', { type: 'button', class: 'modal-close', 'aria-label': '关闭弹窗', 'data-modal-close': 'true', text: '×' })
    : null;
  const heading = h('h2', { id: titleId, tabindex: '-1', text: options.title || '提示' });
  const section = h(
    'section',
    { class: `modal-card ${options.wide ? 'modal-wide' : ''}`, role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': titleId },
    h('div', { class: 'modal-header' }, heading, closeBtn),
    body,
  );
  let footer = null;
  if (options.footer && (Array.isArray(options.footer) ? options.footer.length : true)) {
    footer = h('div', { class: 'modal-footer' });
    appendNodes(footer, [options.footer]);
    section.appendChild(footer);
  }
  const backdrop = h('div', { class: 'modal-backdrop' }, section);
  const entry = {
    id: modalSeq,
    kind: options.kind || '',
    backdrop,
    section,
    body,
    footer,
    dismissible,
    previousFocus,
    onClose: options.onClose || null,
    closed: false,
  };
  backdrop.addEventListener('mousedown', (event) => {
    if (event.target === backdrop && dismissible) closeModal(entry, 'backdrop');
  });
  modalStack.push(entry);
  $('#modal-root').appendChild(backdrop);
  document.body.classList.add('modal-open');
  const initial = options.initialSelector ? $(options.initialSelector, section) : null;
  const target = initial || focusableIn(section)[0] || heading;
  setTimeout(() => {
    if (!entry.closed && target.isConnected) target.focus({ preventScroll: true });
  }, 0);
  return entry;
}

function closeModal(entry, reason = 'close') {
  if (!entry || entry.closed) return;
  entry.closed = true;
  const index = modalStack.indexOf(entry);
  if (index >= 0) modalStack.splice(index, 1);
  entry.backdrop.remove();
  if (!modalStack.length) document.body.classList.remove('modal-open');
  if (typeof entry.onClose === 'function') {
    try {
      entry.onClose(reason);
    } catch {
      // Ignore close callback errors.
    }
  }
  if (reason !== 'route') {
    const fallback = document.querySelector('[data-action="open-rules"]');
    const target = entry.previousFocus && entry.previousFocus.isConnected && !entry.previousFocus.hidden
      ? entry.previousFocus
      : fallback;
    if (target && typeof target.focus === 'function') {
      setTimeout(() => {
        if (target.isConnected) target.focus({ preventScroll: true });
      }, 0);
    }
  }
}

function closeTopModal() {
  const top = modalStack[modalStack.length - 1];
  if (top && top.dismissible) closeModal(top, 'escape');
}

function closeAllModals(reason = 'route') {
  while (modalStack.length) closeModal(modalStack[modalStack.length - 1], reason);
}

function confirmDialog({ title, message, confirmText = '确认', cancelText = '取消', danger = false }) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      resolve(value);
    };
    const entry = openModal({
      title,
      kind: 'confirm',
      body: h('p', { text: message }),
      footer: [
        h('button', {
          type: 'button',
          class: 'btn btn-ghost',
          'data-action': 'confirm-cancel',
          onclick: () => {
            finish(false);
            closeModal(entry, 'cancel');
          },
          text: cancelText,
        }),
        h('button', {
          type: 'button',
          class: `btn ${danger ? 'btn-danger' : 'btn-primary'}`,
          'data-action': 'confirm-ok',
          onclick: () => {
            finish(true);
            closeModal(entry, 'confirm');
          },
          text: confirmText,
        }),
      ],
      onClose: () => finish(false),
    });
  });
}

function setGlobalBanner(message, kind = 'info', actionLabel = '', onAction = null) {
  const banner = $('#global-banner');
  if (!banner) return;
  if (!message) {
    banner.hidden = true;
    banner.replaceChildren();
    return;
  }
  banner.hidden = false;
  const children = [h('span', { text: message })];
  if (actionLabel && onAction) {
    children.push(h('button', { type: 'button', class: 'btn btn-small btn-ghost', text: actionLabel, onclick: onAction }));
  }
  banner.replaceChildren(h('div', { class: `notice-banner ${kind === 'error' ? 'feedback-bad' : ''}` }, h('div', { class: 'btn-row' }, ...children)));
}

// State sync, preferences and profile writes
function applyPreferencesToDom() {
  document.body.classList.toggle('reduced-motion', Boolean(state.prefs.reducedMotion));
  document.body.classList.toggle('high-contrast', Boolean(state.prefs.highContrast));
  document.body.classList.toggle('sound-muted', !state.prefs.sound);
}

function updateHeaderStatus() {
  const pill = $('#header-rating');
  if (pill && state.profile) {
    const rating = Number.isFinite(Number(state.profile.rating)) ? Math.round(Number(state.profile.rating)) : 1200;
    const title = state.profile.rankTitle || '自习起步';
    pill.textContent = `${rating} · ${title}`;
    pill.setAttribute('aria-label', `当前玩家 ${state.profile.nickname || '小舟'}，积分 ${rating}，段位 ${title}，查看战绩`);
  }
  const battlePill = $('#active-battle-pill');
  if (battlePill) {
    const active = state.activeBattle;
    const hasActive = Boolean(active && active.id && active.phase !== 'finished');
    battlePill.hidden = !hasActive;
    if (hasActive) {
      const currentId = state.battle && state.route === 'battle' && state.battle.id === active.id && state.battle.phase !== 'finished';
      battlePill.hidden = Boolean(currentId);
      battlePill.textContent = `继续对战 · 第 ${Number(active.roundIndex || 0) + 1}/${active.totalRounds || '?'} 题`;
    }
  }
}

function updateBodyClasses() {
  const inQuestion = state.route === 'battle' && state.battle && state.battle.phase === 'question';
  document.body.classList.toggle('battle-question-active', Boolean(inQuestion));
  applyPreferencesToDom();
}

function applyProfile(profile, { applyServerPrefs = false } = {}) {
  if (!profile || typeof profile !== 'object') return;
  state.profile = profile;
  if (applyServerPrefs && profile.preferences && typeof profile.preferences === 'object') {
    state.prefs = state.localPrefsLoaded
      ? cleanPrefs({ ...profile.preferences, ...state.prefs })
      : cleanPrefs(profile.preferences);
    saveLocalPrefs();
  }
  applyPreferencesToDom();
  updateHeaderStatus();
}

function updateClockFrom(serverNowMs) {
  const n = Number(serverNowMs);
  if (Number.isFinite(n) && n > 0) state.serverOffset = n - performance.now();
}

function estimatedServerNow() {
  return performance.now() + state.serverOffset;
}

function effectiveNowForBattle(b) {
  if (!b) return estimatedServerNow();
  if (b.paused && b.pausedAtMs) return Number(b.pausedAtMs);
  if (state.pauseOptimistic) {
    const base = b.roundState && Number.isFinite(Number(b.roundState.elapsedMs)) ? Number(b.roundState.elapsedMs) : 0;
    return Number(b.roundState?.openedMs || 0) + base;
  }
  return estimatedServerNow();
}

function currentElapsedMs() {
  const b = state.battle;
  if (!b || !b.roundState) return 0;
  const opened = Number(b.roundState.openedMs || 0);
  if (b.phase !== 'question') {
    return Number(b.feedback?.elapsedMs ?? b.roundState.elapsedMs ?? 0);
  }
  return Math.max(0, effectiveNowForBattle(b) - opened);
}

function applyBattlePayload(out, { render = true } = {}) {
  const b = out && out.battle ? out.battle : null;
  if (b && b.id) {
    const prevRev = state.battleRevisions[b.id] || 0;
    const nextRev = Number(b.revision || prevRev || 1);
    if (nextRev >= prevRev || state.battle?.id !== b.id) {
      state.battleRevisions[b.id] = nextRev;
      state.battle = b;
      state.activeBattle = b.phase === 'finished' ? null : b;
      updateClockFrom(b.serverNowMs || out.serverNowMs);
      syncRoundLocal(b);
    }
  }
  if (out && out.profile) applyProfile(out.profile);
  if (out && out.unlockInfo) {
    state.unlockInfo = out.unlockInfo;
    announceUnlocks(out.unlockInfo);
  }
  updateHeaderStatus();
  updateBodyClasses();
  if (render && state.route === 'battle') renderBattle();
}

function announceUnlocks(info) {
  const names = [];
  if (Array.isArray(info.badges)) {
    for (const id of info.badges) {
      const meta = getBadgeCatalog().find((b) => b.id === id);
      if (meta) names.push(meta.title);
    }
  }
  if (names.length) showToast(`解锁徽章：${names.join('、')}`, 'ok', 4600);
}

function getBadgeCatalog() {
  const fromServer = state.profile?.badgeCatalog;
  const source = Array.isArray(fromServer) && fromServer.length ? fromServer : BADGE_INFO;
  return source.map((item) => {
    const fallback = BADGE_INFO.find((b) => b.id === item.id) || {};
    return { id: item.id, title: item.title || fallback.title || item.id, desc: item.desc || fallback.desc || '', mark: fallback.mark || '徽' };
  });
}

function isBadgeUnlocked(id) {
  if (state.profile?.badges && typeof state.profile.badges === 'object' && !Array.isArray(state.profile.badges)) {
    return Boolean(state.profile.badges[id]);
  }
  if (Array.isArray(state.profile?.badges)) {
    return state.profile.badges.some((b) => (typeof b === 'string' ? b === id : b && b.id === id));
  }
  if (Array.isArray(state.profile?.badgeList)) {
    return state.profile.badgeList.some((b) => b.id === id && Boolean(b.unlockedAt));
  }
  return false;
}

function enqueueBattle(task) {
  const run = state.battleWriteChain.then(task, task);
  state.battleWriteChain = run.catch(() => {});
  return run;
}

async function refreshBootstrap({ silent = false, render = true } = {}) {
  if (state.bootstrapPromise) return state.bootstrapPromise;
  state.bootstrapPromise = (async () => {
    try {
      const data = await api('duel_bootstrap');
      updateClockFrom(data.serverNowMs);
      state.packs = Array.isArray(data.packs) ? data.packs : [];
      state.chapters = Array.isArray(data.chapters) ? data.chapters : [];
      state.projects = Array.isArray(data.projects) ? data.projects : [];
      state.recentBattles = Array.isArray(data.recentBattles) ? data.recentBattles : [];
      state.ghostInfo = data.ghostInfo && typeof data.ghostInfo === 'object' ? data.ghostInfo : state.ghostInfo;
      state.legacyAvailable = Boolean(data.legacyAvailable);
      state.legacyLabel = String(data.legacyLabel || '');
      const active = data.activeBattle && data.activeBattle.battle ? data.activeBattle.battle : data.activeBattle;
      state.activeBattle = active && active.id && active.phase !== 'finished' ? active : null;
      applyProfile(data.profile, { applyServerPrefs: true });
      state.booted = true;
      setGlobalBanner('');
      if (render) renderCurrentRoute({ preserveFocus: true });
      updateHeaderStatus();
      return data;
    } catch (error) {
      if (!silent) {
        setGlobalBanner(
          `读取本机数据失败：${error.message}（请确认已通过「启动游戏.cmd」启动服务）`,
          'error',
          '重新加载',
          () => refreshBootstrap(),
        );
        if (!state.packs.length && state.route === 'home') renderHomeError(error.message);
      }
      return null;
    } finally {
      state.bootstrapPromise = null;
    }
  })();
  return state.bootstrapPromise;
}

function queuePreferenceSave() {
  saveLocalPrefs();
  applyPreferencesToDom();
  state.profileWriteChain = state.profileWriteChain
    .then(async () => {
      if (!state.profile) return;
      try {
        const out = await api('duel_update_profile', {
          rev: state.profile.revision,
          key: newKey(),
          preferences: { ...state.prefs },
        });
        if (out.profile) applyProfile(out.profile);
      } catch (error) {
        if (error.status === 409) {
          await refreshBootstrap({ silent: true, render: false });
        }
        showToast(`偏好已保存在本机浏览器（档案同步提示：${error.message}）`, 'error', 4200);
      }
    })
    .catch(() => {});
  return state.profileWriteChain;
}

function updateStoryFlag(key, value) {
  state.profileWriteChain = state.profileWriteChain
    .then(async () => {
      const out = await api('duel_update_profile', {
        rev: state.profile?.revision || 1,
        key: newKey(),
        storyFlags: { [key]: Boolean(value) },
      });
      if (out.profile) applyProfile(out.profile);
      renderCurrentRoute({ preserveFocus: true });
      showToast('剧情设置已保存', 'ok');
    })
    .catch(async (error) => {
      if (error.status === 409) await refreshBootstrap({ silent: true });
      showToast(error.message, 'error');
      renderCurrentRoute({ preserveFocus: true });
    });
  return state.profileWriteChain;
}

/* AI config helpers (Key stays in memory or optional sessionStorage) */
function syncAiFieldsFromDom() {
  const base = $('#ai-base-url');
  const model = $('#ai-model');
  const key = $('#ai-api-key');
  const allow = $('#ai-allow-local');
  const timeout = $('#ai-timeout');
  const remember = $('#ai-remember-key');
  if (base) state.aiConfig.baseUrl = base.value.trim();
  if (model) state.aiConfig.model = model.value.trim();
  if (timeout) state.aiConfig.timeoutSec = clamp(Math.round(Number(timeout.value) || 12), 3, 20);
  if (allow) state.aiConfig.allowLocal = allow.checked === true;
  if (key) state.apiKey = key.value;
  if (remember) {
    state.rememberKey = remember.checked === true;
    safeSessionSet(SESSION_KEY_STORAGE, state.rememberKey && state.apiKey ? state.apiKey : null);
  }
  saveLocalAiPrefs();
}

function getAiConfigForRequest() {
  syncAiFieldsFromDom();
  return {
    baseUrl: String(state.aiConfig.baseUrl || '').trim(),
    model: String(state.aiConfig.model || '').trim(),
    apiKey: String(state.apiKey || ''),
    allowLocal: state.aiConfig.allowLocal === true,
    timeoutSec: clamp(Math.round(Number(state.aiConfig.timeoutSec) || 12), 3, 20),
  };
}

function checkAiFormReady(showModalOnMissing = true) {
  const cfg = getAiConfigForRequest();
  if (!cfg.baseUrl || !cfg.model) {
    if (showModalOnMissing) {
      let entry = null;
      entry = openModal({
        title: '需要先填写 AI 接口',
        body: h('p', { text: 'AI 做题王需要接口地址（baseUrl）与模型名称（model）。Key 是否需要取决于你的服务，但接口地址和模型不能为空。' }),
        footer: [
          h('button', { type: 'button', class: 'btn btn-ghost', 'data-modal-close': 'true', text: '取消' }),
          h('button', {
            type: 'button',
            class: 'btn btn-primary',
            text: '去设置 AI 接口',
            onclick: () => {
              closeModal(entry);
              location.hash = '#settings';
            },
          }),
        ],
      });
    }
    return false;
  }
  return true;
}

/* Round draft and answer helpers */
function isTextAnswerType(q) {
  return q && (q.type === '填空' || q.type === '简答');
}

function sortChoiceSet(set) {
  return Array.from(set).sort((a, b) => {
    const ia = LABELS.indexOf(a);
    const ib = LABELS.indexOf(b);
    return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
  });
}

function parseDraftChoices(q, draft) {
  const out = new Set();
  if (!q || typeof draft !== 'string' || !draft.trim()) return out;
  if (q.type === '判断') {
    const d = draft.trim();
    if (d === '对' || d === '正确') out.add(q.options[0] || '对');
    else if (d === '错' || d === '错误') out.add(q.options[1] || '错');
    return out;
  }
  if (q.type === '单选' || q.type === '多选') {
    for (const ch of draft.toUpperCase()) {
      if (LABELS.slice(0, q.options.length).includes(ch)) out.add(ch);
    }
  }
  return out;
}

/* Interruption guard (R11) */
const RECOVERED_PAUSE_TEXT =
  '连接中断保护已自动暂停：本次答案/操作尚未生效，点击「继续作答」后请重新提交。';
const INTERRUPT_PAUSED_TEXT =
  '连接中断保护已自动暂停：计时已在最后心跳时刻冻结，点击「继续作答」后从剩余时间继续。';

function snapshotLocalDraft() {
  return {
    selected: new Set(state.selectedChoices),
    text: state.textAnswer,
    dirty: state.draftDirty,
  };
}

function restoreLocalDraft(snapshot) {
  if (!snapshot) return;
  state.selectedChoices = new Set(snapshot.selected);
  state.textAnswer = snapshot.text;
  state.draftDirty = true;
}

function handleRecoveredPause(out, snapshot, { render = true } = {}) {
  applyBattlePayload(out, { render: false });
  restoreLocalDraft(snapshot);
  state.submitting = false;
  state.autoTimeoutSent = false;
  clearTimeout(state.draftTimer);
  state.draftTimer = null;
  setSubmittingDom(false);
  if (state.route === 'battle' && render) renderBattle();
  revealPausedBanner();
  showToast(RECOVERED_PAUSE_TEXT, 'info', 6000);
}

function isInterruptionPause(b) {
  return Boolean(b && b.paused && typeof b.pauseReason === 'string' && b.pauseReason.includes('中断'));
}

// 暂停横幅在页面顶部，而玩家通常已滚到题目区；不在视野内就滚进来，避免只看到提示却找不到「继续作答」。
function revealPausedBanner() {
  if (state.route !== 'battle' || document.hidden || modalStack.length > 0) return;
  const banner = $('#paused-banner');
  if (!banner || !banner.getClientRects().length) return;
  const rect = banner.getBoundingClientRect();
  if (rect.top >= 0 && rect.bottom <= window.innerHeight) return;
  banner.scrollIntoView({ block: 'center', behavior: state.prefs.reducedMotion ? 'auto' : 'smooth' });
}

function noteClockJump() {
  const now = Date.now();
  const gap = state.lastClockMs ? now - state.lastClockMs : 0;
  state.lastClockMs = now;
  return gap > 8000;
}

async function recalibrateBattle() {
  if (state.recalibrating || state.submitting) return;
  const b = state.battle;
  if (!b || b.phase !== 'question') return;
  const id = b.id;
  const snapshot = snapshotLocalDraft();
  state.recalibrating = true;
  try {
    const reloaded = await silentReloadBattle(id);
    const cur = state.battle;
    if (reloaded && cur && cur.id === id && cur.phase === 'question') {
      state.autoTimeoutSent = false;
      state.pingFailures = 0;
      const interrupted = isInterruptionPause(cur);
      if (snapshot.dirty) restoreLocalDraft(snapshot);
      if (interrupted) showToast(INTERRUPT_PAUSED_TEXT, 'info', 6000);
      else if (snapshot.dirty && !cur.paused) scheduleDraft(300);
    }
  } finally {
    state.recalibrating = false;
  }
  if (state.route === 'battle') renderCurrentRoute({ preserveFocus: true });
  if (isInterruptionPause(state.battle)) revealPausedBanner();
}

function syncRoundLocal(b, force = false) {
  if (!b) return;
  const key = `${b.id}:${b.roundIndex}`;
  if (force || state.roundLocalKey !== key) {
    state.roundLocalKey = key;
    state.selectedChoices = parseDraftChoices(b.question, b.roundState?.draft);
    state.textAnswer = isTextAnswerType(b.question) ? String(b.roundState?.draft || '') : '';
    state.draftDirty = false;
    state.autoTimeoutSent = false;
    state.lastTickSecond = null;
    state.aiExplainText = '';
    state.aiExplainError = '';
    state.aiExplainLoading = false;
    state.submitting = false;
    state.pauseOptimistic = false;
    clearTimeout(state.draftTimer);
  } else if (!state.draftDirty && b.phase === 'question' && !state.submitting) {
    const input = $('#battle-answer-input');
    if (!input || document.activeElement !== input) {
      state.selectedChoices = parseDraftChoices(b.question, b.roundState?.draft);
      if (isTextAnswerType(b.question)) state.textAnswer = String(b.roundState?.draft || '');
    }
  }
}

function canInteract() {
  const b = state.battle;
  return Boolean(
    b &&
      b.phase === 'question' &&
      !b.paused &&
      !state.pauseOptimistic &&
      !state.submitting &&
      !state.recalibrating &&
      modalStack.length === 0,
  );
}

function optionValueForIndex(q, index) {
  if (q.type === '判断') return String(q.options[index] || (index === 0 ? '对' : '错'));
  return LABELS[index] || '';
}

function normalizeKeyboardOption(q, letter) {
  const idx = LABELS.indexOf(letter.toUpperCase());
  if (idx < 0 || idx >= (q.options || []).length) return null;
  return optionValueForIndex(q, idx);
}

function draftValueNow() {
  const b = state.battle;
  if (!b || !b.question) return '';
  const input = $('#battle-answer-input');
  if (input) state.textAnswer = input.value;
  if (isTextAnswerType(b.question)) return state.textAnswer;
  const values = sortChoiceSet(state.selectedChoices);
  if (b.question.type === '多选') return values.join('');
  return values[0] || '';
}

function updateOptionsDom() {
  $$('#options-grid .option-btn').forEach((btn) => {
    const selected = state.selectedChoices.has(btn.dataset.value);
    btn.classList.toggle('is-selected', selected);
    btn.setAttribute('aria-pressed', selected ? 'true' : 'false');
    const stateSpan = $('.option-state', btn);
    if (stateSpan) {
      stateSpan.textContent = btn.disabled && btn.classList.contains('is-eliminated') ? '已排除' : selected ? '已选' : '';
    }
  });
}

function chooseOption(value) {
  if (!canInteract()) return;
  const b = state.battle;
  const q = b.question;
  if (!q || !Array.isArray(q.options)) return;
  let val = String(value);
  let index = -1;
  if (q.type === '判断') {
    if (val === 'A' || val === 'a') val = String(q.options[0] || '对');
    else if (val === 'B' || val === 'b') val = String(q.options[1] || '错');
    index = q.options.indexOf(val);
  } else {
    val = val.toUpperCase();
    index = LABELS.indexOf(val);
    if (index < 0 || index >= q.options.length) return;
  }
  if (index < 0) return;
  if (Array.isArray(b.roundState?.hidden) && b.roundState.hidden.includes(index)) {
    showToast('这个干扰项已被排除，请选其它选项');
    return;
  }
  if (q.type === '多选') {
    if (state.selectedChoices.has(val)) state.selectedChoices.delete(val);
    else state.selectedChoices.add(val);
  } else {
    state.selectedChoices = new Set([val]);
  }
  state.draftDirty = true;
  sound.play('select');
  updateOptionsDom();
  if (state.prefs.instantSubmit && q.type === '单选') {
    clearTimeout(state.draftTimer);
    performSubmit(false);
  } else {
    scheduleDraft(q.type === '多选' ? 280 : 120);
  }
}

function scheduleDraft(delay = 450) {
  clearTimeout(state.draftTimer);
  state.draftDirty = true;
  state.draftTimer = setTimeout(() => {
    state.draftTimer = null;
    flushDraft();
  }, delay);
}

function flushDraft() {
  const b = state.battle;
  if (!b || b.phase !== 'question' || b.paused || state.submitting) return;
  const value = draftValueNow();
  if (!value && !state.draftDirty) return;
  const round = b.roundIndex;
  const battleId = b.id;
  enqueueBattle(async () => {
    if (!state.battle || state.battle.id !== battleId || state.battle.roundIndex !== round) return;
    if (state.battle.phase !== 'question' || state.battle.paused) return;
    const snapshot = snapshotLocalDraft();
    try {
      const out = await api('duel_draft', {
        id: battleId,
        rev: state.battle.revision,
        key: newKey(),
        answer: value,
      });
      if (out.recoveredPause === true) {
        handleRecoveredPause(out, snapshot);
        return;
      }
      if (out.battle && state.battle && out.battle.id === battleId && out.battle.roundIndex === round) {
        const rev = Number(out.battle.revision || 0);
        if (rev >= Number(state.battle.revision || 0)) {
          state.battle = out.battle;
          state.battleRevisions[battleId] = rev;
          updateClockFrom(out.battle.serverNowMs);
          if (!state.submitting) state.draftDirty = false;
        }
      }
    } catch (error) {
      if (error.status !== 409) return;
      const reloaded = await silentReloadBattle(battleId);
      const cur = state.battle;
      if (!reloaded || !cur || cur.id !== battleId || cur.roundIndex !== round || cur.phase !== 'question') return;
      if (isInterruptionPause(cur)) {
        handleRecoveredPause({ battle: cur, profile: state.profile }, snapshot);
        return;
      }
      // 草稿没落地就被服务端旧草稿覆盖会让玩家白写一遍，这里保留本地输入待重发。
      if (!String(cur.roundState?.draft || '').trim()) restoreLocalDraft(snapshot);
      if (state.route === 'battle') renderBattle({ preserveFocus: true });
    }
  });
}

function setSubmittingDom(on, label = '') {
  const root = $('#route-battle');
  if (!root) return;
  root.classList.toggle('is-submitting', Boolean(on));
  $$('.option-btn, .skill-btn, #submit-answer-btn, #blank-answer-btn', root).forEach((btn) => {
    if (on) btn.disabled = true;
  });
  const status = $('#submit-status');
  if (status) status.textContent = label || (on ? '正在交卷判分…' : '');
}

async function silentReloadBattle(expectedId = null) {
  const id = expectedId || state.battle?.id || state.activeBattle?.id;
  if (!id) return null;
  try {
    const out = await api('duel_load', { id });
    if (out.battle) {
      state.battle = out.battle;
      state.battleRevisions[out.battle.id] = Number(out.battle.revision || 1);
      state.activeBattle = out.battle.phase === 'finished' ? null : out.battle;
      updateClockFrom(out.battle.serverNowMs);
      syncRoundLocal(out.battle);
    }
    if (out.profile) applyProfile(out.profile);
    updateHeaderStatus();
    updateBodyClasses();
    return out.battle || null;
  } catch {
    return null;
  }
}

async function performSubmit(timeout = false, { allowBlank = false } = {}) {
  const b = state.battle;
  if (!b || b.phase !== 'question' || state.submitting || state.recalibrating) return;
  if (b.paused || state.pauseOptimistic) {
    showToast('当前处于暂停保护，请先点击「继续作答」', 'info');
    return;
  }
  clearTimeout(state.draftTimer);
  const value = draftValueNow();
  if (!timeout && !allowBlank && !String(value).trim()) {
    showToast('请先选择或填写答案；确定不会时可点击「交白卷」');
    const firstOption = $('#options-grid .option-btn:not(:disabled)');
    const input = $('#battle-answer-input');
    (input || firstOption)?.focus();
    return;
  }

  const battleId = b.id;
  const round = b.roundIndex;
  const submitKey = newKey();
  const clientElapsedMs = Math.max(0, Math.round(currentElapsedMs()));
  const snapshot = snapshotLocalDraft();
  state.draftDirty = false;
  state.submitting = true;
  setSubmittingDom(true, timeout ? '到时交卷，正在判分…' : '交卷判分中…');

  try {
    const out = await enqueueBattle(async () => {
      let lastError = null;
      for (let attempt = 0; attempt < 5; attempt += 1) {
        const current = state.battle;
        if (!current || current.id !== battleId || current.roundIndex !== round) return null;
        if (current.phase === 'feedback') return { battle: current, profile: state.profile, already: true };
        if (current.paused) throw new Error('对战已暂停，本次未扣时间；请先继续作答');
        try {
          return await api(
            'duel_submit',
            {
              id: battleId,
              rev: current.revision,
              key: submitKey,
              answer: value,
              timeout: Boolean(timeout),
              clientElapsedMs,
              round,
            },
            { keepalive: timeout },
          );
        } catch (error) {
          lastError = error;
          const rs = current.roundState || {};
          const stillBeforeDeadline = rs.limitMs != null && estimatedServerNow() < Number(rs.openedMs) + Number(rs.limitMs);
          if (timeout && error.status === 400 && (stillBeforeDeadline || /尚未|未到|不能提前/.test(error.message)) && attempt < 4) {
            await sleep(140);
            continue;
          }
          if (error.status === 409) {
            await silentReloadBattle(battleId);
            if (state.battle && state.battle.roundIndex === round && state.battle.phase === 'feedback') {
              return { battle: state.battle, profile: state.profile, already: true };
            }
            if (state.battle && state.battle.roundIndex === round && isInterruptionPause(state.battle)) {
              return { battle: state.battle, profile: state.profile, recoveredPause: true };
            }
          }
          throw error;
        }
      }
      throw lastError || new Error('交卷未完成，请重试');
    });

    state.submitting = false;
    if (out && out.recoveredPause === true) {
      handleRecoveredPause(out, snapshot);
      return;
    }
    if (out && out.battle) {
      applyBattlePayload(out, { render: false });
      const kind = out.battle.feedback?.outcomeKind;
      if (kind === 'fast_win' || kind === 'slow_win' || kind === 'assisted_win') sound.play('correct');
      else if (kind === 'partial') sound.play('skill');
      else sound.play('wrong');
    }
    if (state.route === 'battle') {
      renderBattle();
      setTimeout(() => {
        const nextBtn = $('#next-round-btn');
        if (nextBtn) nextBtn.focus({ preventScroll: false });
      }, 20);
    }
  } catch (error) {
    state.submitting = false;
    await silentReloadBattle(battleId);
    const cur = state.battle;
    if (cur && cur.id === battleId && cur.roundIndex === round) {
      if (isInterruptionPause(cur)) {
        handleRecoveredPause({ battle: cur, profile: state.profile }, snapshot);
        return;
      }
      if (cur.phase === 'question') restoreLocalDraft(snapshot);
    }
    if (state.route === 'battle') renderBattle();
    showToast(error.message, 'error', 5200);
  }
}

async function nextRound() {
  const b = state.battle;
  if (!b || b.phase !== 'feedback' || state.submitting) return;
  state.submitting = true;
  const btn = $('#next-round-btn');
  if (btn) {
    btn.disabled = true;
    btn.textContent = '正在准备下一题…';
  }
  const battleId = b.id;
  const round = b.roundIndex;
  try {
    const out = await enqueueBattle(async () => {
      try {
        return await api('duel_next', {
          id: battleId,
          rev: state.battle?.revision || b.revision,
          key: newKey(),
          round,
        });
      } catch (error) {
        if (error.status === 409) {
          await silentReloadBattle(battleId);
          if (state.battle && (state.battle.phase === 'finished' || state.battle.roundIndex !== round)) {
            return { battle: state.battle, profile: state.profile };
          }
        }
        throw error;
      }
    });
    state.submitting = false;
    if (out?.battle) applyBattlePayload(out, { render: false });
    if (state.battle?.phase === 'finished') {
      state.activeBattle = null;
      const outcome = state.battle.result?.outcome;
      sound.play(outcome === 'win' ? 'win' : outcome === 'lose' ? 'lose' : 'skill');
      updateHeaderStatus();
      updateBodyClasses();
      if (state.route === 'battle') {
        renderBattle();
        window.scrollTo({ top: 0, behavior: state.prefs.reducedMotion ? 'auto' : 'smooth' });
      }
      refreshBootstrap({ silent: true, render: false }).then(() => {
        if (state.route === 'battle' && state.battle?.phase === 'finished') renderBattle({ preserveFocus: true });
      });
    } else {
      syncRoundLocal(state.battle, true);
      if (state.route === 'battle') {
        renderBattle();
        $('#question-stem')?.focus({ preventScroll: false });
      }
    }
  } catch (error) {
    state.submitting = false;
    if (state.route === 'battle') renderBattle();
    showToast(error.message, 'error', 5000);
  }
}

async function useSkill(name) {
  if (!canInteract()) return;
  const b = state.battle;
  const info = skillAvailability(b, name);
  if (!info.canUse) {
    showToast('当前技能不可用（可能灵感不足或本题已使用）');
    return;
  }
  state.submitting = true;
  setSubmittingDom(true, '技能生效中…');
  const battleId = b.id;
  const snapshot = snapshotLocalDraft();
  try {
    const out = await enqueueBattle(() =>
      api('duel_skill', { id: battleId, rev: state.battle?.revision || b.revision, key: newKey(), skill: name }),
    );
    state.submitting = false;
    if (out && out.recoveredPause === true) {
      handleRecoveredPause(out, snapshot);
      return;
    }
    applyBattlePayload(out, { render: false });
    sound.play('skill');
    if (state.route === 'battle') {
      renderBattle({ preserveFocusSelector: `[data-skill="${name}"]` });
      const line = name === 'hint' && out.battle?.roundState?.hintText ? out.battle.roundState.hintText : out.battle?.log?.slice(-1)[0];
      if (line) showToast(line, 'ok', 4200);
    }
  } catch (error) {
    state.submitting = false;
    if (error.status === 409) {
      const reloaded = await silentReloadBattle(battleId);
      const cur = state.battle;
      if (reloaded && cur && cur.id === battleId && cur.phase === 'question' && isInterruptionPause(cur)) {
        handleRecoveredPause({ battle: cur, profile: state.profile }, snapshot);
        return;
      }
      if (reloaded && cur && cur.id === battleId && cur.phase === 'question') restoreLocalDraft(snapshot);
    }
    if (state.route === 'battle') renderBattle({ preserveFocusSelector: `[data-skill="${name}"]` });
    showToast(error.message, 'error');
  }
}

function pauseBattle(reason = '手动暂停', keepalive = false) {
  const b = state.battle;
  if (!b || b.phase !== 'question') return Promise.resolve(b || null);
  if (b.paused) return Promise.resolve(b);
  if (state.pauseOptimistic && state.pausePromise) return state.pausePromise;
  const battleId = b.id;
  const snapshot = snapshotLocalDraft();
  state.pauseOptimistic = true;
  updateBodyClasses();
  if (state.route === 'battle') {
    $$('#options-grid .option-btn, .skill-btn, #submit-answer-btn, #blank-answer-btn').forEach((el) => {
      el.disabled = true;
    });
  }
  state.pausePromise = api('duel_pause', { id: battleId, reason }, { keepalive })
    .then((out) => {
      state.pauseOptimistic = false;
      applyBattlePayload(out, { render: false });
      // 迟到或被中断保护接管的暂停：本地未同步的作答不能被服务端旧草稿覆盖。
      if (snapshot.dirty && state.battle?.id === battleId && state.battle.phase === 'question') {
        restoreLocalDraft(snapshot);
      }
      if (isInterruptionPause(state.battle)) {
        state.autoTimeoutSent = false;
        showToast(INTERRUPT_PAUSED_TEXT, 'info', 6000);
      }
      if (state.route === 'battle') renderBattle({ preserveFocus: true });
      if (isInterruptionPause(state.battle)) revealPausedBanner();
      return out.battle || null;
    })
    .catch((error) => {
      state.pauseOptimistic = false;
      if (!keepalive) showToast(error.message, 'error');
      return null;
    })
    .finally(() => {
      state.pausePromise = null;
    });
  return state.pausePromise;
}

async function resumeBattle() {
  const b = state.battle;
  if (!b || b.phase !== 'question') return;
  if (!b.paused) {
    closePauseModals();
    return;
  }
  state.submitting = true;
  $$('.resume-btn').forEach((el) => {
    el.disabled = true;
  });
  const battleId = b.id;
  const snapshot = snapshotLocalDraft();
  try {
    let out;
    try {
      out = await enqueueBattle(() =>
        api('duel_resume', { id: battleId, rev: state.battle?.revision || b.revision, key: newKey() }),
      );
    } catch (error) {
      if (error.status === 409) {
        await silentReloadBattle(battleId);
        if (state.battle?.paused) {
          out = await enqueueBattle(() =>
            api('duel_resume', { id: battleId, rev: state.battle.revision, key: newKey() }),
          );
        } else {
          out = { battle: state.battle, profile: state.profile };
        }
      } else throw error;
    }
    state.submitting = false;
    applyBattlePayload(out, { render: false });
    state.autoTimeoutSent = false;
    const cur = state.battle;
    const resumed = Boolean(out && out.battle && !out.battle.paused) || (cur && cur.id === battleId && !cur.paused);
    if (resumed && snapshot.dirty && cur && cur.id === battleId && cur.phase === 'question') {
      restoreLocalDraft(snapshot);
    }
    closePauseModals();
    if (state.route === 'battle') {
      renderBattle();
      restoreAnswerFocus();
    }
    if (resumed && state.draftDirty && state.battle?.id === battleId && !state.battle.paused) {
      flushDraft();
    }
  } catch (error) {
    state.submitting = false;
    $$('.resume-btn').forEach((el) => {
      el.disabled = false;
    });
    showToast(error.message, 'error');
  }
}

function closePauseModals() {
  for (const entry of modalStack.slice().reverse()) {
    if (entry.kind === 'pause') closeModal(entry, 'resume');
  }
}

function restoreAnswerFocus() {
  const selected = $('#options-grid .option-btn.is-selected:not(:disabled)');
  const target = selected || $('#options-grid .option-btn:not(:disabled)') || $('#battle-answer-input') || $('#resume-battle-btn');
  target?.focus({ preventScroll: true });
}

async function openPauseModal() {
  const b = state.battle;
  if (!b || b.phase !== 'question') return;
  if (!b.paused) await pauseBattle('手动暂停');
  const cur = state.battle || b;
  return openModal({
    title: '对局已暂停',
    kind: 'pause',
    body: [
      h('p', { text: `计时已冻结，你的剩余时间不会流失。${cur.pauseReason ? `原因：${cur.pauseReason}` : ''}` }),
      h('p', { class: 'muted small-text', text: '按 Esc 关闭此窗口后仍会保持暂停，点击页面上的「继续作答」再恢复倒计时。' }),
    ],
    footer: [
      h('button', { type: 'button', class: 'btn btn-danger', 'data-action': 'confirm-concede', text: '结束本场' }),
      h('a', { href: '#home', class: 'btn btn-ghost', text: '返回大厅' }),
      h('button', { type: 'button', class: 'btn btn-primary resume-btn', 'data-action': 'resume-battle', text: '继续作答' }),
    ],
  });
}

async function concedeBattle(skipConfirm = false) {
  const b = state.battle;
  if (!b || b.phase === 'finished' || state.submitting) return;
  if (!skipConfirm) {
    const ok = await confirmDialog({
      title: '结束本场对战？',
      message: b.rated
        ? '排位局认输会按负场结算积分（与正常落败相同，不加倍扣分）。确定结束吗？'
        : '本场将记为提前结束，不会解锁新章节。确定结束吗？',
      confirmText: '确认结束',
      danger: true,
    });
    if (!ok) return;
  }
  const battleId = b.id;
  state.submitting = true;
  try {
    let out;
    try {
      out = await enqueueBattle(() =>
        api('duel_concede', { id: battleId, rev: state.battle?.revision || b.revision, key: newKey() }),
      );
    } catch (error) {
      if (error.status === 409) {
        await silentReloadBattle(battleId);
        if (state.battle && state.battle.phase !== 'finished') {
          out = await enqueueBattle(() =>
            api('duel_concede', { id: battleId, rev: state.battle.revision, key: newKey() }),
          );
        } else {
          out = { battle: state.battle, profile: state.profile };
        }
      } else throw error;
    }
    state.submitting = false;
    applyBattlePayload(out, { render: false });
    state.activeBattle = null;
    closeAllModals('route');
    updateHeaderStatus();
    updateBodyClasses();
    if (location.hash !== '#battle') location.hash = '#battle';
    if (state.route === 'battle') renderBattle();
    refreshBootstrap({ silent: true, render: false });
  } catch (error) {
    state.submitting = false;
    showToast(error.message, 'error');
  }
}

/* Starting battles */
async function startBattle(rawConfig) {
  if (state.starting) return;
  if (rawConfig.opponentMode === 'ai' && !checkAiFormReady(true)) return;
  const params = { ...rawConfig, key: newKey() };
  if (params.opponentMode === 'ai') params.aiConfig = getAiConfigForRequest();
  state.starting = true;
  $$('[data-start-button]').forEach((btn) => {
    btn.disabled = true;
  });
  setGlobalBanner(params.opponentMode === 'ai' ? 'AI 做题王正在批量读题（异常会自动回退并明示）…' : '正在抽取题目、铺开试卷…');
  try {
    const out = await api('duel_start', params, { timeoutMs: 90000 });
    state.starting = false;
    state.lastStartConfig = { ...rawConfig };
    state.unlockInfo = null;
    setGlobalBanner('');
    state.activeBattle = out.battle || null;
    state.battle = out.battle || null;
    if (out.battle?.id) state.battleRevisions[out.battle.id] = Number(out.battle.revision || 1);
    if (out.battle) {
      updateClockFrom(out.battle.serverNowMs);
      syncRoundLocal(out.battle, true);
    }
    if (out.profile) applyProfile(out.profile);
    updateHeaderStatus();
    closeAllModals('route');
    if (location.hash !== '#battle') location.hash = '#battle';
    syncRouteView({ force: true });
    window.scrollTo({ top: 0, behavior: 'auto' });
    setTimeout(() => $('#question-stem')?.focus({ preventScroll: true }), 30);
  } catch (error) {
    state.starting = false;
    setGlobalBanner('');
    $$('[data-start-button]').forEach((btn) => {
      btn.disabled = false;
    });
    if (error.status === 409 && error.battleId) {
      openConflictModal(error.battleId, () => startBattle(rawConfig));
      return;
    }
    showToast(error.message, 'error', 6000);
    if (state.route === 'home' && state.profile) {
      setStatusText('freeStartStatus', '#free-start-status', error.message);
    }
  }
}

function collectFreeParams() {
  const projectSelect = $('#free-project');
  if (projectSelect) state.freeForm.projectId = projectSelect.value;
  const packBoxes = $$('.pack-checkbox');
  if (packBoxes.length) {
    state.freeForm.packIds = packBoxes.filter((cb) => cb.checked).map((cb) => cb.value);
  }
  const map = [
    ['#free-count', 'count'],
    ['#free-assist', 'assist'],
    ['#free-difficulty', 'difficulty'],
    ['#free-opponent', 'opponentMode'],
    ['#free-category', 'category'],
  ];
  for (const [sel, key] of map) {
    const node = $(sel);
    if (node) state.freeForm[key] = key === 'count' ? Number(node.value) : node.value;
  }
  const rubric = $('#free-allow-rubric');
  if (rubric) state.freeForm.allowRubric = rubric.checked;

  const f = state.freeForm;
  const base = {
    mode: 'free',
    count: Number(f.count) || 5,
    opponentMode: f.opponentMode || 'standard',
    assist: f.assist || 'standard',
    difficulty: f.difficulty || 'normal',
    allowRubric: Boolean(f.allowRubric),
  };
  if (f.category) base.categories = [f.category];
  if (f.projectId) {
    base.projectId = f.projectId;
  } else {
    if (!Array.isArray(f.packIds) || !f.packIds.length) {
      const err = new Error('请至少勾选一个内置题库，或选择一份自习试卷');
      err.localForm = true;
      throw err;
    }
    base.packIds = f.packIds.slice();
  }
  return base;
}

async function startFreeBattle() {
  let params;
  try {
    params = collectFreeParams();
  } catch (error) {
    showToast(error.message, 'error');
    setStatusText('freeStartStatus', '#free-start-status', error.message);
    return;
  }
  await startBattle(params);
}

async function startStoryChapter(chapterId, { forceDialogue = false } = {}) {
  const chapter = state.chapters.find((c) => c.id === chapterId);
  if (!chapter) {
    showToast('章节数据尚未加载完成，请稍候重试', 'error');
    return;
  }
  if (!chapter.unlocked) {
    showToast(`第 ${chapter.index || ''} 章尚未解锁：请先通关前一章，或在设置中开启「解锁全部剧情」`);
    return;
  }
  const skip = Boolean(state.profile?.story?.skipDialogue) && !forceDialogue;
  if (skip || !Array.isArray(chapter.intro) || !chapter.intro.length) {
    await launchStoryNow(chapter);
    return;
  }
  openStoryDialogueModal(chapter, () => launchStoryNow(chapter));
}

async function launchStoryNow(chapter) {
  const opponentSelect = $('#story-opponent');
  const assistSelect = $('#story-assist');
  if (opponentSelect) state.storyForm.opponentMode = opponentSelect.value;
  if (assistSelect) state.storyForm.assist = assistSelect.value;
  await startBattle({
    mode: 'story',
    chapterId: chapter.id,
    opponentMode: state.storyForm.opponentMode || 'standard',
    assist: state.storyForm.assist || 'standard',
  });
}

async function startRevenge() {
  const unmastered = Number(state.profile?.unmasteredCount || 0);
  if (!unmastered) {
    showToast('错题本里还没有未攻克的题目，先去挑战几场或把错题送进自习吧', 'info', 4800);
    setStatusText('recordsStatusText', '#records-action-status', '错题本里还没有未攻克的题目，先去挑战几场吧。');
    return;
  }
  const opponentMode = $('#revenge-opponent')?.value || 'standard';
  const assist = $('#revenge-assist')?.value || 'standard';
  await startBattle({
    mode: 'revenge',
    count: Math.min(10, Math.max(1, unmastered)),
    opponentMode,
    assist,
    allowRubric: assist !== 'standard',
  });
}

async function rematchBattle() {
  if (state.starting) return;
  if (state.lastStartConfig) {
    await startBattle({ ...state.lastStartConfig });
    return;
  }
  location.hash = '#home';
}

function skillAvailability(b, id) {
  const fallbackFlag = SKILL_META[id]?.flag;
  const rs = b?.roundState || {};
  const fromArray = Array.isArray(b?.skills) ? b.skills.find((s) => (s.id || s.key) === id) : null;
  const meta = SKILL_META[id] || {};
  return {
    id,
    name: fromArray?.name || meta.name || id,
    cost: fromArray?.cost ?? meta.cost ?? 1,
    desc: fromArray?.desc || meta.desc || '',
    canUse: fromArray && typeof fromArray.canUse === 'boolean'
      ? fromArray.canUse && rs.canAct !== false && !b.paused
      : Boolean(rs[fallbackFlag]),
    active: Boolean(fromArray?.active || (id === 'flow' && rs.flowActive)),
    used: Boolean(fromArray?.used || (meta.used && rs[meta.used])),
  };
}

/* Study iframe integration */
function ensureStudyIframe() {
  const iframe = $('#study-frame');
  if (!iframe || state.studyIframeInit || location.protocol === 'file:') return;
  state.studyIframeInit = true;
  iframe.src = iframe.dataset.src || '/study.html';
}

async function waitForStudyApi(timeoutMs = 8000) {
  ensureStudyIframe();
  const iframe = $('#study-frame');
  if (!iframe) throw new Error('自习教室框架尚未创建');
  const start = performance.now();
  while (performance.now() - start < timeoutMs) {
    try {
      const w = iframe.contentWindow;
      if (w && typeof w.load === 'function' && typeof w.render === 'function') return w;
    } catch {
      // Still loading.
    }
    await sleep(100);
  }
  throw new Error('自习教室加载较慢，请稍候再试');
}

async function openStudyProject(projectId) {
  if (!projectId) return false;
  ensureStudyIframe();
  safeLocalSet('currentExam', projectId);
  closeAllModals('route');
  if (location.hash !== '#study') location.hash = '#study';
  else syncRouteView({ force: true });
  try {
    const w = await waitForStudyApi(9000);
    if (typeof w.listProjects === 'function') await w.listProjects();
    await w.load(projectId);
    try {
      w.history.replaceState(null, '', '#home');
    } catch {
      w.location.hash = '#home';
    }
    w.render();
    const select = w.document?.querySelector('#projects');
    if (select && select.value !== projectId) select.value = projectId;
    showToast('已在自习教室打开目标试卷', 'ok');
    return true;
  } catch (error) {
    try {
      $('#study-frame').src = '/study.html#home';
    } catch {
      // Ignore.
    }
    showToast(`已打开自习教室（${error.message}），可在右上角手动选择试卷`, 'info', 5200);
    return false;
  }
}

async function studyPackAction(packId, buttonEl) {
  if (buttonEl) buttonEl.disabled = true;
  try {
    const out = await api('duel_study_pack', { packId });
    await openStudyProject(out.projectId);
  } catch (error) {
    showToast(error.message, 'error', 5000);
  } finally {
    if (buttonEl && buttonEl.isConnected) buttonEl.disabled = false;
  }
}

async function syncWrongStudyAction() {
  try {
    const out = await api('duel_sync_wrong_study');
    showToast(`错题自习卷「${out.name || '错题复仇'}」已就绪`, 'ok');
    await openStudyProject(out.projectId);
  } catch (error) {
    showToast(error.message || '暂无可同步的未掌握错题', 'info', 4800);
    setStatusText('recordsStatusText', '#records-action-status', error.message);
  }
}

async function legacyImportAction(buttonEl) {
  if (buttonEl) buttonEl.disabled = true;
  setStatusText('legacyImportText', '#legacy-import-result', '正在以只读副本方式同步原小助手试卷…');
  try {
    const out = await api('legacy_import', {}, { timeoutMs: 120000 });
    const text = out.sourceFound
      ? `同步完成：新增 ${out.imported || 0} 卷，复用已有 ${out.reused || 0} 卷，改名保留 ${out.renamed || 0} 卷，接入资料库 ${out.librariesImported || 0} 个，合并讲解卡 ${out.cardsMerged || 0} 张。原库文件未被写入。`
      : '未找到原小助手个人库（默认路径不存在或尚未使用原助手）。你可以直接在自习教室导入试卷。';
    setStatusText('legacyImportText', '#legacy-import-result', text);
    showToast(out.sourceFound ? '原助手试卷只读同步完成' : '未检测到原助手个人库', out.sourceFound ? 'ok' : 'info');
    await refreshBootstrap({ silent: true, render: false });
    if (state.route === 'settings' || state.route === 'home') renderCurrentRoute({ preserveFocus: true });
  } catch (error) {
    const text = `同步失败：${error.message}`;
    setStatusText('legacyImportText', '#legacy-import-result', text);
    showToast(text, 'error', 5200);
  } finally {
    if (buttonEl && buttonEl.isConnected) buttonEl.disabled = false;
  }
}

/* AI explain, export */
async function requestAiExplain() {
  const b = state.battle;
  if (!b || b.phase !== 'feedback' || state.aiExplainLoading) return;
  if (!checkAiFormReady(true)) return;
  state.aiExplainLoading = true;
  state.aiExplainError = '';
  renderBattle({ preserveFocusSelector: '#ai-explain-btn' });
  try {
    const out = await api(
      'duel_ai_explain',
      { id: b.id, round: b.roundIndex, aiConfig: getAiConfigForRequest() },
      { timeoutMs: 60000 },
    );
    state.aiExplainText = String(out.text || '');
    state.aiExplainError = state.aiExplainText ? '' : 'AI 未返回讲解内容，请稍后再试';
  } catch (error) {
    state.aiExplainError = error.message;
  } finally {
    state.aiExplainLoading = false;
    if (state.route === 'battle') renderBattle({ preserveFocusSelector: '#ai-explain-btn' });
  }
}

function downloadJson(filename, data) {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

function dateStamp() {
  const d = new Date();
  return `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, '0')}${String(d.getDate()).padStart(2, '0')}`;
}

async function exportSave() {
  try {
    const data = await api('duel_export');
    downloadJson(`挑战做题王-存档-${dateStamp()}.json`, data);
    showToast('存档 JSON 已导出（不含 API Key）', 'ok');
  } catch (error) {
    showToast(error.message, 'error');
  }
}

async function exportReports() {
  try {
    const data = await api('duel_export');
    const reports = Array.isArray(data.questionReports) ? data.questionReports : [];
    downloadJson(
      `挑战做题王-题目报错-${dateStamp()}.json`,
      { app: 'exam-duel-reports', version: 1, exportedAtMs: Date.now(), count: reports.length, questionReports: reports },
    );
    showToast(`已导出 ${reports.length} 条题目报错记录`, 'ok');
  } catch (error) {
    showToast(error.message, 'error');
  }
}

/* Timer loop (never fetches on ticks, submits timeout only once) */
function tickBattle() {
  const jumped = noteClockJump();
  if (document.hidden || state.route !== 'battle') return;
  const b = state.battle;
  if (!b || b.phase !== 'question') return;
  // 休眠/断网回来时本地时钟会跳变；先向服务端校准，绝不能直接判超时交卷。
  if (jumped) {
    recalibrateBattle();
    return;
  }
  if (state.recalibrating) return;
  const rs = b.roundState || {};
  const opened = Number(rs.openedMs || 0);
  const nowEff = effectiveNowForBattle(b);
  const elapsed = Math.max(0, nowEff - opened);
  const limit = rs.limitMs == null ? null : Number(rs.limitMs);
  const timeText = $('#battle-time-text');
  const timeBar = $('#battle-time-progress');
  const timerBox = $('#battle-timer-box');

  if (limit !== null && limit > 0) {
    const remaining = Math.max(0, opened + limit - nowEff);
    const sec = (remaining / 1000).toFixed(1);
    if (timeText) timeText.textContent = `剩余 ${sec} 秒`;
    if (timeBar) {
      timeBar.max = limit;
      timeBar.value = clamp(remaining, 0, limit);
      timeBar.setAttribute('max', String(limit));
      timeBar.setAttribute('value', String(clamp(remaining, 0, limit)));
    }
    if (timerBox) timerBox.classList.toggle('timer-danger', remaining <= 3000 && !b.paused && !state.pauseOptimistic);
    if (remaining <= 3000 && remaining > 0 && !b.paused && !state.pauseOptimistic && !state.submitting) {
      const secInt = Math.ceil(remaining / 1000);
      if (secInt !== state.lastTickSecond) {
        state.lastTickSecond = secInt;
        sound.play('tick');
      }
    } else if (remaining > 3000) {
      state.lastTickSecond = null;
    }
    if (remaining <= 0 && !b.paused && !state.pauseOptimistic && !state.submitting && !state.autoTimeoutSent) {
      state.autoTimeoutSent = true;
      setTimeout(() => {
        if (
          state.battle === b &&
          state.battle.phase === 'question' &&
          !state.battle.paused &&
          !state.recalibrating
        ) {
          performSubmit(true);
        }
        else state.autoTimeoutSent = false;
      }, 45);
    }
  } else {
    if (timeText) timeText.textContent = '无压练习 · 不限时';
    if (timeBar) {
      timeBar.max = 1;
      timeBar.value = 0;
    }
    if (timerBox) timerBox.classList.remove('timer-danger');
  }

  const bossSeconds = Number(rs.bossSeconds || 0);
  const bossBar = $('#boss-progress-bar');
  const bossText = $('#boss-progress-text');
  if (bossSeconds > 0 && bossBar) {
    const progress = clamp(elapsed / (bossSeconds * 1000), 0, 1);
    bossBar.max = 1;
    bossBar.value = progress;
    bossBar.setAttribute('value', String(progress));
    if (bossText) bossText.textContent = `做题王预计落笔 ${Math.round(progress * 100)}%（参考标尺 ${bossSeconds.toFixed(1)}s）`;
  }

  const elapsedText = $('#elapsed-inline');
  if (elapsedText) elapsedText.textContent = `已用时 ${(elapsed / 1000).toFixed(1)}s`;
}

setInterval(tickBattle, 100);

// Rendering helpers
const OUTCOME_KIND_LABELS = {
  fast_win: '先手破防',
  slow_win: '后手同解',
  assisted_win: '辅助得分',
  partial: '部分得分',
  wrong: '答错受击',
  both_wrong: '双双失误',
  timeout: '超时受击',
  ungraded: '人工复核平局',
};

function portraitCard(src, alt, posClass, wrapClass, badgeText = '', badgeBoss = false) {
  return h(
    'div',
    { class: `portrait-card ${wrapClass || ''}` },
    h('img', { src, alt, class: `portrait-img ${posClass || ''}` }),
    badgeText ? h('span', { class: `portrait-badge ${badgeBoss ? 'portrait-badge-boss' : ''}`, text: badgeText }) : null,
  );
}

function formatAnswer(q, value) {
  if (value === null || value === undefined) return '（未作答）';
  const raw = String(value);
  if (!raw.trim()) return '（空卷）';
  if (!q) return raw;
  if (q.type === '单选') {
    const letter = raw.trim().toUpperCase();
    const idx = LABELS.indexOf(letter);
    if (idx >= 0 && q.options && q.options[idx]) return `${letter} · ${q.options[idx]}`;
    return raw;
  }
  if (q.type === '多选') {
    const letters = sortChoiceSet(new Set(raw.toUpperCase().split(''))).join('');
    const texts = letters
      .split('')
      .map((l) => {
        const idx = LABELS.indexOf(l);
        return idx >= 0 && q.options?.[idx] ? `${l}.${q.options[idx]}` : l;
      })
      .join('；');
    return `${letters}（${texts}）`;
  }
  return raw;
}

function stemClass(stem) {
  const len = String(stem || '').length;
  return len <= 46 ? 'stem stem-short' : len <= 135 ? 'stem stem-mid' : 'stem stem-long';
}

function focusDescriptor() {
  const el = document.activeElement;
  if (!el || el === document.body || el.closest('#modal-root')) return null;
  if (el.id) return { selector: `#${el.id}` };
  const action = el.dataset?.action;
  if (action) {
    let selector = `[data-action="${action}"]`;
    for (const key of ['chapterId', 'packId', 'skill', 'preset', 'opponent', 'filter', 'historyIndex']) {
      if (el.dataset[key]) {
        const attr = key.replace(/[A-Z]/g, (m) => '-' + m.toLowerCase());
        selector += `[data-${attr}="${el.dataset[key]}"]`;
      }
    }
    return { selector };
  }
  return null;
}

function restoreFocusDescriptor(desc) {
  if (!desc) return;
  const el = document.querySelector(desc.selector);
  if (el && !el.disabled) el.focus({ preventScroll: true });
}

function renderCurrentRoute({ preserveFocus = false } = {}) {
  const desc = preserveFocus ? focusDescriptor() : null;
  if (state.route === 'home') renderHome();
  else if (state.route === 'battle') renderBattle();
  else if (state.route === 'records') renderRecords();
  else if (state.route === 'settings') renderSettings();
  else updateHeaderStatus();
  updateBodyClasses();
  updateHeaderStatus();
  if (desc) restoreFocusDescriptor(desc);
}

function dailyTasksList() {
  const tasks = Array.isArray(state.profile?.dailyTasks) ? state.profile.dailyTasks : [];
  if (!tasks.length) return h('p', { class: 'muted', text: '今日任务加载中…' });
  return h(
    'ul',
    { class: 'daily-list' },
    tasks.map((t) => {
      const target = Number(t.target) || 1;
      const progress = clamp(Number(t.progress) || 0, 0, target);
      return h(
        'li',
        {},
        h(
          'div',
          { class: 'daily-task-head' },
          h('span', { text: `${t.done ? '✓ ' : ''}${t.label}` }),
          h('strong', { text: `${progress}/${target}` }),
        ),
        h('progress', { class: 'progress-task', max: target, value: progress, 'aria-label': t.label }),
      );
    }),
  );
}

function renderHomeError(message) {
  const root = $('#route-home');
  if (!root) return;
  root.replaceChildren(
    h(
      'div',
      { class: 'shell' },
      h(
        'div',
        { class: 'loading-card' },
        h('h1', { text: '暂时无法读取对战大厅' }),
        h('p', { class: 'form-error', text: message }),
        h('p', { text: '请先双击游戏文件夹中的「启动游戏.cmd」，保持本机服务运行后再刷新本页。' }),
        h(
          'div',
          { class: 'btn-row' },
          h('button', { type: 'button', class: 'btn btn-primary', text: '重新加载', onclick: () => refreshBootstrap() }),
          h('a', { href: '#study', class: 'btn btn-ghost', text: '先去自习教室' }),
        ),
      ),
    ),
  );
}

function renderHome() {
  const root = $('#route-home');
  if (!root) return;
  const profile = state.profile || {};
  const story = profile.story || {};
  const f = state.freeForm;
  const chapters = state.chapters || [];
  const packs = state.packs || [];
  const projects = state.projects || [];
  const allCleared = chapters.length >= 5 && chapters.every((c) => c.cleared);

  const hero = h(
    'section',
    { class: 'hero', 'aria-labelledby': 'home-hero-title' },
    h(
      'div',
      { class: 'hero-inner' },
      h(
        'div',
        {},
        h('p', { class: 'eyebrow', text: '烟花与战书 · 五题一局' }),
        h(
          'h1',
          { id: 'home-hero-title' },
          h('span', { text: '蓝白少年' }),
          h('br'),
          h('span', { class: 'hero-title-pink', text: '挑战做题王' }),
        ),
        h('p', {
          class: 'hero-lead',
          text: '深夜自习室，窗外烟花正亮。蓝白校服少年小舟把试卷拍在做题王面前：不比谁刷得更狠，要用真正学会的规则赢一次。',
        }),
        h(
          'div',
          { class: 'hero-cta' },
          h('button', {
            type: 'button',
            id: 'hero-start-btn',
            class: 'btn btn-primary btn-large',
            'data-action': 'start-free',
            'data-start-button': 'true',
            text: '开始挑战',
          }),
          h('a', { href: '#study', class: 'btn btn-ghost btn-large', text: '去自习教室' }),
          h('button', { type: 'button', class: 'btn btn-ghost', 'data-action': 'open-rules', text: '玩法规则' }),
          h('button', { type: 'button', class: 'btn btn-ghost', 'data-action': 'open-assets', text: '素材说明' }),
        ),
        h(
          'ul',
          { class: 'hero-mini-rules' },
          h('li', { text: '● 5 题短局 · 双方心态 HP' }),
          h('li', { text: '● 切后台自动暂停不丢时间' }),
          h('li', { text: '● 三种做题王：标准 / AI / 过去的我' }),
        ),
      ),
      h(
        'div',
        { class: 'hero-versus' },
        h(
          'div',
          { class: 'hero-fighter' },
          portraitCard('assets/characters/hero-neutral.webp', '举着试卷的蓝白校服少年小舟', 'portrait-hero', 'portrait-hero-wrap', '挑战者 · 小舟'),
          h('strong', { text: '小舟（挑战者）' }),
          h('small', { text: `积分 ${profile.rating || 1200} · ${profile.rankTitle || '自习起步'}` }),
        ),
        h('div', { class: 'vs-badge', 'aria-hidden': 'true', text: 'VS' }),
        h(
          'div',
          { class: 'hero-fighter hero-fighter-boss' },
          portraitCard('assets/characters/boss-neutral.webp', '低头推眼镜的做题王', 'portrait-boss-neutral', 'portrait-boss-wrap', '守擂者 · 做题王', true),
          h('strong', { text: '做题王' }),
          h('small', { text: '标准答案化身 · 等你落笔' }),
        ),
      ),
    ),
  );

  const activeBanner = state.activeBattle
    ? h(
        'div',
        { class: 'notice-banner' },
        h(
          'div',
          { class: 'btn-row' },
          h('span', {
            text: `上一场对战仍在进行：${state.activeBattle.chapterTitle || state.activeBattle.sourceLabel || '自由对战'}（第 ${Number(state.activeBattle.roundIndex || 0) + 1}/${state.activeBattle.totalRounds || '?'} 题）。`,
          }),
          h('a', { href: '#battle', class: 'btn btn-small btn-primary', text: '继续上次对战' }),
          h('button', {
            type: 'button',
            class: 'btn btn-small btn-ghost',
            'data-action': 'concede-active-by-id',
            'data-battle-id': state.activeBattle.id,
            text: '结束该场',
          }),
        ),
      )
    : null;

  const opponentCards = h(
    'section',
    { class: 'stack', 'aria-labelledby': 'opponents-heading' },
    h(
      'div',
      { class: 'panel-head' },
      h('div', {}, h('p', { class: 'eyebrow', text: '三种对手 · 判分永远用标准答案' }), h('h2', { id: 'opponents-heading', text: '你想挑战哪一个做题王？' })),
      h('span', { class: 'tag tag-cyan', text: 'AI 出错与影子旧错都会真实展示' }),
    ),
    h(
      'div',
      { class: 'grid-3' },
      Object.entries(OPPONENT_META).map(([id, meta]) => {
        const selected = f.opponentMode === id;
        let extra = meta.meta;
        if (id === 'ai') {
          extra = state.aiConfig.model ? `当前模型：${state.aiConfig.model}` : '尚未填写模型 · 可去设置';
        } else if (id === 'ghost') {
          extra = state.ghostInfo.ready
            ? `历史样本 ${state.ghostInfo.sampleCount || 0} 条 · 影子已就绪`
            : `样本积累中（${state.ghostInfo.sampleCount || 0}/3）· 不足时本局不计排位`;
        }
        return h(
          'article',
          { class: `mode-card ${selected ? 'is-selected' : ''}`, 'data-mode-card': id },
          h('div', { class: 'mode-card-icon', 'aria-hidden': 'true', text: meta.icon }),
          h('h3', { text: meta.title }),
          h('p', { text: meta.desc }),
          h(
            'div',
            { class: 'mode-meta stack' },
            h('span', { class: `tag ${id === 'standard' ? 'tag-pink' : id === 'ai' ? 'tag-cyan' : 'tag-gold'}`, text: extra }),
            h('button', {
              type: 'button',
              class: `btn ${selected ? 'btn-primary' : 'btn-ghost'}`,
              'data-action': 'select-opponent',
              'data-opponent': id,
              'aria-pressed': selected ? 'true' : 'false',
              text: selected ? '已选为当前对手（去开局）' : '选择这个对手',
            }),
          ),
        );
      }),
    ),
  );

  const storySection = h(
    'section',
    { class: 'story-banner stack', 'aria-labelledby': 'story-heading' },
    h(
      'div',
      { class: 'panel-head' },
      h(
        'div',
        {},
        h('p', { class: 'eyebrow', text: '原创剧情 · 烟花与战书' }),
        h('h2', { id: 'story-heading', text: '五章剧情挑战' }),
        h('p', { text: '通关前一章自动解锁下一章；败北不嘲讽，给你具体弱项建议。评审可直接开启「解锁全部剧情」。' }),
      ),
      h(
        'label',
        { class: 'check-row' },
        h('input', { type: 'checkbox', 'data-story-flag': 'unlockAll', checked: Boolean(story.unlockAll) }),
        h('span', { text: '解锁全部剧情（评审/重温）' }),
      ),
    ),
    h(
      'div',
      { class: 'panel' },
      h(
        'div',
        { class: 'form-grid-3' },
        h(
          'label',
          { class: 'field', text: '剧情对手' },
          h(
            'select',
            { id: 'story-opponent' },
            ['standard', 'ai', 'ghost'].map((id) =>
              h('option', { value: id, selected: state.storyForm.opponentMode === id, text: OPPONENT_META[id].title })),
          ),
        ),
        h(
          'label',
          { class: 'field', text: '剧情限时方式' },
          h(
            'select',
            { id: 'story-assist' },
            Object.entries(ASSIST_LABELS).map(([id, label]) =>
              h('option', { value: id, selected: state.storyForm.assist === id, text: label })),
          ),
        ),
        h(
          'label',
          { class: 'check-row' },
          h('input', { type: 'checkbox', 'data-story-flag': 'skipDialogue', checked: Boolean(story.skipDialogue) }),
          h('span', { text: '跳过战前对白直接开战' }),
        ),
      ),
    ),
    h(
      'div',
      { class: 'chapter-grid' },
      chapters.map((ch) => {
        const locked = !ch.unlocked;
        return h(
          'article',
          {
            class: `chapter-card ${locked ? 'is-locked' : ''} ${ch.cleared ? 'is-cleared' : ''}`,
            id: `chapter-card-${ch.id}`,
            'data-chapter-card': ch.id,
          },
          h('div', { class: 'chapter-num', 'aria-hidden': 'true', text: String(ch.index || ch.id) }),
          h(
            'div',
            { class: 'pill-row' },
            h('span', { class: 'tag tag-pink', text: `第 ${ch.index} 章` }),
            ch.cleared ? h('span', { class: 'tag tag-gold', text: '已通关' }) : null,
            locked ? h('span', { class: 'tag', text: '未解锁' }) : null,
          ),
          h('h3', { text: ch.title || ch.id }),
          h('p', { text: ch.subtitle || '' }),
          h(
            'div',
            { class: 'pill-row' },
            h('span', { class: 'tag', text: `${ch.count || 5} 题` }),
            h('span', { class: 'tag', text: DIFFICULTY_LABELS[ch.difficulty] || ch.difficulty || '标准' }),
          ),
          ch.rewardTitle ? h('p', { class: 'small-text muted', text: `章节主题：${ch.rewardTitle}` }) : null,
          h(
            'div',
            { class: 'chapter-actions' },
            h('button', {
              type: 'button',
              class: `btn ${locked ? 'btn-ghost' : 'btn-primary'}`,
              'data-action': 'start-story',
              'data-chapter-id': ch.id,
              'data-start-button': 'true',
              disabled: locked,
              text: locked ? '未解锁 · 先通关前一章' : ch.cleared ? '重温本章' : '开始本章',
            }),
            !locked
              ? h('button', {
                  type: 'button',
                  class: 'btn btn-small btn-ghost',
                  'data-action': 'chapter-to-free',
                  'data-chapter-id': ch.id,
                  text: '本章范围自由练',
                })
              : h('p', { class: 'small-text muted', text: '或在上方勾选「解锁全部剧情」立即体验' }),
          ),
        );
      }),
    ),
    allCleared
      ? h(
          'div',
          { class: 'notice-banner' },
          h(
            'div',
            { class: 'btn-row' },
            h('strong', { text: '五章全部通关！烟花照亮了标准答案，也照亮了你们。' }),
            h('button', { type: 'button', class: 'btn btn-small btn-gold', 'data-action': 'show-ending', text: '重温真结局' }),
          ),
        )
      : null,
  );

  const projectSelected = Boolean(f.projectId);
  const categorySource = projectSelected
    ? projects.find((p) => p.id === f.projectId)?.categories || []
    : packs.filter((p) => f.packIds.includes(p.id)).flatMap((p) => p.categories || []);
  const categoryMap = new Map();
  for (const item of categorySource) {
    if (item && item.name) categoryMap.set(item.name, (categoryMap.get(item.name) || 0) + (Number(item.count) || 0));
  }
  if (f.category && !categoryMap.has(f.category)) f.category = '';

  const freeSection = h(
    'section',
    { id: 'free-config-section', class: 'stack', 'aria-labelledby': 'free-heading' },
    h(
      'div',
      { class: 'panel-head' },
      h('div', {}, h('p', { class: 'eyebrow', text: '自由对战 · 自定义题源' }), h('h2', { id: 'free-heading', text: '选择范围，下一份战书' })),
      h('span', { class: 'tag tag-gold', text: `内置 ${packs.reduce((s, p) => s + (Number(p.questionCount) || 0), 0)} 题 · 24 面原创旗帜` }),
    ),
    h(
      'div',
      { class: 'config-layout' },
      h(
        'div',
        { class: 'panel stack' },
        h(
          'div',
          { class: 'field' },
          h('span', { text: '使用我的自习试卷（可选）' }),
          h(
            'select',
            { id: 'free-project' },
            h('option', { value: '', selected: !projectSelected, text: '不使用个人试卷 · 用下方内置题库' }),
            projects.map((p) =>
              h('option', {
                value: p.id,
                selected: f.projectId === p.id,
                text: `${p.name}（可对战 ${p.eligibleCount ?? p.questionCount ?? '?'} 题）`,
              })),
          ),
          h('small', { text: '选定自习试卷后，对战只从该试卷可判分题中抽取；未选的试卷不会上传。' }),
        ),
        h(
          'div',
          { class: 'btn-row' },
          h('button', { type: 'button', class: 'btn btn-small btn-ghost', 'data-action': 'select-all-packs', text: '全选 5 个内置包' }),
          h('button', { type: 'button', class: 'btn btn-small btn-ghost', 'data-action': 'preset-flow-packs', text: '只练会计与速算' }),
          h('button', { type: 'button', class: 'btn btn-small btn-ghost', 'data-action': 'clear-packs', text: '清空勾选' }),
        ),
        h(
          'div',
          { class: 'pack-grid' },
          packs.map((pack) => {
            const checked = f.packIds.includes(pack.id);
            return h(
              'article',
              { class: `pack-card ${checked && !projectSelected ? 'is-checked' : ''} ${projectSelected ? 'is-dimmed' : ''}` },
              h(
                'label',
                { class: 'pack-check-label' },
                h('input', {
                  type: 'checkbox',
                  class: 'pack-checkbox',
                  value: pack.id,
                  checked,
                  disabled: projectSelected,
                  'data-pack-id': pack.id,
                }),
                h('span', { text: pack.title || pack.id }),
              ),
              h('p', { text: pack.subtitle || pack.scopeLabel || '' }),
              h(
                'div',
                { class: 'pill-row' },
                h('span', { class: 'tag tag-cyan', text: `${pack.questionCount ?? '?'} 题` }),
                ...(Array.isArray(pack.tags) ? pack.tags.slice(0, 2).map((t) => h('span', { class: 'tag', text: t })) : []),
              ),
              h(
                'div',
                { class: 'pack-card-foot' },
                h('span', { class: 'small-text muted', text: pack.scopeLabel || '自编公开题源' }),
                h('button', {
                  type: 'button',
                  class: 'btn btn-small btn-ghost',
                  'data-action': 'study-pack',
                  'data-pack-id': pack.id,
                  text: '送入自习',
                }),
              ),
            );
          }),
        ),
        h(
          'div',
          { class: 'form-grid-3' },
          h(
            'label',
            { class: 'field', text: '出题题数' },
            h(
              'select',
              { id: 'free-count' },
              [3, 5, 8, 10, 15].map((n) => h('option', { value: String(n), selected: Number(f.count) === n, text: `${n} 题` })),
            ),
          ),
          h(
            'label',
            { class: 'field', text: '细分类别' },
            h(
              'select',
              { id: 'free-category' },
              h('option', { value: '', selected: !f.category, text: '全部类别' }),
              Array.from(categoryMap.entries()).map(([name, count]) =>
                h('option', { value: name, selected: f.category === name, text: `${name}（${count}）` })),
            ),
          ),
          h(
            'label',
            { class: 'field', text: '对手模式' },
            h(
              'select',
              { id: 'free-opponent' },
              ['standard', 'ai', 'ghost'].map((id) =>
                h('option', { value: id, selected: f.opponentMode === id, text: OPPONENT_META[id].title })),
            ),
          ),
          h(
            'label',
            { class: 'field', text: '限时方式' },
            h(
              'select',
              { id: 'free-assist' },
              Object.entries(ASSIST_LABELS).map(([id, label]) =>
                h('option', { value: id, selected: f.assist === id, text: label })),
            ),
          ),
          h(
            'label',
            { class: 'field', text: '难度与做题王节奏' },
            h(
              'select',
              { id: 'free-difficulty' },
              Object.entries(DIFFICULTY_LABELS).map(([id, label]) =>
                h('option', { value: id, selected: f.difficulty === id, text: `${label}（${id}）` })),
            ),
          ),
          h(
            'label',
            { class: 'check-row' },
            h('input', { id: 'free-allow-rubric', type: 'checkbox', checked: Boolean(f.allowRubric) }),
            h('span', { text: '允许带评分点简答（非排位）' }),
          ),
        ),
      ),
      h(
        'aside',
        { class: 'panel config-summary stack', 'aria-label': '本场战书预览' },
        h('h3', { text: '本场战书预览' }),
        h(
          'dl',
          { class: 'summary-kv' },
          h('dt', { text: '对手' }),
          h('dd', { id: 'summary-opponent', text: OPPONENT_META[f.opponentMode]?.title || '标准答案化身' }),
          h('dt', { text: '范围' }),
          h('dd', {
            id: 'summary-scope',
            text: f.projectId
              ? projects.find((p) => p.id === f.projectId)?.name || '所选自习试卷'
              : f.packIds.length
                ? f.packIds.map((id) => packs.find((p) => p.id === id)?.title || id).join('、')
                : '尚未勾选内置题库',
          }),
          h('dt', { text: '题数 / 限时' }),
          h('dd', { id: 'summary-count', text: `${f.count} 题 · ${ASSIST_SHORT[f.assist] || '标准限时'}` }),
          h('dt', { text: '历史影子' }),
          h('dd', {
            text: `${state.ghostInfo.sampleCount || 0} 条样本 · ${state.ghostInfo.ready ? '可复现历史作答' : '积累中（样本不足不计排位）'}`,
          }),
        ),
        f.opponentMode === 'ai'
          ? h(
              'div',
              { class: 'ai-meta-banner' },
              h('p', { class: 'small-text', text: `AI 模型：${state.aiConfig.model || '未填写'} · 接口：${state.aiConfig.baseUrl || '未填写'}` }),
              h('p', {
                class: 'small-text',
                text: state.aiConfig.allowLocal ? '已开启 allowLocal（仅允许本机/内网地址）' : '公网 HTTPS 模式（未允许私网地址）',
              }),
              h('a', { href: '#settings', class: 'btn btn-small btn-cyan', text: '去设置 AI 接口 / Key' }),
            )
          : null,
        h('button', {
          type: 'button',
          id: 'free-start-btn',
          class: 'btn btn-primary btn-large',
          'data-action': 'start-free',
          'data-start-button': 'true',
          text: '展开战书 · 开始对局',
        }),
        h('p', {
          id: 'free-start-status',
          class: 'small-text muted',
          'aria-live': 'polite',
          text: state.freeStartStatus || '快捷键：A–J 选项 · 1/2/3 技能 · Enter 提交或下一题 · Esc 暂停。',
        }),
      ),
    ),
  );

  const bottomGrid = h(
    'div',
    { class: 'grid-2' },
    h(
      'section',
      { class: 'self-study-promo stack' },
      h('p', { class: 'eyebrow', text: '自习教室 · 完整保留原助手' }),
      h('h2', { text: '先去自习，再来踢馆' }),
      h('p', { text: '快练、续卷、专项、拆题、独立验证、限时模考、原卷复盘与原文回查全部保留。自习错题和用时还会塑造「过去的我」影子。' }),
      h(
        'div',
        { class: 'btn-row' },
        h('a', { href: '#study', class: 'btn btn-gold', text: '进入自习教室' }),
        state.legacyAvailable ? h('button', { type: 'button', class: 'btn btn-ghost', 'data-action': 'legacy-import', text: '只读同步原小助手试卷' }) : null,
      ),
      h('p', {
        class: 'small-text muted',
        text: state.legacyAvailable ? `本机原库：${state.legacyLabel}` : (state.legacyLabel || '未启用原助手同步，可在自习教室直接导入试卷。'),
      }),
    ),
    h(
      'section',
      { class: 'panel stack' },
      h(
        'div',
        { class: 'panel-head' },
        h('div', {}, h('h2', { text: '今日小目标与错题' }), h('p', { text: '小目标每天固定轮换，错题可跨场攻克。' })),
        h('a', { href: '#records', class: 'btn btn-small btn-ghost', text: '查看战绩图鉴' }),
      ),
      dailyTasksList(),
      h(
        'div',
        { class: 'btn-row' },
        h('span', { class: 'tag tag-pink', text: `未掌握错题 ${Number(profile.unmasteredCount || 0)} 题` }),
        h('button', { type: 'button', class: 'btn btn-small btn-primary', 'data-action': 'start-revenge', text: '错题复仇' }),
        h('button', { type: 'button', class: 'btn btn-small btn-ghost', 'data-action': 'sync-wrong-study', text: '错题送自习' }),
      ),
    ),
  );

  root.replaceChildren(h('div', { class: 'shell stack-lg' }, hero, activeBanner, opponentCards, storySection, freeSection, bottomGrid));
}

function fighterSpeech(b, who) {
  const isHero = who === 'girl';
  if (b.phase === 'finished') {
    const outcome = b.result?.outcome;
    if (isHero) {
      return outcome === 'win'
        ? '烟花看见了！这局是我凭实力赢的！'
        : outcome === 'lose'
          ? '错题是路标，我复盘完再来请教你！'
          : '同时停笔也不赖，下次再分高下！';
    }
    return outcome === 'win' ? '烟花看完了，这题你怎么想？' : outcome === 'lose' ? '你的进步比标准答案更有意思。' : '势均力敌，再约一局如何。';
  }
  if (b.phase === 'feedback' && b.feedback) {
    const fb = b.feedback;
    if (fb.outcomeKind === 'fast_win' || fb.outcomeKind === 'slow_win' || fb.outcomeKind === 'assisted_win') {
      return isHero ? (fb.fastWin ? '看见没？我先落笔啦！' : '答对了！稳稳破防！') : '答得不错，下一题我不会让你。';
    }
    if (fb.outcomeKind === 'partial') return isHero ? '差一点全对，漏的那项我记住了。' : '漏选也是线索，回去补那一项。';
    if (fb.outcomeKind === 'ungraded') return '这题需要人工核对原文，本回合平局。';
    return isHero ? (fb.timedOut ? '时间到了……下次先写最有把握的答案！' : '这个坑我记下了，错题本见！') : '看清限定词，比盲目手速更重要。';
  }
  if (isHero) return b.roundState?.flowActive ? '心流来了！我感觉题目变慢了！' : '圈出限定词，想清楚再落笔！';
  return b.roundState?.bossSourceLabel || '请亮出你的答案。';
}

function renderBattle(options = {}) {
  const root = $('#route-battle');
  if (!root) return;
  const b = state.battle;
  if (!b) {
    root.replaceChildren(
      h(
        'div',
        { class: 'shell stack' },
        h(
          'div',
          { class: 'panel stack' },
          h('p', { class: 'eyebrow', text: '对战舞台' }),
          h('h1', { text: '当前没有进行中的对局' }),
          h('p', { class: 'muted', text: '可以直接用默认演练包来一局，或回大厅自定义题库、剧情和对手。' }),
          h(
            'div',
            { class: 'btn-row' },
            h('button', {
              type: 'button',
              class: 'btn btn-primary btn-large',
              'data-action': 'start-free',
              'data-start-button': 'true',
              text: '快速开始 5 题标准局',
            }),
            h('a', { href: '#home', class: 'btn btn-ghost', text: '返回大厅自由配置' }),
            h('a', { href: '#study', class: 'btn btn-ghost', text: '去自习教室' }),
          ),
        ),
      ),
    );
    updateBodyClasses();
    return;
  }

  const rs = b.roundState || {};
  const q = b.question || { stem: '', options: [], type: '单选', points: 10 };
  const animKey = `${b.id}:${b.roundIndex}:${b.phase}`;
  const shouldAnimate = b.phase === 'feedback' && state.lastFeedbackAnimKey !== animKey;
  if (shouldAnimate) state.lastFeedbackAnimKey = animKey;

  let heroImg = 'hero-neutral';
  let bossImg = 'boss-neutral';
  if (b.phase === 'finished') {
    const outcome = b.result?.outcome;
    heroImg = outcome === 'win' ? 'hero-happy' : 'hero-neutral';
    bossImg = outcome === 'lose' ? 'boss-happy' : outcome === 'win' ? 'boss-hit' : 'boss-neutral';
  } else if (b.phase === 'feedback' && b.feedback) {
    const fb = b.feedback;
    if (fb.playerScore !== null && fb.playerScore === fb.points && !fb.timedOut) heroImg = 'hero-happy';
    else if (fb.outcomeKind === 'partial' || fb.outcomeKind === 'ungraded') heroImg = 'hero-neutral';
    else heroImg = 'hero-hit';
    if ((fb.damageToBoss || 0) > 0 || b.bossHp <= 0) bossImg = 'boss-hit';
    else if ((fb.damageToPlayer || 0) > 0) bossImg = 'boss-happy';
  }

  const playerFighter = h(
    'article',
    { class: `fighter-card fighter-player ${shouldAnimate ? (b.feedback?.damageToPlayer > 0 ? 'anim-shake' : 'anim-pop') : ''}` },
    portraitCard(`assets/characters/${heroImg}.webp`, '蓝白校服少年小舟', 'portrait-hero', 'portrait-hero-wrap', '小舟 · 挑战者'),
    h('div', { class: 'fighter-name-row' }, h('strong', { text: state.profile?.nickname || '小舟' }), h('span', { class: 'tag tag-pink', text: `连击 ${b.combo || 0}` })),
    h(
      'div',
      { class: 'hp-row' },
      h('progress', { id: 'player-hp-bar', max: b.playerHpMax || 100, value: b.playerHp ?? 100, 'aria-label': '小舟心态生命值' }),
      h('span', { class: 'hp-number', text: `${b.playerHp ?? 0}/${b.playerHpMax ?? 100}` }),
    ),
    h(
      'div',
      { class: 'fighter-stats' },
      h('span', { class: 'tag tag-gold', text: `灵感 ${b.focus ?? 0}/${b.maxFocus ?? 5}` }),
      h('span', { class: 'tag', text: `最高连击 ${b.maxCombo ?? 0}` }),
    ),
    h('p', { class: 'fighter-bubble', text: fighterSpeech(b, 'girl') }),
  );

  const dots = h(
    'div',
    { class: 'round-dots', 'aria-label': '回合进度圆点' },
    Array.from({ length: b.totalRounds || 0 }, (_, i) => {
      const hist = b.history?.[i];
      let cls = '';
      if (hist) {
        if (['fast_win', 'slow_win', 'assisted_win'].includes(hist.outcomeKind)) cls = 'is-win';
        else if (hist.outcomeKind === 'partial' || hist.outcomeKind === 'ungraded') cls = 'is-partial';
        else cls = 'is-lose';
      }
      if (b.phase !== 'finished' && i === b.roundIndex) cls += ' is-current';
      return h('span', { class: `round-dot ${cls}`, title: `第 ${i + 1} 题`, 'data-round-dot': String(i + 1) });
    }),
  );

  const bossSeconds = Number(rs.bossSeconds || 0);
  const limitMs = rs.limitMs == null ? null : Number(rs.limitMs);
  const initialElapsed = currentElapsedMs();
  const initialRemaining = limitMs !== null ? Math.max(0, limitMs - initialElapsed) : null;

  const centerInfo = h(
    'div',
    { class: 'stage-center' },
    h('div', {
      class: 'round-counter',
      text: b.phase === 'finished' ? `${b.totalRounds} 题战罢` : `第 ${b.roundIndex + 1} / ${b.totalRounds} 题`,
    }),
    dots,
    b.phase === 'question'
      ? h(
          'div',
          {
            id: 'battle-timer-box',
            class: `boss-meter-box ${limitMs !== null && initialRemaining <= 3000 && !b.paused ? 'timer-danger' : ''}`,
          },
          h(
            'div',
            { class: 'timer-line' },
            h('span', {
              id: 'battle-time-text',
              text: b.paused
                ? '已暂停（计时冻结）'
                : limitMs !== null
                  ? `剩余 ${(initialRemaining / 1000).toFixed(1)} 秒`
                  : '无压练习 · 不限时',
            }),
          ),
          h('progress', {
            id: 'battle-time-progress',
            class: 'time-progress',
            max: limitMs || 1,
            value: limitMs !== null ? initialRemaining : 0,
            'aria-label': '本题剩余时间',
          }),
          h('span', { id: 'elapsed-inline', class: 'small-text muted', text: `已用时 ${(initialElapsed / 1000).toFixed(1)}s` }),
        )
      : h('p', {
          class: 'small-text muted',
          text: b.phase === 'feedback' ? `本题用时 ${((b.feedback?.elapsedMs || 0) / 1000).toFixed(1)}s` : `总用时 ${b.result?.durationSec ?? 0}s`,
        }),
    h(
      'div',
      { class: 'boss-meter-box' },
      h('strong', { text: '做题王落笔条' }),
      h('progress', {
        id: 'boss-progress-bar',
        class: 'progress-boss',
        max: 1,
        value: b.phase === 'question' ? clamp(rs.bossProgress || 0, 0, 1) : clamp((b.feedback?.elapsedMs || 0) / Math.max(1, bossSeconds * 1000), 0, 1),
        'aria-label': '做题王落笔进度',
      }),
      h('div', {
        id: 'boss-progress-text',
        class: 'small-text',
        text: b.phase === 'question'
          ? `做题王预计落笔 ${Math.round(clamp(rs.bossProgress || 0, 0, 1) * 100)}%（参考标尺 ${bossSeconds.toFixed(1)}s）`
          : `本题参考落笔 ${bossSeconds.toFixed(1)}s · ${b.feedback?.bossSourceLabel || ''}`,
      }),
    ),
  );

  const bossFighter = h(
    'article',
    { class: `fighter-card fighter-boss ${shouldAnimate ? (b.feedback?.damageToBoss > 0 ? 'anim-shake' : 'anim-pop') : ''}` },
    portraitCard(`assets/characters/${bossImg}.webp`, '做题王', `portrait-${bossImg}`, 'portrait-boss-wrap', b.bossName || '做题王', true),
    h('div', { class: 'fighter-name-row' }, h('strong', { text: b.bossName || '做题王' }), h('span', { class: 'tag tag-cyan', text: OPPONENT_META[b.opponentMode]?.short || '标准答案' })),
    h(
      'div',
      { class: 'hp-row' },
      h('progress', {
        id: 'boss-hp-bar',
        class: 'progress-boss',
        max: b.bossHpMax || 100,
        value: b.bossHp ?? 100,
        'aria-label': '做题王生命值',
      }),
      h('span', { class: 'hp-number', text: `${b.bossHp ?? 0}/${b.bossHpMax ?? 100}` }),
    ),
    h(
      'div',
      { class: 'fighter-stats' },
      h('span', { class: 'tag', text: `对手基准 ${b.opponentRating || 1220}` }),
      h('span', { class: 'tag', text: `连续压制 ${b.bossStreak || 0}` }),
    ),
    h('p', { class: 'fighter-bubble', text: fighterSpeech(b, 'boss') }),
  );

  const stage = h(
    'section',
    { class: `battle-stage ${b.phase === 'finished' && b.result?.outcome === 'win' ? 'outcome-win' : ''}`, 'aria-label': '双方状态舞台' },
    h('div', { class: 'fighters-grid' }, playerFighter, centerInfo, bossFighter),
  );

  const topbar = h(
    'div',
    { class: 'battle-topbar' },
    h('a', { href: '#home', class: 'btn btn-small btn-ghost', 'data-leave-battle': 'true', text: '← 返回大厅（自动暂停）' }),
    h(
      'div',
      {},
      h('h1', { class: 'battle-title', text: b.chapterTitle || b.sourceLabel || (b.mode === 'story' ? '剧情对战' : b.mode === 'revenge' ? '错题复仇' : '自由对战') }),
      b.scopeLabel ? h('div', { class: 'small-text muted', text: b.scopeLabel }) : null,
    ),
    h(
      'div',
      { class: 'pill-row' },
      h('span', { class: 'tag tag-cyan', text: OPPONENT_META[b.opponentMode]?.title || b.opponentMode }),
      h('span', { class: `tag ${b.rated ? 'tag-gold' : ''}`, text: b.rated ? '排位计分' : '练习不计排位' }),
      h('span', { class: 'tag', text: ASSIST_SHORT[b.assist] || b.assist }),
      h('span', { class: 'tag', text: DIFFICULTY_LABELS[b.difficulty] || b.difficulty }),
      h('button', { type: 'button', class: 'btn btn-small btn-ghost', 'data-action': 'open-rules', text: '规则' }),
    ),
  );

  const aiBanner = b.opponentMode === 'ai' && b.aiMeta && Object.keys(b.aiMeta).length
    ? h(
        'div',
        { class: 'ai-meta-banner', 'data-ai-meta': 'true' },
        h('strong', {
          text: `AI 开局作答：共请求 ${b.aiMeta.requested ?? b.totalRounds} 题，AI 作答 ${b.aiMeta.answered ?? 0} 题，回退基准替身 ${b.aiMeta.fallback ?? 0} 题。`,
        }),
        b.aiMeta.reason ? h('div', { class: 'small-text', text: `回退原因：${b.aiMeta.reason}` }) : null,
        b.roundState?.aiFallback ? h('div', { class: 'small-text', text: '当前这道题由「AI 回退基准替身」出牌。' }) : null,
      )
    : null;
  const unratedBanner = !b.rated && b.unratedReason
    ? h('p', { class: 'small-text muted', text: `本局不计排位积分：${b.unratedReason}` })
    : null;

  const pausedBanner = b.paused && b.phase === 'question'
    ? h(
        'div',
        { id: 'paused-banner', class: 'paused-banner', role: 'status' },
        h(
          'div',
          {},
          h('strong', { text: '已暂停 · 计时已冻结' }),
          h('div', { class: 'small-text', text: b.pauseReason || '点击「继续作答」后从剩余时间继续。' }),
        ),
        h(
          'div',
          { class: 'btn-row' },
          h('button', { type: 'button', id: 'resume-battle-btn', class: 'btn btn-primary resume-btn', 'data-action': 'resume-battle', text: '继续作答' }),
          h('button', { type: 'button', class: 'btn btn-danger', 'data-action': 'confirm-concede', text: '结束本场' }),
        ),
      )
    : null;

  const questionMeta = h(
    'div',
    { class: 'question-meta' },
    h('span', { class: 'tag tag-pink', text: q.type || '题目' }),
    h('span', { class: 'tag tag-cyan', text: q.category || q.topic || '综合' }),
    h('span', { class: 'tag', text: `${q.points ?? 10} 分` }),
    q.type === '多选' ? h('span', { class: 'tag tag-gold', text: `多选 · 漏选部分分 ${q.partial ?? 0}` }) : null,
    rs.assisted && b.phase === 'question' ? h('span', { class: 'tag tag-gold', text: '辅助作答中' }) : null,
    rs.flowActive && b.phase === 'question' ? h('span', { class: 'tag tag-pink', text: '心流爆发中' }) : null,
  );

  const flagNode = q.flag && /^[0-9a-f]{12}$/.test(q.flag)
    ? h('div', { class: 'flag-box' }, h('img', { class: 'flag-img', src: `assets/flags/${q.flag}.svg`, alt: '一面旗帜图案' }))
    : null;

  const stemNode = h('h2', { id: 'question-stem', class: stemClass(q.stem), tabindex: '-1', text: q.stem || '' });

  let bodyContent = null;
  if (b.phase === 'question') bodyContent = renderQuestionControls(b, q, rs);
  else if (b.phase === 'feedback') bodyContent = renderFeedbackBlock(b, q, b.feedback || {});
  else bodyContent = renderResultBlock(b);

  const questionCard = h(
    'section',
    { class: 'question-card', 'aria-label': b.phase === 'finished' ? '本场结算' : '题目与交锋' },
    b.phase === 'finished' ? null : questionMeta,
    b.phase === 'finished' ? null : stemNode,
    b.phase === 'finished' ? null : flagNode,
    bodyContent,
  );

  root.replaceChildren(h('div', { class: 'shell stack' }, topbar, aiBanner, unratedBanner, pausedBanner, stage, questionCard));
  updateBodyClasses();
  if (options.preserveFocusSelector) {
    const target = $(options.preserveFocusSelector, root);
    if (target && !target.disabled) target.focus({ preventScroll: true });
  }
}

function renderQuestionControls(b, q, rs) {
  const disabled = !canInteract();
  const hiddenSet = new Set(Array.isArray(rs.hidden) ? rs.hidden : []);
  let inputArea = null;
  if (q.type === '单选' || q.type === '多选' || q.type === '判断') {
    inputArea = h(
      'div',
      { id: 'options-grid', class: 'options-grid', role: 'group', 'aria-label': q.type === '多选' ? '多选选项（可多选）' : '选项' },
      (q.options || []).map((text, i) => {
        const val = optionValueForIndex(q, i);
        const eliminated = hiddenSet.has(i);
        const selected = state.selectedChoices.has(val);
        return h(
          'button',
          {
            type: 'button',
            class: `option-btn ${selected ? 'is-selected' : ''} ${eliminated ? 'is-eliminated' : ''}`,
            'data-action': 'choose-option',
            'data-value': val,
            'data-index': String(i),
            'data-letter': LABELS[i],
            'aria-pressed': selected ? 'true' : 'false',
            disabled: disabled || eliminated,
            title: eliminated ? '该干扰项已被排除' : `快捷键 ${LABELS[i]}`,
          },
          h('span', { class: 'option-key', text: LABELS[i] }),
          h('span', { class: 'option-text', text }),
          h('span', { class: 'option-state', text: eliminated ? '已排除' : selected ? '已选' : '' }),
        );
      }),
    );
  } else {
    const common = {
      id: 'battle-answer-input',
      class: 'battle-answer-input',
      maxlength: 1000,
      disabled,
      placeholder: q.type === '填空' ? '在这里输入答案…' : '按得分点分条写下你的表述…',
      value: state.textAnswer || '',
      'aria-label': '你的答案',
    };
    const input = q.type === '简答'
      ? h('textarea', { ...common, rows: 4 })
      : h('input', { ...common, type: 'text', autocomplete: 'off' });
    input.value = state.textAnswer || '';
    inputArea = h(
      'div',
      { class: 'answer-input-box' },
      h('label', { for: 'battle-answer-input', class: 'field-label', text: q.type === '填空' ? '填写答案（Enter 提交）' : '分点作答' }),
      input,
      h('small', { class: 'muted', text: '草稿自动同步到服务端；刷新后从服务端草稿恢复。' }),
    );
  }

  const skills = h(
    'div',
    { class: 'skills-grid', 'aria-label': '对战技能' },
    ['hint', 'rewind', 'flow'].map((id) => {
      const info = skillAvailability(b, id);
      const meta = SKILL_META[id];
      const statusText = info.active
        ? '心流已激活'
        : info.used
          ? '本题已用'
          : !info.canUse && id === 'rewind' && rs.limitMs == null
            ? '不限时不可用'
            : !info.canUse
              ? `需 ${info.cost} 灵感或不可用`
              : meta.desc;
      return h(
        'button',
        {
          type: 'button',
          class: `skill-btn ${info.active ? 'is-active' : ''}`,
          'data-action': 'use-skill',
          'data-skill': id,
          disabled: disabled || !info.canUse,
          title: info.desc,
          'aria-label': `技能 ${meta.name}，快捷键 ${meta.key}，消耗 ${info.cost} 灵感`,
        },
        h('div', { class: 'skill-btn-head' }, h('span', { text: meta.name }), h('kbd', { text: meta.key })),
        h('small', { text: `${info.cost} 灵感 · ${statusText}` }),
      );
    }),
  );

  const actionBar = h(
    'div',
    { class: 'battle-action-bar' },
    h(
      'div',
      { class: 'battle-action-inner' },
      h(
        'label',
        { class: 'check-row instant-inline' },
        h('input', { type: 'checkbox', id: 'instant-submit-inline', 'data-pref': 'instantSubmit', checked: Boolean(state.prefs.instantSubmit) }),
        h('span', { text: '单选点选即交' }),
      ),
      h(
        'div',
        { class: 'battle-action-buttons' },
        h('button', {
          type: 'button',
          id: 'submit-answer-btn',
          class: 'btn btn-primary btn-large',
          'data-action': 'submit-answer',
          disabled,
          text: state.submitting ? '判分中…' : '提交答案',
        }),
        h('button', {
          type: 'button',
          id: 'blank-answer-btn',
          class: 'btn btn-ghost',
          'data-action': 'submit-blank',
          disabled,
          text: '交白卷',
        }),
        h('button', { type: 'button', id: 'pause-battle-btn', class: 'btn btn-ghost', 'data-action': 'pause-battle', text: '暂停' }),
      ),
    ),
    h('div', {
      id: 'submit-status',
      class: 'small-text muted',
      'aria-live': 'polite',
      text: state.submitting ? '正在交卷判分…' : 'A–J 选选项 · 1/2/3 用技能 · Enter 提交 · Esc 暂停',
    }),
  );

  return h('div', { class: 'stack' }, inputArea, rs.hintText ? h('div', { class: 'hint-box', role: 'note', text: rs.hintText }) : null, skills, actionBar);
}

function renderFeedbackBlock(b, q, fb) {
  const kind = fb.outcomeKind || 'ungraded';
  const tone = ['fast_win', 'slow_win', 'assisted_win'].includes(kind)
    ? 'feedback-good'
    : kind === 'partial' || kind === 'ungraded'
      ? 'feedback-partial'
      : 'feedback-bad';
  const points = fb.points ?? q.points ?? 10;
  const playerFull = fb.playerScore !== null && fb.playerScore === points;

  return h(
    'div',
    { class: 'feedback-wrap stack', 'data-feedback': 'true', 'data-outcome-kind': kind },
    h(
      'div',
      { class: `feedback-banner ${tone}`, role: 'status' },
      h('h3', { text: fb.headline || '交锋结果' }),
      h(
        'div',
        { class: 'pill-row' },
        h('span', { class: 'tag tag-cyan', text: OUTCOME_KIND_LABELS[kind] || kind }),
        fb.timedOut ? h('span', { class: 'tag tag-gold', text: '到时自动交卷' }) : null,
        fb.assisted ? h('span', { class: 'tag tag-pink', text: '辅助作答' }) : null,
        fb.flowActive ? h('span', { class: 'tag tag-pink', text: '心流爆发' }) : null,
        playerFull ? h('span', { class: 'tag tag-ok', text: '满分答对' }) : null,
      ),
    ),
    h(
      'div',
      { class: 'answer-trio' },
      h(
        'article',
        { class: 'feedback-card feedback-player', 'data-card': 'player' },
        h('h4', { text: '你的答案' }),
        h('p', { class: 'answer-value', text: formatAnswer(q, fb.playerAnswer) }),
        h('p', { text: `得分：${fb.playerScore === null || fb.playerScore === undefined ? '待人工复核' : fb.playerScore} / ${points}` }),
        h('p', { class: 'small-text muted', text: `用时 ${(Number(fb.elapsedMs || 0) / 1000).toFixed(1)} 秒${fb.timedOut ? ' · 到时交卷' : ''}` }),
      ),
      h(
        'article',
        { class: 'feedback-card feedback-boss', 'data-card': 'boss' },
        h('h4', { text: '做题王写的答案' }),
        h('p', { class: 'answer-value', text: formatAnswer(q, fb.bossAnswer) }),
        h('p', { text: `本地判分：${fb.bossScore === null || fb.bossScore === undefined ? '待核' : fb.bossScore} / ${points}` }),
        h('p', {
          class: 'small-text muted',
          text: `${fb.bossSourceLabel || '标准答案化身'} · 落笔标尺 ${Number(fb.bossSeconds || 0).toFixed(1)}s${fb.bossSource === 'ai-fallback' ? ' · AI回退替身' : ''}`,
        }),
      ),
      h(
        'article',
        { class: 'feedback-card feedback-reference', 'data-card': 'reference' },
        h('h4', { text: '标准参考答案' }),
        h('p', { class: 'answer-value', text: fb.reference || '见解析' }),
        h('p', { class: 'small-text muted', text: kind === 'ungraded' ? '本题触发人工复核条件，本回合平局不伤血' : '判分仅以此本机标准答案为准' }),
      ),
    ),
    h(
      'div',
      { class: 'damage-strip' },
      h('span', {}, '对做题王破防伤害 ', h('strong', { class: 'damage-num', text: String(fb.damageToBoss ?? 0) })),
      h('span', {}, '你受到压迫伤害 ', h('strong', { class: 'damage-num', text: String(fb.damageToPlayer ?? 0) })),
      h('span', {
        class: 'small-text',
        text: `你的心态 ${fb.playerHpBefore ?? '-'} → ${fb.playerHpAfter ?? '-'} · 做题王 ${fb.bossHpBefore ?? '-'} → ${fb.bossHpAfter ?? '-'}`,
      }),
    ),
    h('div', { class: 'note-block' }, h('strong', { text: '解析：' }), h('span', { text: fb.note || '本题为演练设定，核对标准答案即可。' })),
    Array.isArray(fb.rubric) && fb.rubric.length
      ? h('ul', { class: 'small-text' }, fb.rubric.map((r) =>
          h('li', { text: `${r.label}（${r.points} 分）：参考 ${Array.isArray(r.accept) ? r.accept.join(' / ') : ''}` })))
      : null,
    h('p', { class: 'source-line', text: `出处与依据：${fb.source || '本机题库'}` }),
    h(
      'div',
      { class: 'btn-row' },
      h('button', {
        type: 'button',
        id: 'next-round-btn',
        class: 'btn btn-primary btn-large',
        'data-action': 'next-round',
        'aria-keyshortcuts': 'Enter',
        text: fb.willEnd ? '查看本场结果' : '下一题',
      }),
      h('button', {
        type: 'button',
        id: 'ai-explain-btn',
        class: 'btn btn-cyan',
        'data-action': 'ai-explain',
        disabled: state.aiExplainLoading,
        text: state.aiExplainLoading ? 'AI 讲题思考中…' : 'AI 讲这题',
      }),
      h('button', { type: 'button', id: 'report-question-btn', class: 'btn btn-ghost', 'data-action': 'report-question', text: '题目报错' }),
    ),
    state.aiExplainLoading
      ? h('div', { class: 'ai-result-box', role: 'status', text: '正在请求 AI 补充讲解（不会改动分数、HP 或回合进度）…' })
      : null,
    !state.aiExplainLoading && state.aiExplainText
      ? h('div', { class: 'ai-result-box', id: 'ai-explain-result' }, h('strong', { text: 'AI 补充讲解（仅供理解，不替代上方标准答案）\n' }), state.aiExplainText)
      : null,
    state.aiExplainError
      ? h('p', { class: 'form-error', id: 'ai-explain-error', role: 'alert', text: `AI 讲题暂不可用：${state.aiExplainError}` })
      : null,
  );
}

function renderResultBlock(b) {
  const r = b.result || {};
  const outcome = r.outcome || b.outcome || 'draw';
  const delta = Number(r.ratingDelta ?? b.ratingDelta ?? 0);
  const deltaText = delta > 0 ? `+${delta}` : String(delta);
  const chapter = state.chapters.find((c) => c.id === b.chapterId);
  const storyLines = chapter ? (outcome === 'win' ? chapter.winLines || [] : chapter.loseLines || []) : [];
  const allCleared = state.chapters.length >= 5 && state.chapters.every((c) => c.cleared);

  return h(
    'div',
    { class: 'stack-lg', 'data-result': 'true', 'data-outcome': outcome },
    h(
      'section',
      { class: `result-hero outcome-${outcome}` },
      h(
        'div',
        { class: 'result-grid' },
        h(
          'div',
          {},
          h('p', { class: 'eyebrow', text: `本场结算 · ${r.rated ? '排位计分局' : '练习局'}` }),
          h('h2', {
            class: 'result-title',
            id: 'result-outcome-title',
            text: r.outcomeLabel || (outcome === 'win' ? '你赢了！' : outcome === 'lose' ? '再战必胜' : '势均力敌'),
          }),
          h('p', { text: r.headline || '' }),
          h('p', { class: 'muted', text: r.summary || '' }),
          h(
            'div',
            { class: 'result-metrics' },
            h('div', { class: 'metric-box' }, h('strong', { text: `${r.correctFull ?? 0}/${r.totalRounds ?? b.totalRounds}` }), h('span', { text: '满分题数' })),
            h('div', { class: 'metric-box' }, h('strong', { text: `${b.playerHp}/${b.playerHpMax} : ${b.bossHp}/${b.bossHpMax}` }), h('span', { text: '剩余心态 HP 比' })),
            h('div', { class: 'metric-box' }, h('strong', { text: r.rated ? deltaText : '不计分' }), h('span', { text: r.rated ? 'Elo 积分变化' : '练习模式' })),
            h('div', { class: 'metric-box' }, h('strong', { text: String(r.maxCombo ?? b.maxCombo ?? 0) }), h('span', { text: '最高连击' })),
          ),
          h('p', {
            class: 'small-text',
            text: r.rated ? `积分明细：${r.ratingBefore} → ${r.ratingAfter}（${deltaText}）` : `本局未计 Elo：${r.unratedReason || b.unratedReason || '练习局'}`,
          }),
          Array.isArray(r.advice) && r.advice.length
            ? h('div', { class: 'note-block' }, h('strong', { text: '复盘建议' }), h('ul', {}, r.advice.map((line) => h('li', { text: line }))))
            : null,
          h(
            'label',
            { class: 'field', text: '战报分享文案（与唯一判胜规则一致）' },
            h('textarea', { id: 'share-text', class: 'share-box', readOnly: true, value: r.shareText || '', 'aria-label': '战报分享文案' }),
          ),
          h(
            'div',
            { class: 'btn-row' },
            h('button', {
              type: 'button',
              id: 'rematch-btn',
              class: 'btn btn-primary btn-large',
              'data-action': 'rematch',
              'data-start-button': 'true',
              text: '再来一局',
            }),
            h('a', { href: '#home', class: 'btn btn-ghost', text: '返回大厅' }),
            h('a', { href: '#records', class: 'btn btn-ghost', text: '去错题本' }),
            h('button', { type: 'button', class: 'btn btn-cyan', 'data-action': 'sync-wrong-study', text: '错题同步自习' }),
            h('button', { type: 'button', class: 'btn btn-ghost', 'data-action': 'copy-share', text: '复制战报' }),
          ),
        ),
        h(
          'div',
          { class: 'grid-2' },
          portraitCard(`assets/characters/${outcome === 'win' ? 'hero-happy' : 'hero-neutral'}.webp`, '小舟结算表情', 'portrait-hero', 'portrait-hero-wrap', outcome === 'win' ? '烟花为你升起' : '下局再战'),
          portraitCard(
            `assets/characters/${outcome === 'lose' ? 'boss-happy' : 'boss-hit'}.webp`,
            '做题王结算表情',
            outcome === 'lose' ? 'portrait-boss-happy' : 'portrait-boss-hit',
            'portrait-boss-wrap',
            outcome === 'lose' ? '做题王守擂成功' : '做题王复盘',
            true,
          ),
        ),
      ),
    ),
    storyLines.length || allCleared
      ? h(
          'section',
          { class: 'story-banner stack' },
          h('h2', { text: allCleared ? '真结局 · 超越标准答案的人' : outcome === 'win' ? '本章战后台词' : '战后复盘对白' }),
          storyLines.map((line, idx) => {
            const isHero = idx % 2 === 0;
            return h(
              'div',
              { class: 'dialogue-box' },
              portraitCard(
                isHero ? 'assets/characters/hero-happy.webp' : 'assets/characters/boss-neutral.webp',
                isHero ? '小舟' : '做题王',
                isHero ? 'portrait-hero' : 'portrait-boss-neutral',
                isHero ? 'portrait-hero-wrap' : 'portrait-boss-wrap',
              ),
              h('div', {}, h('strong', { class: isHero ? 'tag tag-pink' : 'tag tag-cyan', text: isHero ? '小舟' : '做题王' }), h('p', { text: line })),
            );
          }),
          allCleared
            ? h(
                'div',
                { class: 'notice-banner' },
                h('p', { text: '烟花落进教室，照亮了试卷，也照亮了纸面之外的你们。标准答案仍是尺子，但握笔的人已经有了自己的光。' }),
                state.profile?.story?.endingSeen
                  ? h('span', { class: 'tag tag-gold', text: '结局已收藏 ✓' })
                  : h('button', { type: 'button', class: 'btn btn-gold btn-small', 'data-action': 'mark-ending', text: '收藏真结局纪念' }),
              )
            : null,
        )
      : null,
    h(
      'section',
      { class: 'panel stack' },
      h(
        'div',
        { class: 'panel-head' },
        h('div', {}, h('h2', { text: `逐题复盘（${b.history?.length || 0} 题）` }), h('p', { text: '展开任意一题核对三方答案、解析与出处；发现题目问题可直接报错。' })),
      ),
      h(
        'ol',
        { class: 'review-list' },
        (b.history || []).map((item, idx) => {
          const q = item.question || { type: item.type, options: [] };
          return h(
            'li',
            {},
            h(
              'details',
              { class: 'review-item', 'data-review-index': String(idx) },
              h('summary', {
                text: `第 ${idx + 1} 题 · ${item.type || q.type || ''} · ${OUTCOME_KIND_LABELS[item.outcomeKind] || '已结算'} · 得分 ${item.playerScore ?? '待核'}/${item.points ?? q.points ?? '-'}`,
              }),
              h(
                'div',
                { class: 'review-body stack' },
                h('p', { text: item.stem || q.stem || '' }),
                h('p', { text: `你的答案：${formatAnswer(q, item.playerAnswer)}（${item.playerScore ?? '待核'} 分）` }),
                h('p', { text: `做题王答案：${formatAnswer(q, item.bossAnswer)}（${item.bossScore ?? '待核'} 分）` }),
                h('p', { text: `标准答案：${item.reference || ''}` }),
                item.note ? h('p', { class: 'small-text muted', text: `解析：${item.note}` }) : null,
                item.source ? h('p', { class: 'source-line', text: `出处：${item.source}` }) : null,
                h('button', {
                  type: 'button',
                  class: 'btn btn-small btn-ghost',
                  'data-action': 'report-review',
                  'data-history-index': String(idx),
                  text: '报错这道题',
                }),
              ),
            ),
          );
        }),
      ),
    ),
  );
}

function buildEloChart() {
  const history = Array.isArray(state.profile?.ratingHistory)
    ? state.profile.ratingHistory
    : Array.isArray(state.profile?.eloHistory)
      ? state.profile.eloHistory
      : [];
  const pointsData = history.length ? history : [{ rating: state.profile?.rating || 1200 }];
  const values = pointsData.map((p) => Number(p.rating) || 1200);
  const minV = Math.floor(Math.min(...values) / 25) * 25 - 10;
  const maxV = Math.ceil(Math.max(...values) / 25) * 25 + 10;
  const width = 640;
  const height = 210;
  const padX = 46;
  const padY = 26;
  const span = Math.max(20, maxV - minV);
  const coords = values.map((v, i) => {
    const x = values.length === 1 ? width / 2 : padX + (i / (values.length - 1)) * (width - padX * 2);
    const y = height - padY - ((v - minV) / span) * (height - padY * 2);
    return [Math.round(x * 10) / 10, Math.round(y * 10) / 10];
  });
  const svg = svgEl('svg', {
    class: 'elo-svg',
    viewBox: `0 0 ${width} ${height}`,
    role: 'img',
    'aria-label': `Elo 积分走势，当前 ${state.profile?.rating || 1200} 分`,
  });
  [minV, Math.round((minV + maxV) / 2), maxV].forEach((tick) => {
    const y = Math.round((height - padY - ((tick - minV) / span) * (height - padY * 2)) * 10) / 10;
    svg.appendChild(svgEl('line', { x1: padX - 6, y1: y, x2: width - padX + 6, y2: y, class: 'elo-grid-line' }));
    svg.appendChild(svgEl('text', { x: 4, y: y + 4, fill: '#b8c7e6', 'font-size': '12' }, String(tick)));
  });
  svg.appendChild(svgEl('polyline', { class: 'elo-line', points: coords.map(([x, y]) => `${x},${y}`).join(' ') }));
  coords.slice(-30).forEach(([x, y]) => svg.appendChild(svgEl('circle', { cx: x, cy: y, r: 3.8, class: 'elo-dot' })));
  return h('div', { class: 'elo-chart-box' }, svg);
}

function renderRecords() {
  const root = $('#route-records');
  if (!root) return;
  const p = state.profile || {};
  const stats = p.stats || {};
  const wrongList = Array.isArray(p.wrongList) ? p.wrongList : [];
  const filteredWrong = wrongList.filter((item) => {
    if (state.recordsFilter === 'unmastered') return !item.mastered;
    if (state.recordsFilter === 'mastered') return Boolean(item.mastered);
    return true;
  });

  const statsPanel = h(
    'section',
    { class: 'stats-grid', 'aria-label': '生涯统计' },
    h('div', { class: 'metric-box' }, h('strong', { text: String(p.rating || 1200) }), h('span', { text: '当前 Elo 积分' })),
    h('div', { class: 'metric-box' }, h('strong', { text: p.rankTitle || '自习起步' }), h('span', { text: '当前段位' })),
    h('div', { class: 'metric-box' }, h('strong', { text: `${stats.won || 0}胜/${stats.drawn || 0}平/${stats.lost || 0}负` }), h('span', { text: `已结算场次 ${stats.played || 0}` })),
    h('div', { class: 'metric-box' }, h('strong', { text: `${stats.correctFull || 0}/${stats.totalScored || 0}` }), h('span', { text: '满分作答' })),
    h('div', { class: 'metric-box' }, h('strong', { text: `${stats.maxCombo || 0} 连击` }), h('span', { text: `零失误胜场 ${stats.perfectWins || 0}` })),
  );

  const badgesPanel = h(
    'section',
    { class: 'panel stack' },
    h('div', { class: 'panel-head' }, h('div', {}, h('h2', { text: '徽章墙' }), h('p', { text: '记录每一个突破瞬间，可在自习、影子与 AI 对战中点亮。' }))),
    h(
      'div',
      { class: 'badge-grid' },
      getBadgeCatalog().map((b) => {
        const unlocked = isBadgeUnlocked(b.id);
        return h(
          'article',
          { class: `badge-card ${unlocked ? 'is-unlocked' : ''}`, 'data-badge-id': b.id },
          h('div', { class: 'badge-icon', 'aria-hidden': 'true', text: b.mark }),
          h('h3', { text: b.title }),
          h('p', { class: 'small-text muted', text: b.desc }),
          h('span', { class: `tag ${unlocked ? 'tag-gold' : ''}`, text: unlocked ? '已点亮 ✓' : '未解锁' }),
        );
      }),
    ),
  );

  const wrongPanel = h(
    'section',
    { class: 'panel stack', id: 'wrongbook-panel' },
    h(
      'div',
      { class: 'panel-head' },
      h('div', {}, h('h2', { text: '错题本与复仇' }), h('p', { text: `共 ${wrongList.length} 题 · 未掌握 ${Number(p.unmasteredCount || 0)} 题。在另一场对战中未辅助满分答对，即可标记为「已掌握」。` })),
      h(
        'div',
        { class: 'segmented', role: 'group', 'aria-label': '错题筛选' },
        [['unmastered', '未掌握'], ['all', '全部'], ['mastered', '已掌握']].map(([id, label]) =>
          h('button', {
            type: 'button',
            class: state.recordsFilter === id ? 'is-active' : '',
            'data-action': 'filter-wrong',
            'data-filter': id,
            'aria-pressed': state.recordsFilter === id ? 'true' : 'false',
            text: label,
          })),
      ),
    ),
    h(
      'div',
      { class: 'form-grid-3' },
      h(
        'label',
        { class: 'field', text: '复仇对手' },
        h('select', { id: 'revenge-opponent' }, ['standard', 'ai', 'ghost'].map((id) => h('option', { value: id, text: OPPONENT_META[id].title }))),
      ),
      h(
        'label',
        { class: 'field', text: '复仇限时方式' },
        h(
          'select',
          { id: 'revenge-assist' },
          h('option', { value: 'standard', text: ASSIST_LABELS.standard }),
          h('option', { value: 'relaxed', text: ASSIST_LABELS.relaxed }),
          h('option', { value: 'untimed', text: ASSIST_LABELS.untimed }),
        ),
      ),
      h(
        'div',
        { class: 'btn-row' },
        h('button', { type: 'button', id: 'revenge-start-btn', class: 'btn btn-primary', 'data-action': 'start-revenge', text: '开始错题复仇' }),
      ),
    ),
    h(
      'div',
      { class: 'btn-row' },
      h('button', { type: 'button', id: 'sync-wrong-btn', class: 'btn btn-cyan', 'data-action': 'sync-wrong-study', text: '同步错题到自习教室' }),
      h('span', { class: 'small-text muted', text: '同步会生成或复用一份只含未掌握错题的自习卷，并在自习教室自动打开。' }),
    ),
    h('p', {
      id: 'records-action-status',
      class: 'muted small-text',
      'aria-live': 'polite',
      text: state.recordsStatusText || '提示：错题复仇属于针对性训练，不刷排位积分；真正掌握要靠独立复测。',
    }),
    filteredWrong.length
      ? h(
          'div',
          { class: 'wrong-list' },
          filteredWrong.map((item) => {
            const q = item.question || item.q || {};
            return h(
              'article',
              { class: `wrong-card ${item.mastered ? 'is-mastered' : ''}`, 'data-wrong-uid': item.uid },
              h(
                'div',
                { class: 'pill-row' },
                h('span', { class: 'tag tag-cyan', text: q.category || q.topic || '错题' }),
                h('span', { class: 'tag tag-pink', text: `累计错/漏 ${item.wrongCount || 1} 次` }),
                h('span', { class: `tag ${item.mastered ? 'tag-ok' : 'tag-gold'}`, text: item.mastered ? '已掌握' : '未掌握' }),
              ),
              h('h3', { text: q.stem || '' }),
              h('p', { class: 'wrong-reference', text: `标准答案：${item.reference || ''}` }),
              item.lastAnswer !== undefined ? h('p', { class: 'small-text muted', text: `上次作答：${formatAnswer(q, item.lastAnswer)}` }) : null,
              item.note ? h('p', { class: 'small-text', text: `解析：${item.note}` }) : null,
              item.source ? h('p', { class: 'source-line', text: `出处：${item.source}` }) : null,
            );
          }),
        )
      : h('div', {
          class: 'notice-banner',
          text: state.recordsFilter === 'unmastered'
            ? '目前没有未掌握的错题。可以先去挑战做题王，或去自习教室做独立复测！'
            : '这个筛选下暂无错题记录。',
        }),
  );

  root.replaceChildren(
    h(
      'div',
      { class: 'shell stack-lg' },
      h(
        'div',
        { class: 'page-top' },
        h('div', {}, h('p', { class: 'eyebrow', text: '战绩 · 错题 · 成长' }), h('h1', { text: '战绩图鉴' }), h('p', { text: `玩家 ${p.nickname || '小舟'} · 只记录本机对战与自习成长，不伪造线上排行榜。` })),
        h(
          'div',
          { class: 'btn-row' },
          h('a', { href: '#battle', class: 'btn btn-ghost', text: '去对战舞台' }),
          h('a', { href: '#home', class: 'btn btn-primary', text: '回大厅挑战' }),
        ),
      ),
      statsPanel,
      h(
        'div',
        { class: 'grid-2' },
        h(
          'section',
          { class: 'panel stack' },
          h('div', { class: 'panel-head' }, h('div', {}, h('h2', { text: 'Elo 积分曲线' }), h('p', { text: `当前 ${p.rating || 1200} 分 · ${p.rankTitle || '自习起步'} · 已计排位 ${p.ratedGames || 0} 场` }))),
          buildEloChart(),
        ),
        h(
          'section',
          { class: 'panel stack' },
          h('div', { class: 'panel-head' }, h('div', {}, h('h2', { text: '今日 3 个小目标' }), h('p', { text: '跨自习与对战累计，本地零点刷新。' }))),
          dailyTasksList(),
        ),
      ),
      badgesPanel,
      wrongPanel,
    ),
  );
}

function renderSettings() {
  const root = $('#route-settings');
  if (!root) return;
  const p = state.profile || {};
  const story = p.story || {};
  const prefs = state.prefs;

  const aiPanel = h(
    'form',
    { class: 'panel stack', id: 'ai-form', novalidate: true },
    h(
      'div',
      { class: 'panel-head' },
      h('div', {},
        h('p', { class: 'eyebrow', text: 'OpenAI 兼容接口' }),
        h('h2', { text: 'AI 做题王设置' }),
        h('p', { text: '请求由本机后端代理发出。API Key 只存在本页内存；默认拒绝私网地址和重定向。' })),
    ),
    h(
      'div',
      { class: 'preset-row', role: 'group', 'aria-label': '接口预设' },
      Object.entries(AI_PRESETS).map(([id, preset]) => h('button', { type: 'button', 'data-action': 'preset-ai', 'data-preset': id, text: preset.label })),
    ),
    h(
      'div',
      { class: 'field' },
      h('label', { for: 'ai-base-url', text: '接口地址 baseUrl' }),
      h('input', {
        id: 'ai-base-url',
        name: 'baseUrl',
        type: 'text',
        required: true,
        autocomplete: 'off',
        value: state.aiConfig.baseUrl,
        placeholder: 'https://api.openai.com/v1 或本机 http://127.0.0.1:11434/v1',
      }),
      h('small', { text: '支持填到 /v1 或完整 /chat/completions 地址；禁止 URL 内嵌账号密码。' }),
    ),
    h(
      'div',
      { class: 'field' },
      h('label', { for: 'ai-model', text: '模型名称 model' }),
      h('input', { id: 'ai-model', name: 'model', type: 'text', required: true, autocomplete: 'off', value: state.aiConfig.model, placeholder: '例如 gpt-4o-mini / deepseek-chat' }),
    ),
    h(
      'div',
      { class: 'field' },
      h('label', { for: 'ai-api-key', text: 'API Key（不写入 localStorage / SQLite / 存档）' }),
      h(
        'div',
        { class: 'key-input-row' },
        h('input', {
          id: 'ai-api-key',
          name: 'apiKey',
          type: 'password',
          autocomplete: 'off',
          spellcheck: 'false',
          value: state.apiKey || '',
          placeholder: '粘贴你的 Key；本地免密模型可留空',
        }),
        h('button', { type: 'button', id: 'toggle-key-btn', class: 'btn btn-ghost', 'data-action': 'toggle-key-visibility', 'aria-pressed': 'false', text: '显示 Key' }),
      ),
      h(
        'div',
        { class: 'btn-row' },
        h('label', { class: 'check-row' },
          h('input', { type: 'checkbox', id: 'ai-remember-key', checked: state.rememberKey }),
          h('span', { text: '本次会话记住（仅 sessionStorage）' })),
        h('button', { type: 'button', class: 'btn btn-small btn-ghost', 'data-action': 'clear-api-key', text: '立即清除 Key' }),
      ),
    ),
    h(
      'label',
      { class: 'check-row' },
      h('input', { type: 'checkbox', id: 'ai-allow-local', checked: Boolean(state.aiConfig.allowLocal) }),
      h('span', { text: '允许本机/内网模型（allowLocal）——用于 Ollama、局域网服务或本机测试接口；云元数据地址永久拦截。' }),
    ),
    h(
      'div',
      { class: 'field' },
      h('label', { for: 'ai-timeout', text: '单次请求超时（3～20 秒）' }),
      h('input', { id: 'ai-timeout', name: 'timeoutSec', type: 'number', min: '3', max: '20', step: '1', value: String(state.aiConfig.timeoutSec || 12) }),
    ),
    h(
      'div',
      { class: 'btn-row' },
      h('button', { type: 'button', id: 'ai-test-btn', class: 'btn btn-primary', 'data-action': 'ai-test', text: '测试连接' }),
      h('button', { type: 'submit', class: 'btn btn-ghost', text: '保存接口参数（不含 Key）' }),
    ),
    h('div', {
      id: 'ai-test-result',
      class: 'ai-test-result',
      'aria-live': 'polite',
      text: state.aiTestResult || '尚未测试连接。未配置或失败时，AI 模式会自动回退基准替身并明示题数。',
    }),
  );

  const prefsPanel = h(
    'section',
    { class: 'panel stack', 'aria-labelledby': 'prefs-heading' },
    h('h2', { id: 'prefs-heading', text: '外观、音效与剧情偏好' }),
    h('label', { class: 'check-row' },
      h('input', { type: 'checkbox', 'data-pref': 'instantSubmit', checked: Boolean(prefs.instantSubmit) }),
      h('span', { text: '单选点选后立即提交（instantSubmit）' })),
    h('label', { class: 'check-row' },
      h('input', { type: 'checkbox', 'data-pref': 'sound', checked: Boolean(prefs.sound) }),
      h('span', { text: '启用合成音效（Web Audio 实时合成，不使用原视频音轨）' })),
    h('div', { class: 'field' },
      h('label', { for: 'pref-volume', text: `音量大小（当前 ${Math.round(prefs.volume * 100)}%）` }),
      h('input', { id: 'pref-volume', type: 'range', min: '0', max: '1', step: '0.05', value: String(prefs.volume), 'data-pref': 'volume' })),
    h('label', { class: 'check-row' },
      h('input', { type: 'checkbox', 'data-pref': 'reducedMotion', checked: Boolean(prefs.reducedMotion) }),
      h('span', { text: '减弱动效（关闭受击抖动、弹性动画）' })),
    h('label', { class: 'check-row' },
      h('input', { type: 'checkbox', 'data-pref': 'highContrast', checked: Boolean(prefs.highContrast) }),
      h('span', { text: '高对比模式（纯黑底白字高亮描边）' })),
    h('hr', { class: 'panel-divider' }),
    h(
      'div',
      { class: 'field' },
      h('label', { for: 'nickname-input', text: '玩家昵称（1～16 字，默认小舟）' }),
      h('div', { class: 'key-input-row' },
        h('input', { id: 'nickname-input', type: 'text', maxlength: '16', value: p.nickname || '小舟' }),
        h('button', { type: 'button', class: 'btn btn-ghost', 'data-action': 'save-nickname', text: '保存昵称' })),
    ),
    h('label', { class: 'check-row' },
      h('input', { type: 'checkbox', 'data-story-flag': 'unlockAll', checked: Boolean(story.unlockAll) }),
      h('span', { text: '解锁全部剧情章节（评审/重温一键解锁）' })),
    h('label', { class: 'check-row' },
      h('input', { type: 'checkbox', 'data-story-flag': 'skipDialogue', checked: Boolean(story.skipDialogue) }),
      h('span', { text: '跳过战前对白直接开战' })),
    h('p', { class: 'small-text muted', text: '外观与音效偏好立即生效并保存到本机浏览器；同时尝试同步到独立游戏档案。' }),
  );

  const syncPanel = h(
    'section',
    { class: 'panel stack' },
    h('h2', { text: state.legacyAvailable ? '只读同步原小助手' : '试卷与知识导入' }),
    h('p', { class: 'small-text', text: state.legacyAvailable ? '把本机原《考前复习突击小助手》的试卷、历史作答和对应讲解卡复制到游戏独立数据库。通过临时目录复制 .db/.wal/.shm 后只读查询，绝不修改源文件，重复点击不重复建卷。' : '默认不读取原助手个人库或上级工作区 Wiki。在自习教室导入文本、Word 或 JSON 试卷后，即可加入自习与对战范围。' }),
    h('p', { class: 'tag tag-cyan', text: state.legacyLabel || (state.legacyAvailable ? '检测到原助手个人库' : '暂未检测到原助手个人库') }),
    h('div', { class: 'btn-row' },
      state.legacyAvailable ? h('button', { type: 'button', id: 'legacy-import-btn', class: 'btn btn-primary', 'data-action': 'legacy-import', text: '只读同步原助手试卷' }) : null,
      h('a', { href: '#study', class: 'btn btn-ghost', text: '打开自习教室导入新卷' })),
    state.legacyAvailable ? h('div', {
      id: 'legacy-import-result',
      class: 'ai-test-result',
      'aria-live': 'polite',
      text: state.legacyImportText || '尚未执行同步。同步完成后可回大厅在「我的自习试卷」中勾选挑战。',
    }) : null,
  );

  const savePanel = h(
    'section',
    { class: 'panel stack' },
    h('h2', { text: '存档导入导出与题目报错' }),
    h('p', { class: 'small-text', text: '导出包含昵称、积分、错题本、剧情与偏好，绝不含 API Key。导入会先展示预览，确认后才写入；合并模式保留本机积分。' }),
    h('div', { class: 'btn-row' },
      h('button', { type: 'button', id: 'export-save-btn', class: 'btn btn-primary', 'data-action': 'export-save', text: '导出存档 JSON' }),
      h('button', { type: 'button', id: 'choose-import-btn', class: 'btn btn-ghost', 'data-action': 'choose-import-file', text: '导入存档…' }),
      h('button', { type: 'button', id: 'export-reports-btn', class: 'btn btn-ghost', 'data-action': 'export-reports', text: '导出题目报错 JSON' })),
    h('input', { type: 'file', id: 'import-file-input', accept: '.json,application/json', class: 'sr-only', 'aria-label': '选择要导入的存档 JSON 文件' }),
    h('div', {
      id: 'import-status',
      class: 'small-text muted',
      'aria-live': 'polite',
      text: state.importStatusText || '尚未选择导入文件。',
    }),
  );

  const assetsPanel = h(
    'section',
    { class: 'panel stack', id: 'assets-info-panel' },
    h(
      'div',
      { class: 'panel-head' },
      h('div', {}, h('h2', { text: '素材说明 / 关于' }), h('p', { text: '人物与场景均为原创 AI 水墨插画（v1.1.0 起不再使用任何参考视频截图），附开源授权边界与玩法参考说明。' })),
      h('button', { type: 'button', class: 'btn btn-gold', 'data-action': 'open-assets', text: '打开素材说明弹窗' }),
    ),
    h('details', { class: 'disclosure', id: 'asset-inline-details' },
      h('summary', { text: '展开 / 收起完整素材说明原文' }),
      h('div', { class: 'asset-notice-body', text: ASSETS_NOTICE_TEXT })),
  );

  root.replaceChildren(
    h(
      'div',
      { class: 'shell stack-lg' },
      h(
        'div',
        { class: 'page-top' },
        h('div', {}, h('p', { class: 'eyebrow', text: '本机配置 · 隐私优先' }), h('h1', { text: '设置' }), h('p', { text: 'AI 密钥与题库存档分离，绝不外传。' })),
        h('div', { class: 'btn-row' },
          h('button', { type: 'button', class: 'btn btn-ghost', 'data-action': 'open-rules', text: '玩法规则' }),
          h('button', { type: 'button', class: 'btn btn-ghost', 'data-action': 'open-assets', text: '素材说明' })),
      ),
      h('div', { class: 'settings-grid' }, aiPanel, prefsPanel, syncPanel, savePanel),
      assetsPanel,
    ),
  );
  const keyInput = $('#ai-api-key');
  if (keyInput) keyInput.value = state.apiKey || '';
}

// Domain modals
function openRulesModal() {
  const closeBtn = h('button', { type: 'button', class: 'btn btn-primary', 'data-modal-close': 'true', text: '知道了' });
  openModal({
    title: '玩法规则 · 五题定胜负',
    wide: true,
    body: h(
      'div',
      { class: 'stack' },
      h('section', {},
        h('h3', { text: '基本循环' }),
        h('p', { text: '每题你作答的同时，做题王也在按自己的节奏落笔。双方都写完后由本机标准答案判分：答对破防、答错受压迫。心态 HP 一方归零或题组结束即分出胜负。' })),
      h('section', {},
        h('h3', { text: '三种做题王（判分都只看标准答案）' }),
        h('ul', {},
          h('li', { text: '标准答案化身：严格全对，按公开基准系数落笔，离线可玩。' }),
          h('li', { text: 'AI 做题王：开局把你的 OpenAI 兼容 API 批量作答结果拿到本地判分；超时/报错/非法答案自动回退基准替身并明示题数。' }),
          h('li', { text: '过去的我：同题复现你过去在自习或对战中的答案与用时，其余按历史中位速度与正确率推演。样本不足 3 条时不计排位。' }))),
      h('section', {},
        h('h3', { text: '交锋矩阵（唯一事实来源在服务端）' }),
        h('table', { class: 'rules-table' },
          h('thead', {}, h('tr', {}, h('th', { text: '你的表现' }), h('th', { text: '结果类型' }), h('th', { text: '效果要点' }))),
          h('tbody', {},
            h('tr', {}, h('td', { text: '满分、未辅助、标准限时且不快于对手' }), h('td', { text: '先手破防 fast_win' }), h('td', { text: '大额破防（20 + 连击 + 速度奖励），不掉血，灵感 +1' })),
            h('tr', {}, h('td', { text: '满分但慢于对手 / 宽松限时' }), h('td', { text: '后手同解 slow_win' }), h('td', { text: '基础破防 14；非辅助慢于对手会受到少量压迫' })),
            h('tr', {}, h('td', { text: '满分但用了技能提示' }), h('td', { text: '辅助得分 assisted_win' }), h('td', { text: '辅助破防 12，连击保持' })),
            h('tr', {}, h('td', { text: '多选漏选（部分分）' }), h('td', { text: '部分破防 partial' }), h('td', { text: '按比例造成小额伤害，连击归零' })),
            h('tr', {}, h('td', { text: '0 分或超时' }), h('td', { text: '答错 / 超时 / 双双失误' }), h('td', { text: '扣除心态 HP，超时伤害更高；若对手也没答对伤害减半' })),
            h('tr', {}, h('td', { text: '触发人工复核（score 为空）' }), h('td', { text: '复核平局 ungraded' }), h('td', { text: '双方伤害均为 0，不进入错题样本' }))))),
      h('section', {},
        h('h3', { text: '胜负与排位积分' }),
        h('p', { text: 'KO 优先：对方 HP=0 且你存活则胜，双方都 0 为平局。题组耗尽仍存活时，比较四舍五入到 6 位小数的剩余 HP 比例，完全相等为平局。结果页只读服务端 result。' }),
        h('p', { class: 'small-text muted', text: '排位条件：标准限时、剧情/自由模式、至少 5 题、题目均可客观判分、做题王非样本不足的影子。宽松限时、无压练习、错题复仇不计排位。' })),
      h('section', {},
        h('h3', { text: '三技能与时间保护' }),
        h('ul', {},
          h('li', { text: '1 · 排除/提示（1 灵感）：排除错项或给线索，选项位置固定不移位；本题记为辅助作答。' }),
          h('li', { text: '2 · 时间回溯（1 灵感）：已用时间最多回退 6 秒，每题一次。' }),
          h('li', { text: '3 · 心流爆发（3 灵感）：做题王参考落笔时间放宽 30%，你的破防伤害提升 25%，仅当前题有效。' }),
          h('li', { text: '切后台、刷新、离开对战页或心跳中断（>8 秒）都会自动保护性暂停并冻结剩余时间；回来后由你点击「继续作答」才恢复计时。' }))),
      h('section', {},
        h('h3', { text: '键盘操作' }),
        h('p', { text: 'A–J 选择对应选项（多选切换，判断题 A=第一项、B=第二项）；1 / 2 / 3 释放技能；Enter 提交答案或在反馈页进入下一题；Esc 或 P 打开暂停。输入框聚焦时数字字母正常输入。' })),
    ),
    footer: [closeBtn],
  });
}

function openAssetsModal() {
  const entry = openModal({
    title: '素材说明 / 关于本作',
    wide: true,
    body: h('div', { class: 'asset-notice-body', id: 'assets-modal-text', text: ASSETS_NOTICE_TEXT }),
    footer: [h('button', { type: 'button', class: 'btn btn-primary', 'data-modal-close': 'true', text: '关闭素材说明' })],
  });
  entry.section.id = 'assets-dialog';
  return entry;
}

function openStoryDialogueModal(chapter, onDone) {
  const lines = chapter.intro || [];
  let index = 0;
  const inner = h('div', { class: 'stack' });
  let entry = null;

  const startFn = () => {
    closeModal(entry, 'start');
    onDone();
  };

  const nextBtn = h('button', { type: 'button', id: 'story-next-btn', class: 'btn btn-primary btn-large', text: '下一句' });
  const prevBtn = h('button', { type: 'button', id: 'story-prev-btn', class: 'btn btn-ghost', text: '上一句' });
  const skipBtn = h('button', { type: 'button', id: 'story-skip-btn', class: 'btn btn-ghost', text: '跳过对话' });

  const renderLine = () => {
    const line = lines[index] || { side: 'narrator', speaker: '旁白', text: '' };
    const side = line.side === 'girl' || line.side === 'boss' ? line.side : 'narrator';
    const speaker = line.speaker || (side === 'girl' ? '小舟' : side === 'boss' ? '做题王' : '旁白');
    const imgSrc = side === 'girl'
      ? 'assets/characters/hero-neutral.webp'
      : side === 'boss'
        ? 'assets/characters/boss-neutral.webp'
        : 'assets/bg/classroom-fireworks.webp';
    const posClass = side === 'girl' ? 'portrait-hero' : side === 'boss' ? 'portrait-boss-neutral' : 'portrait-boss';
    const wrapClass = side === 'boss' ? 'portrait-boss-wrap' : side === 'girl' ? 'portrait-hero-wrap' : 'portrait-boss-wrap';
    prevBtn.disabled = index === 0;
    nextBtn.textContent = index >= lines.length - 1 ? '展开战书 · 开始挑战' : '下一句';
    inner.replaceChildren(
      h('div', { class: 'pill-row' },
        h('span', { class: 'tag tag-gold', text: `第 ${chapter.index || 1} 章 · ${chapter.title || ''}` }),
        h('span', { class: 'tag tag-cyan', id: 'story-line-counter', text: `第 ${index + 1} / ${lines.length} 句` })),
      h('div', { class: 'dialogue-box' },
        portraitCard(imgSrc, side === 'narrator' ? '烟花教室场景' : speaker, posClass, wrapClass),
        h('div', {},
          h('strong', { class: `tag ${side === 'girl' ? 'tag-pink' : 'tag-cyan'}`, text: speaker }),
          h('p', { class: 'story-line-text', id: 'story-line-text', text: line.text || '' }))),
      h('p', { class: 'small-text muted', text: `本章对手 ${chapter.boss?.name || '做题王'} · ${chapter.count || 5} 题 · ${DIFFICULTY_LABELS[chapter.difficulty] || ''}难度` }),
    );
  };

  nextBtn.addEventListener('click', () => {
    if (index < lines.length - 1) {
      index += 1;
      renderLine();
      nextBtn.focus({ preventScroll: true });
    } else {
      startFn();
    }
  });
  prevBtn.addEventListener('click', () => {
    if (index > 0) {
      index -= 1;
      renderLine();
      nextBtn.focus({ preventScroll: true });
    }
  });
  skipBtn.addEventListener('click', startFn);

  entry = openModal({
    title: `战前对白 · ${chapter.title || chapter.id}`,
    kind: 'story-intro',
    wide: true,
    body: inner,
    footer: [skipBtn, prevBtn, nextBtn],
    initialSelector: '#story-next-btn',
    onClose: (reason) => {
      if (reason === 'escape' || reason === 'backdrop' || reason === 'route') {
        // Cancelled before launching: stay in hall, no battle started.
      }
    },
  });
  renderLine();
  return entry;
}

function openConflictModal(battleId, retryFn) {
  let entry = null;
  const continueBtn = h('button', { type: 'button', class: 'btn btn-primary', id: 'continue-conflict-btn', text: '继续上次对战' });
  const retryBtn = h('button', { type: 'button', class: 'btn btn-danger', id: 'concede-retry-btn', text: '结束撤退后重开' });
  const cancelBtn = h('button', { type: 'button', class: 'btn btn-ghost', 'data-modal-close': 'true', text: '先不开始' });

  continueBtn.addEventListener('click', async () => {
    continueBtn.disabled = true;
    try {
      const out = await api('duel_load', { id: battleId });
      closeAllModals('route');
      state.battle = out.battle || null;
      state.activeBattle = out.battle && out.battle.phase !== 'finished' ? out.battle : null;
      if (out.battle) {
        state.battleRevisions[out.battle.id] = Number(out.battle.revision || 1);
        updateClockFrom(out.battle.serverNowMs);
        syncRoundLocal(out.battle, true);
      }
      if (out.profile) applyProfile(out.profile);
      if (location.hash !== '#battle') location.hash = '#battle';
      syncRouteView({ force: true });
    } catch (error) {
      showToast(error.message, 'error');
      continueBtn.disabled = false;
    }
  });

  retryBtn.addEventListener('click', async () => {
    retryBtn.disabled = true;
    continueBtn.disabled = true;
    try {
      const loaded = await api('duel_load', { id: battleId });
      if (loaded.battle && loaded.battle.phase !== 'finished') {
        await api('duel_concede', { id: battleId, rev: loaded.battle.revision, key: newKey() });
      }
      await refreshBootstrap({ silent: true, render: false });
      closeModal(entry, 'retry');
      if (retryFn) await retryFn();
    } catch (error) {
      showToast(error.message, 'error');
      retryBtn.disabled = false;
      continueBtn.disabled = false;
    }
  });

  entry = openModal({
    title: '上一场对战尚未结束',
    body: h('div', { class: 'stack' },
      h('p', { text: '检测到本机还有一场未完成的对战。你可以回到那场继续作答，或先结束撤退再开始新一局（若原局为排位，撤退会按负场结算）。' }),
      h('p', { class: 'small-text muted', text: `进行中对局编号：${battleId}` })),
    footer: [cancelBtn, retryBtn, continueBtn],
    initialSelector: '#continue-conflict-btn',
  });
  return entry;
}

async function concedeBattleById(battleId) {
  if (!battleId) return;
  try {
    const loaded = await api('duel_load', { id: battleId });
    if (!loaded.battle || loaded.battle.phase === 'finished') {
      await refreshBootstrap();
      return;
    }
    const ok = await confirmDialog({
      title: '结束进行中的对战？',
      message: loaded.battle.rated ? '该场为排位局，结束将按负场结算积分。' : '该场为练习局，结束后可立即开始新一局。',
      confirmText: '结束该场',
      danger: true,
    });
    if (!ok) return;
    await api('duel_concede', { id: battleId, rev: loaded.battle.revision, key: newKey() });
    await refreshBootstrap({ silent: true, render: false });
    if (state.route === 'home') renderHome();
    showToast('已结束上一场对战，可以开新局了', 'ok');
  } catch (error) {
    showToast(error.message, 'error');
  }
}

function openReportModal(question, battleId) {
  if (!question || !question.uid) {
    showToast('找不到当前题目标识，暂时无法报错', 'error');
    return;
  }
  const select = h('select', { id: 'report-category' }, REPORT_CATEGORIES.map((c) => h('option', { value: c, text: c })));
  const detail = h('textarea', { id: 'report-detail', rows: 4, maxlength: 500, placeholder: '例如：选项 B 与来源文号表述不一致，或题干时间限定有歧义（可留空，最多 500 字）' });
  const errorBox = h('div', { class: 'form-error', id: 'report-error', role: 'alert' });
  let entry = null;
  const submitBtn = h('button', { type: 'button', id: 'report-submit-btn', class: 'btn btn-primary', text: '提交报错' });
  submitBtn.addEventListener('click', async () => {
    submitBtn.disabled = true;
    submitBtn.textContent = '正在记录…';
    errorBox.textContent = '';
    try {
      const fields = { uid: question.uid, category: select.value, detail: detail.value.slice(0, 500) };
      if (battleId) fields.battleId = battleId;
      const out = await api('duel_report', fields);
      closeModal(entry, 'done');
      showToast(`题目报错已记录（编号 #${out.id ?? ''}），可在「设置 → 导出题目报错」下载给开发团队`, 'ok', 5200);
    } catch (error) {
      errorBox.textContent = error.message;
      submitBtn.disabled = false;
      submitBtn.textContent = '提交报错';
    }
  });
  entry = openModal({
    title: '题目报错反馈',
    body: h('div', { class: 'stack' },
      h('div', { class: 'note-block', text: question.stem || '当前题目' }),
      h('label', { class: 'field', text: '报错类型（必选）' }, select),
      h('label', { class: 'field', text: '补充说明（可选，≤500 字）' }, detail),
      errorBox),
    footer: [h('button', { type: 'button', class: 'btn btn-ghost', 'data-modal-close': 'true', text: '取消' }), submitBtn],
    initialSelector: '#report-category',
  });
  return entry;
}

async function handleImportFile(file) {
  if (!file) return;
  let payload;
  try {
    payload = JSON.parse(await file.text());
  } catch {
    setStatusText('importStatusText', '#import-status', `导入失败：${file.name} 不是有效的 JSON 文件`);
    showToast('存档文件不是有效的 JSON', 'error');
    return;
  }
  if (!payload || payload.app !== 'exam-duel' || Number(payload.version) !== 1 || !payload.profile || typeof payload.profile !== 'object') {
    const msg = '存档格式校验未通过：需要 app 为 exam-duel、version 为 1 且包含 profile';
    setStatusText('importStatusText', '#import-status', `导入未执行：${msg}`);
    showToast(msg, 'error', 5200);
    return;
  }
  setStatusText('importStatusText', '#import-status', `已读取 ${file.name}，请在弹窗中预览并确认导入方式。`);
  openImportPreviewModal(payload, file.name);
}

function openImportPreviewModal(payload, filename) {
  const p = payload.profile || {};
  const stats = p.stats || {};
  const wrongCount = p.wrongBook && typeof p.wrongBook === 'object' ? Object.keys(p.wrongBook).length : 0;
  const badgeCount = Array.isArray(p.badges)
    ? p.badges.length
    : p.badges && typeof p.badges === 'object'
      ? Object.keys(p.badges).length
      : 0;
  const mergeRadio = h('input', { type: 'radio', name: 'import-mode', value: 'merge', checked: true });
  const replaceRadio = h('input', { type: 'radio', name: 'import-mode', value: 'replace' });
  const confirmCheck = h('input', { type: 'checkbox', id: 'import-confirm-check' });
  const confirmBtn = h('button', { type: 'button', id: 'import-confirm-btn', class: 'btn btn-primary', disabled: true, text: '确认导入存档' });
  const errBox = h('div', { class: 'form-error', role: 'alert' });
  let entry = null;

  confirmCheck.addEventListener('change', () => {
    confirmBtn.disabled = !confirmCheck.checked;
  });
  confirmBtn.addEventListener('click', async () => {
    if (!confirmCheck.checked) return;
    confirmBtn.disabled = true;
    errBox.textContent = '';
    const mode = replaceRadio.checked ? 'replace' : 'merge';
    try {
      const out = await api('duel_import', {
        payload,
        mode,
        rev: state.profile?.revision || 1,
        key: newKey(),
        confirm: true,
      });
      if (out.profile) {
        applyProfile(out.profile, { applyServerPrefs: mode === 'replace' });
        if (mode === 'replace' && out.profile.preferences) {
          state.prefs = cleanPrefs(out.profile.preferences);
          saveLocalPrefs();
          applyPreferencesToDom();
        }
      }
      await refreshBootstrap({ silent: true, render: false });
      closeModal(entry, 'done');
      renderCurrentRoute();
      setStatusText('importStatusText', '#import-status', `已导入 ${filename}（${mode === 'merge' ? '合并' : '替换'}模式）`);
      showToast(`存档导入成功（${mode === 'merge' ? '合并' : '替换'}）`, 'ok');
    } catch (error) {
      if (error.status === 409) {
        await refreshBootstrap({ silent: true, render: false });
        errBox.textContent = '档案已在其它页面更新，请关闭此弹窗后重新选择文件确认。';
      } else {
        errBox.textContent = error.message;
      }
      confirmBtn.disabled = !confirmCheck.checked;
    }
  });

  entry = openModal({
    title: '存档导入预览与确认',
    body: h('div', { class: 'stack' },
      h('p', { text: `文件：${filename}` }),
      h('div', { class: 'note-block' },
        h('p', { text: `存档昵称：${p.nickname || '小舟'} · 存档积分：${p.rating ?? '默认'} · 存档已玩场次：${stats.played || 0}` }),
        h('p', { text: `错题条目：${wrongCount} · 徽章：${badgeCount} · 历史场次记录：${Array.isArray(p.runs) ? p.runs.length : 0}` })),
      h('label', { class: 'check-row' }, mergeRadio, h('span', { text: '合并导入（推荐）：合并错题、徽章、剧情解锁与统计数据，保留本机当前积分。' })),
      h('label', { class: 'check-row' }, replaceRadio, h('span', { text: '完全替换：用存档覆盖本机档案（服务端档案版本号仍会递增防冲突）。' })),
      h('label', { class: 'check-row' }, confirmCheck, h('strong', { text: '我已核对预览内容，确认导入（confirm）' })),
      errBox),
    footer: [h('button', { type: 'button', class: 'btn btn-ghost', 'data-modal-close': 'true', text: '取消导入' }), confirmBtn],
    initialSelector: 'input[name="import-mode"]',
  });
  return entry;
}

function openEndingModal() {
  const ch5 = state.chapters.find((c) => c.id === 'ch5');
  const lines = ch5?.winLines || [];
  openModal({
    title: '真结局 · 超越标准答案的人',
    wide: true,
    body: h('div', { class: 'stack' },
      h('p', { text: '烟花落进教室，照亮了试卷，也照亮了纸面之外的你们。标准答案仍是尺子，但握笔的人已经有了自己的光。' }),
      ...lines.map((line) => h('div', { class: 'dialogue-box' },
        portraitCard('assets/characters/hero-happy.webp', '小舟与烟花', 'portrait-hero', 'portrait-hero-wrap'),
        h('p', { text: line }))),
      state.profile?.story?.endingSeen
        ? h('span', { class: 'tag tag-gold', text: '结局已收藏 ✓' })
        : h('button', { type: 'button', class: 'btn btn-gold', 'data-action': 'mark-ending', text: '收藏真结局纪念' })),
    footer: [h('button', { type: 'button', class: 'btn btn-ghost', 'data-modal-close': 'true', text: '关闭' })],
  });
}

/* AI test */
async function runAiTest(buttonEl) {
  const cfg = getAiConfigForRequest();
  const btn = buttonEl || $('#ai-test-btn');
  if (btn) {
    btn.disabled = true;
    btn.textContent = '正在测试连接…';
  }
  const setText = (text) => {
    setStatusText('aiTestResult', '#ai-test-result', redactSecrets(text));
  };
  setText('正在连接 AI 接口并验证鉴权与模型响应（请求由本机后端代理发出）…');
  try {
    const out = await api('ai_test', { aiConfig: cfg }, { timeoutMs: (cfg.timeoutSec + 6) * 1000 });
    saveLocalAiPrefs();
    setText(`连接成功 ✓ · 模型 ${out.model || cfg.model} · 往返延迟 ${out.latencyMs ?? '?'} ms。Key 未写入本地存储或数据库。`);
    showToast('AI 接口连接测试通过', 'ok');
  } catch (error) {
    setText(`连接失败：${redactSecrets(error.message)}（请检查 baseUrl、模型名、Key，或本机模型是否勾选了 allowLocal）`);
    showToast('AI 接口测试未通过，详情见设置页提示', 'error');
  } finally {
    if (btn && btn.isConnected) {
      btn.disabled = false;
      btn.textContent = '测试连接';
    }
  }
}

/* Routing */
function routeFromHash() {
  const raw = String(location.hash || '').replace(/^#/, '').split('?')[0];
  return VALID_ROUTES.has(raw) ? raw : 'home';
}

async function ensureBattleDataOnRoute() {
  if (location.protocol === 'file:') return;
  if (state.activeBattle && (!state.battle || state.battle.id !== state.activeBattle.id || state.battle.phase === 'finished')) {
    const id = state.activeBattle.id;
    state.battle = state.activeBattle;
    syncRoundLocal(state.battle, true);
    renderBattle();
    await silentReloadBattle(id);
    if (state.route === 'battle') renderBattle({ preserveFocus: true });
    return;
  }
  if (state.battle && state.battle.phase !== 'finished') {
    renderBattle();
    await silentReloadBattle(state.battle.id);
    if (state.route === 'battle') renderBattle({ preserveFocus: true });
    return;
  }
  if (!state.battle) {
    renderBattle();
    await refreshBootstrap({ silent: true, render: false });
    if (state.activeBattle) {
      const id = state.activeBattle.id;
      await silentReloadBattle(id);
    }
    if (state.route === 'battle') renderBattle();
    return;
  }
  renderBattle();
}

function syncRouteView(options = {}) {
  if (location.protocol === 'file:') return;
  const target = routeFromHash();
  if (!location.hash) {
    try {
      history.replaceState(null, '', '#home');
    } catch {
      // Ignore history errors.
    }
  }
  const prev = state.route;
  const changed = prev !== target || Boolean(options.force);
  if (prev === 'battle' && target !== 'battle' && state.battle?.phase === 'question' && !state.battle?.paused) {
    pauseBattle('离开对战舞台自动暂停', true);
  }
  state.route = target;
  if (target === 'study') ensureStudyIframe();
  for (const view of $$('.route-view')) {
    view.hidden = view.dataset.route !== target;
  }
  for (const link of $$('#main-nav a[data-nav]')) {
    if (link.dataset.nav === target) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  if (prev !== target && modalStack.length) closeAllModals('route');

  if (target === 'battle') ensureBattleDataOnRoute();
  else {
    renderCurrentRoute({ preserveFocus: Boolean(options.preserveFocus) });
    if (changed && target !== 'study' && state.booted) {
      refreshBootstrap({ silent: true, render: true });
    }
  }

  updateBodyClasses();
  updateHeaderStatus();
  if (prev !== target || options.scrollTop) window.scrollTo({ top: 0, behavior: 'auto' });
  if (options.focus && prev !== target) {
    const activeSection = $(`.route-view[data-route="${target}"]`);
    const h1 = activeSection ? $('h1', activeSection) : null;
    if (h1) {
      if (!h1.hasAttribute('tabindex')) h1.setAttribute('tabindex', '-1');
      h1.focus({ preventScroll: true });
    }
  }
}

/* Copy share */
async function copyShareText() {
  const text = $('#share-text')?.value || state.battle?.result?.shareText || '';
  if (!text) {
    showToast('战报文案尚未生成');
    return;
  }
  let copied = false;
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      copied = true;
    }
  } catch {
    copied = false;
  }
  if (!copied) {
    try {
      const ta = $('#share-text');
      if (ta) {
        ta.focus();
        ta.select();
        copied = document.execCommand('copy');
      }
    } catch {
      copied = false;
    }
  }
  showToast(copied ? '战报已复制到剪贴板' : '战报文本已显示在文本框中，可手动复制', copied ? 'ok' : 'info');
}

/* Free config live DOM sync without stealing focus */
function updateFreeSummaryDom() {
  const f = state.freeForm;
  const projectSelected = Boolean(f.projectId);
  const projectSelect = $('#free-project');
  if (projectSelect) projectSelect.value = f.projectId || '';
  $$('.pack-checkbox').forEach((cb) => {
    cb.checked = f.packIds.includes(cb.value);
    cb.disabled = projectSelected;
    const card = cb.closest('.pack-card');
    if (card) {
      card.classList.toggle('is-checked', cb.checked && !projectSelected);
      card.classList.toggle('is-dimmed', projectSelected);
    }
  });
  const opponentText = $('#summary-opponent');
  if (opponentText) opponentText.textContent = OPPONENT_META[f.opponentMode]?.title || '标准答案化身';
  const scopeText = $('#summary-scope');
  if (scopeText) {
    scopeText.textContent = f.projectId
      ? state.projects.find((p) => p.id === f.projectId)?.name || '所选自习试卷'
      : f.packIds.length
        ? f.packIds.map((id) => state.packs.find((p) => p.id === id)?.title || id).join('、')
        : '尚未勾选内置题库';
  }
  const countText = $('#summary-count');
  if (countText) countText.textContent = `${f.count} 题 · ${ASSIST_SHORT[f.assist] || '标准限时'}`;
}

function updateCategoryOptionsDom() {
  const select = $('#free-category');
  if (!select) return;
  const f = state.freeForm;
  const source = f.projectId
    ? state.projects.find((p) => p.id === f.projectId)?.categories || []
    : state.packs.filter((p) => f.packIds.includes(p.id)).flatMap((p) => p.categories || []);
  const map = new Map();
  for (const item of source) {
    if (item?.name) map.set(item.name, (map.get(item.name) || 0) + (Number(item.count) || 0));
  }
  if (f.category && !map.has(f.category)) f.category = '';
  select.replaceChildren(
    h('option', { value: '', selected: !f.category, text: '全部类别' }),
    ...Array.from(map.entries()).map(([name, count]) => h('option', { value: name, selected: f.category === name, text: `${name}（${count}）` })),
  );
}

/* Global event delegation */
function bindGlobalEvents() {
  document.addEventListener('click', async (event) => {
    const modalClose = event.target.closest('[data-modal-close]');
    if (modalClose) {
      event.preventDefault();
      const card = modalClose.closest('.modal-card');
      const entry = modalStack.slice().reverse().find((e) => e.section === card) || modalStack[modalStack.length - 1];
      if (entry) closeModal(entry, 'button');
      return;
    }

    const link = event.target.closest('a[href^="#"]');
    if (link && !link.hasAttribute('download')) {
      const href = link.getAttribute('href') || '#home';
      const targetName = href.slice(1).split('?')[0];
      if (VALID_ROUTES.has(targetName)) {
        if (
          state.route === 'battle' &&
          targetName !== 'battle' &&
          state.battle?.phase === 'question' &&
          !state.battle.paused
        ) {
          event.preventDefault();
          link.setAttribute('aria-busy', 'true');
          await pauseBattle('离开对战舞台自动暂停');
          link.removeAttribute('aria-busy');
          if (location.hash !== `#${targetName}`) location.hash = targetName;
          else syncRouteView();
          return;
        }
        if (location.hash === href || (targetName === 'home' && !location.hash)) {
          event.preventDefault();
          syncRouteView({ force: false });
          return;
        }
      }
    }

    const btn = event.target.closest('[data-action]');
    if (!btn) return;
    const action = btn.dataset.action;

    switch (action) {
      case 'choose-option':
        chooseOption(btn.dataset.value);
        break;
      case 'submit-answer':
        performSubmit(false);
        break;
      case 'submit-blank':
        performSubmit(false, { allowBlank: true });
        break;
      case 'next-round':
        nextRound();
        break;
      case 'use-skill':
        useSkill(btn.dataset.skill);
        break;
      case 'pause-battle':
        openPauseModal();
        break;
      case 'resume-battle':
        resumeBattle();
        break;
      case 'confirm-concede':
        concedeBattle(false);
        break;
      case 'concede-active-by-id':
        concedeBattleById(btn.dataset.battleId);
        break;
      case 'open-rules':
        openRulesModal();
        break;
      case 'open-assets':
        openAssetsModal();
        break;
      case 'start-free':
        startFreeBattle();
        break;
      case 'start-story':
        startStoryChapter(btn.dataset.chapterId);
        break;
      case 'chapter-to-free': {
        const chapter = state.chapters.find((c) => c.id === btn.dataset.chapterId);
        if (!chapter) break;
        state.freeForm.packIds = Array.isArray(chapter.packIds) ? chapter.packIds.slice() : [];
        state.freeForm.projectId = '';
        state.freeForm.category = '';
        state.freeForm.difficulty = chapter.difficulty || 'normal';
        const y = window.scrollY;
        renderHome();
        window.scrollTo({ top: y, behavior: 'auto' });
        $('#free-config-section')?.scrollIntoView({ block: 'start', behavior: state.prefs.reducedMotion ? 'auto' : 'smooth' });
        showToast('已把本章题库范围载入自由配置，可调整题数或对手后开局', 'ok');
        break;
      }
      case 'select-opponent': {
        const id = btn.dataset.opponent;
        if (OPPONENT_META[id]) {
          state.freeForm.opponentMode = id;
          const y = window.scrollY;
          renderHome();
          window.scrollTo({ top: y, behavior: 'auto' });
          if (id === 'ai') showToast('已选 AI 做题王；请确认「设置」里已填接口地址、模型和 Key');
        }
        break;
      }
      case 'select-all-packs':
        state.freeForm.projectId = '';
        state.freeForm.packIds = state.packs.map((p) => p.id);
        updateFreeSummaryDom();
        updateCategoryOptionsDom();
        break;
      case 'preset-flow-packs':
        state.freeForm.projectId = '';
        state.freeForm.packIds = ['accounting_finance', 'speed_logic'];
        updateFreeSummaryDom();
        updateCategoryOptionsDom();
        break;
      case 'clear-packs':
        state.freeForm.packIds = [];
        updateFreeSummaryDom();
        updateCategoryOptionsDom();
        break;
      case 'study-pack':
        studyPackAction(btn.dataset.packId, btn);
        break;
      case 'sync-wrong-study':
        syncWrongStudyAction();
        break;
      case 'start-revenge':
        startRevenge();
        break;
      case 'rematch':
        rematchBattle();
        break;
      case 'copy-share':
        copyShareText();
        break;
      case 'ai-explain':
        requestAiExplain();
        break;
      case 'report-question':
        if (state.battle) openReportModal(state.battle.question, state.battle.id);
        break;
      case 'report-review': {
        const item = state.battle?.history?.[Number(btn.dataset.historyIndex)];
        if (item) {
          openReportModal({ ...(item.question || {}), uid: item.uid || item.question?.uid, stem: item.stem || item.question?.stem }, state.battle.id);
        }
        break;
      }
      case 'filter-wrong':
        state.recordsFilter = btn.dataset.filter || 'unmastered';
        renderRecords();
        break;
      case 'preset-ai': {
        const preset = AI_PRESETS[btn.dataset.preset];
        if (!preset) break;
        state.aiConfig.baseUrl = preset.baseUrl;
        state.aiConfig.model = preset.model;
        state.aiConfig.allowLocal = preset.allowLocal;
        if ($('#ai-base-url')) $('#ai-base-url').value = preset.baseUrl;
        if ($('#ai-model')) $('#ai-model').value = preset.model;
        if ($('#ai-allow-local')) $('#ai-allow-local').checked = preset.allowLocal;
        saveLocalAiPrefs();
        showToast(`已套用 ${preset.label} 预设（保留已输入的 Key）`, 'ok');
        break;
      }
      case 'toggle-key-visibility': {
        const input = $('#ai-api-key');
        if (!input) break;
        const show = input.type === 'password';
        input.type = show ? 'text' : 'password';
        btn.textContent = show ? '隐藏 Key' : '显示 Key';
        btn.setAttribute('aria-pressed', show ? 'true' : 'false');
        break;
      }
      case 'clear-api-key':
        state.apiKey = '';
        if ($('#ai-api-key')) $('#ai-api-key').value = '';
        safeSessionSet(SESSION_KEY_STORAGE, null);
        showToast('API Key 已从页面内存和会话存储清除', 'ok');
        break;
      case 'ai-test':
        runAiTest(btn);
        break;
      case 'legacy-import':
        legacyImportAction(btn);
        break;
      case 'export-save':
        exportSave();
        break;
      case 'export-reports':
        exportReports();
        break;
      case 'choose-import-file':
        $('#import-file-input')?.click();
        break;
      case 'save-nickname': {
        const name = String($('#nickname-input')?.value || '').trim();
        if (!name || name.length > 16 || /[\u0000-\u001f\u007f]/.test(name)) {
          showToast('昵称需为 1～16 个非控制字符', 'error');
          break;
        }
        try {
          const out = await api('duel_update_profile', { rev: state.profile?.revision || 1, key: newKey(), nickname: name });
          if (out.profile) applyProfile(out.profile);
          renderCurrentRoute({ preserveFocus: true });
          showToast('昵称已保存', 'ok');
        } catch (error) {
          if (error.status === 409) await refreshBootstrap({ silent: true });
          showToast(error.message, 'error');
        }
        break;
      }
      case 'mark-ending':
        closeAllModals('route');
        updateStoryFlag('endingSeen', true);
        break;
      case 'show-ending':
        openEndingModal();
        break;
      default:
        break;
    }
  });

  document.addEventListener('change', (event) => {
    const el = event.target;
    if (!el || !el.dataset) return;
    if (el.classList.contains('pack-checkbox')) {
      state.freeForm.packIds = $$('.pack-checkbox').filter((cb) => cb.checked).map((cb) => cb.value);
      updateFreeSummaryDom();
      updateCategoryOptionsDom();
      return;
    }
    if (el.id === 'free-project') {
      state.freeForm.projectId = el.value;
      state.freeForm.category = '';
      updateFreeSummaryDom();
      updateCategoryOptionsDom();
      return;
    }
    if (el.id === 'free-category') {
      state.freeForm.category = el.value;
      return;
    }
    if (el.id === 'free-count') {
      state.freeForm.count = Number(el.value) || 5;
      updateFreeSummaryDom();
      return;
    }
    if (el.id === 'free-assist') {
      state.freeForm.assist = el.value;
      updateFreeSummaryDom();
      return;
    }
    if (el.id === 'free-difficulty') {
      state.freeForm.difficulty = el.value;
      return;
    }
    if (el.id === 'free-opponent') {
      state.freeForm.opponentMode = el.value;
      const y = window.scrollY;
      renderHome();
      window.scrollTo({ top: y, behavior: 'auto' });
      $('#free-opponent')?.focus({ preventScroll: true });
      return;
    }
    if (el.id === 'free-allow-rubric') {
      state.freeForm.allowRubric = el.checked;
      return;
    }
    if (el.id === 'story-opponent') {
      state.storyForm.opponentMode = el.value;
      return;
    }
    if (el.id === 'story-assist') {
      state.storyForm.assist = el.value;
      return;
    }
    if (el.dataset.pref) {
      const key = el.dataset.pref;
      const value = el.type === 'checkbox' ? el.checked : Number(el.value);
      state.prefs[key] = key === 'volume' ? clamp(value, 0, 1) : Boolean(value);
      if (key !== 'volume') {
        $$(`[data-pref="${key}"]`).forEach((other) => {
          if (other !== el) other.checked = Boolean(value);
        });
      } else {
        const label = $('label[for="pref-volume"]');
        if (label) label.textContent = `音量大小（当前 ${Math.round(state.prefs.volume * 100)}%）`;
      }
      queuePreferenceSave();
      return;
    }
    if (el.dataset.storyFlag) {
      updateStoryFlag(el.dataset.storyFlag, el.checked);
      return;
    }
    if (['ai-remember-key', 'ai-allow-local', 'ai-timeout'].includes(el.id)) {
      syncAiFieldsFromDom();
    }
  });

  document.addEventListener('input', (event) => {
    const el = event.target;
    if (!el) return;
    if (el.id === 'battle-answer-input') {
      state.textAnswer = el.value;
      state.draftDirty = true;
      scheduleDraft(450);
      return;
    }
    if (el.id === 'ai-api-key') {
      state.apiKey = el.value;
      if (state.rememberKey) safeSessionSet(SESSION_KEY_STORAGE, state.apiKey || null);
      return;
    }
    if (['ai-base-url', 'ai-model', 'ai-timeout'].includes(el.id)) {
      syncAiFieldsFromDom();
    }
  });

  document.addEventListener('change', (event) => {
    if (event.target && event.target.id === 'import-file-input') {
      const file = event.target.files?.[0];
      handleImportFile(file).finally(() => {
        event.target.value = '';
      });
    }
  });

  document.addEventListener('submit', (event) => {
    const form = event.target;
    if (form && form.id === 'ai-form') {
      event.preventDefault();
      syncAiFieldsFromDom();
      saveLocalAiPrefs();
      showToast('AI 接口参数已保存到本机（Key 仍只留在内存）', 'ok');
    }
  });

  document.addEventListener('keydown', (event) => {
    if (modalStack.length) {
      const top = modalStack[modalStack.length - 1];
      if (event.key === 'Tab') {
        const items = focusableIn(top.section);
        if (!items.length) {
          event.preventDefault();
          top.section.focus?.();
          return;
        }
        const first = items[0];
        const last = items[items.length - 1];
        const active = document.activeElement;
        if (event.shiftKey && (active === first || !top.section.contains(active))) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && (active === last || !top.section.contains(active))) {
          event.preventDefault();
          first.focus();
        }
      } else if (event.key === 'Escape') {
        event.preventDefault();
        closeTopModal();
      }
      return;
    }

    if (event.repeat || event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return;
    if (location.protocol === 'file:') return;

    if (event.key === 'Escape') {
      if (state.route === 'battle' && state.battle?.phase === 'question') {
        event.preventDefault();
        openPauseModal();
      }
      return;
    }

    const target = event.target;
    const inEditable = Boolean(target && (target.matches?.('input, textarea, select') || target.isContentEditable));
    if (inEditable) {
      if (event.key === 'Enter' && target.id === 'battle-answer-input' && target.tagName === 'INPUT' && canInteract()) {
        event.preventDefault();
        performSubmit(false);
      }
      return;
    }

    if (state.route !== 'battle' || !state.battle) return;
    const b = state.battle;
    if (['1', '2', '3'].includes(event.key)) {
      event.preventDefault();
      const map = { 1: 'hint', 2: 'rewind', 3: 'flow' };
      useSkill(map[event.key]);
      return;
    }
    if (/^[a-jA-J]$/.test(event.key)) {
      if (b.phase === 'question' && canInteract()) {
        const value = normalizeKeyboardOption(b.question, event.key);
        if (value !== null) {
          event.preventDefault();
          chooseOption(value);
        }
      }
      return;
    }
    if (event.key === 'p' || event.key === 'P') {
      if (b.phase === 'question') {
        event.preventDefault();
        openPauseModal();
      }
      return;
    }
    if (event.key === 'Enter' || event.key === ' ') {
      if (target && target.closest && target.closest('button')) return;
      if (b.phase === 'question') {
        event.preventDefault();
        performSubmit(false);
      } else if (b.phase === 'feedback') {
        event.preventDefault();
        nextRound();
      }
    }
  });

  window.addEventListener('hashchange', () => {
    if (location.protocol === 'file:') return;
    syncRouteView({ focus: true });
  });

  document.addEventListener('visibilitychange', () => {
    if (document.hidden && state.battle?.phase === 'question' && !state.battle.paused) {
      pauseBattle('切后台自动暂停保护', true);
      return;
    }
    if (!document.hidden) recalibrateBattle();
  });

  window.addEventListener('pageshow', (event) => {
    if (event.persisted) recalibrateBattle();
  });

  window.addEventListener('pagehide', () => {
    clearTimeout(state.draftTimer);
    if (state.battle?.phase === 'question' && !state.battle.paused) {
      pauseBattle('页面离开保护', true);
    }
  });

  window.addEventListener('pointerdown', () => sound.unlock(), { passive: true });
  window.addEventListener('keydown', () => sound.unlock(), { capture: true });
}

/* file:// offline guide */
async function checkFileServer(manual = false) {
  const status = $('#file-status');
  if (status && manual) status.textContent = '正在尝试连接本机服务…';
  try {
    const res = await fetch(`${LOCAL_SERVER_ORIGIN}/health`, {
      credentials: 'omit',
      cache: 'no-store',
      redirect: 'error',
      signal: AbortSignal.timeout(2000),
    });
    if (res.ok) {
      const data = await res.json();
      if (data && data.service === 'ExamDuel') {
        if (status) status.textContent = '已连接到本机服务，正在跳转对战大厅…';
        if (state.fileCheckTimer) clearInterval(state.fileCheckTimer);
        location.replace(`${LOCAL_SERVER_ORIGIN}/#home`);
        return;
      }
    }
  } catch {
    // Server not started yet.
  }
  if (status) {
    status.textContent = '暂未检测到本机服务。请确认已双击「启动游戏.cmd」，然后点击「重新连接」（页面每 2.5 秒也会自动检测）。';
  }
}

function initFileMode() {
  $('#main-nav')?.setAttribute('hidden', '');
  $('.header-status')?.setAttribute('hidden', '');
  $('#app-footer')?.setAttribute('hidden', '');
  for (const view of $$('.route-view')) view.hidden = view.dataset.route !== 'home';
  const home = $('#route-home');
  home.replaceChildren(
    h(
      'div',
      { class: 'offline-wrap stack' },
      h('p', { class: 'eyebrow', text: '本机服务连接指引' }),
      h('h1', { text: '挑战做题王' }),
      h('p', { text: '你正在直接打开本地 HTML 文件（file://）。题库、判分与自习数据由本机 Python 服务提供，需要先启动它。' }),
      h('div', { class: 'notice-banner' },
        h('strong', { text: '请先双击游戏文件夹中的「启动游戏.cmd」' }),
        h('p', { text: '服务启动后，本页会自动跳转到对战大厅。若未自动跳转，请点击下方「重新连接」。' })),
      h('p', { id: 'file-status', role: 'status', 'aria-live': 'polite', text: '正在检测本机服务…' }),
      h('div', { class: 'btn-row' },
        h('button', { type: 'button', id: 'file-reconnect', class: 'btn btn-primary btn-large', text: '重新连接', onclick: () => checkFileServer(true) })),
      h('p', { class: 'small-text muted', text: `连接地址：${LOCAL_SERVER_ORIGIN}/#home（本页面绝不会连接原助手的 18766 端口）` }),
    ),
  );
  checkFileServer(false);
  state.fileCheckTimer = setInterval(() => checkFileServer(false), 2500);
}

async function initHttpMode() {
  applyPreferencesToDom();
  bindGlobalEvents();
  ensureStudyIframe();
  syncRouteView({ force: true });
  await refreshBootstrap();
  if (state.route === 'study') ensureStudyIframe();
  setInterval(() => {
    if (
      state.route === 'battle' &&
      state.battle?.phase === 'question' &&
      !state.battle.paused &&
      !state.pauseOptimistic &&
      !state.recalibrating &&
      !document.hidden
    ) {
      const sentAt = Date.now();
      const id = state.battle.id;
      api('duel_ping', { id }, { keepalive: true })
        .then((out) => {
          if (state.battle?.id !== id) return;
          state.pingFailures = 0;
          updateClockFrom(out?.serverNowMs);
          // 请求在途期间机器可能休眠或本地时钟被改过，回来后必须先向服务端校准。
          if (Date.now() - sentAt > 8000 || noteClockJump()) recalibrateBattle();
        })
        .catch(() => {
          if (state.battle?.id !== id) return;
          state.pingFailures += 1;
          // 连续两次心跳失败说明与服务失联，先拉一次战况让服务端执行中断保护。
          if (state.pingFailures >= 2) recalibrateBattle();
        });
    }
  }, 3000);
}

if (location.protocol === 'file:') initFileMode();
else initHttpMode();
