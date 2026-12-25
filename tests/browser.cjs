'use strict';
// 用本机 Chrome 和独立的临时题库验证真实页面。测试资料不依赖个人 Wiki。
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { execFileSync, spawn } = require('node:child_process');
const { once } = require('node:events');
const { test, before, after } = require('node:test');
const { chromium } = require('playwright-core');

const source = path.resolve(__dirname, '..');
const work = fs.mkdtempSync(path.join(os.tmpdir(), 'exam-browser-'));
const review = path.join(work, 'app');
// 内置知识库只建在游戏目录内（server.WIKI = ROOT/'wiki'），绝不依赖项目上一级的工作区。
const wiki = path.join(review, 'wiki', 'topics');
const executable =
  process.env.SPRINT_PYTHON ||
  path.join(process.env.LOCALAPPDATA, 'ExamSprint', 'venv', 'Scripts', 'python.exe');
let browser;
function copyTree(from, to) {
  fs.mkdirSync(to, { recursive: true });
  for (const entry of fs.readdirSync(from, { withFileTypes: true })) {
    const src = path.join(from, entry.name);
    const dst = path.join(to, entry.name);
    if (entry.isDirectory()) copyTree(src, dst);
    else if (entry.isFile()) fs.copyFileSync(src, dst);
  }
}
before(async () => {
  fs.mkdirSync(review, { recursive: true });
  for (const file of fs.readdirSync(source).filter((name) => name.endsWith('.py'))) {
    fs.copyFileSync(path.join(source, file), path.join(review, file));
  }
  copyTree(path.join(source, 'web'), path.join(review, 'web'));
  fs.mkdirSync(wiki, { recursive: true });
  fs.writeFileSync(
    path.join(wiki, '练习材料.md'),
    '这是用于演练的虚构制度，交接前，先完成复核。| 交接“确认”。'
  );
  fs.writeFileSync(path.join(wiki, '长文件名用于检验横向溢出'.repeat(6) + '.md'), '示例');
  browser = await chromium.launch({
    executablePath: process.env.SPRINT_CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
    headless: true,
  });
});
after(async () => {
  if (browser) await browser.close();
  if (
    path.dirname(work) === path.resolve(os.tmpdir()) &&
    path.basename(work).startsWith('exam-browser-')
  ) {
    fs.rmSync(work, { recursive: true, force: true, maxRetries: 3 });
  }
});

function check(name, scenario) {
  test(name, { timeout: 30000 }, async () => {
    const server = spawn(
      executable,
      ['-B', '-X', 'utf8', 'server.py', '--port', '0', '--db', path.join(work, name + '.db')],
      { cwd: review, windowsHide: true }
    );
    const closed = once(server, 'close');
    server.stderr.on('data', (data) => process.stderr.write(data));
    let context;
    try {
      const [output] = await Promise.race([
        once(server.stdout, 'data'),
        closed.then(() => {
          throw Error('本机服务已退出');
        }),
      ]);
      const base = output.toString().match(/http:\/\/[^ ]+/)[0];
      context = await browser.newContext({ viewport: { width: 1400, height: 930 } });
      const errors = [];
      context.on('request', (request) => {
        const url = request.url();
        if (!url.startsWith(base) && !url.startsWith(pathToFileURL(review + path.sep).href)) {
          errors.push('外部请求: ' + url);
        }
      });
      context.on('page', (page) => page.on('pageerror', (e) => errors.push(e.message)));
      const page = await context.newPage();
      page.setDefaultTimeout(5000);
      page.on('dialog', (dialog) => dialog.accept('10'));
      await page.goto(base + 'study.html');
      const click = async (label) => page.getByText(label, { exact: true }).first().click();
      const wait = async (value) =>
        page.getByText(value, { exact: false }).first().waitFor({ state: 'visible' });
      const heading = async (name) => page.getByRole('heading', { name, exact: true }).first().waitFor();
      const fit = async (key) => {
        const [scroll, width] = await page.evaluate(() => [
          document.documentElement.scrollWidth,
          window.innerWidth,
        ]);
        assert.ok(scroll <= width + 1, [key, scroll, width].join(' '));
      };
      await scenario({ page, click, wait, heading, fit, base });
      assert.deepEqual(errors, []);
    } finally {
      if (context) await context.close();
      server.kill();
      await closed;
    }
  });
}

check('双击网页后接回本机草稿，服务未开时可重试', async ({ page, click, wait, base, fit }) => {
  await click('立即开练');
  await page.locator('#choices label').last().click();
  await wait('草稿已保存');
  const folder = path.join(review, '启动页');
  fs.mkdirSync(folder);
  for (const entry of fs.readdirSync(path.join(review, 'web'), { withFileTypes: true })) {
    if (!entry.isFile() || !/\.(html|js|css)$/.test(entry.name)) continue;
    const file = entry.name;
    const sourceText = fs.readFileSync(path.join(review, 'web', file), 'utf8');
    fs.writeFileSync(path.join(folder, file), sourceText.replaceAll('http://127.0.0.1:18768/', base));
  }
  const file = pathToFileURL(path.join(folder, 'study.html')).href;
  await page.route(base + 'health', (route) => route.abort(), { times: 1 });
  await page.goto(file);
  await wait('重新连接');
  assert.equal(page.url(), file);
  await page.setViewportSize({ width: 320, height: 800 });
  await fit('启动说明');
  await click('重新连接');
  await page.waitForURL(base + 'study.html#practice');
  await wait('草稿已保存');
  assert.equal(await page.locator('#choices input:checked').count(), 1);
  await page.goto(file);
  await page.waitForURL(base + 'study.html#practice');
  await wait('草稿已保存');
});

check('新建 Wiki、跨库切换、全文出题和重启复用', async ({ page, click, wait, fit }) => {
  const materials = path.join(work, '中会电子档');
  fs.mkdirSync(materials);
  fs.writeFileSync(path.join(materials, '中级财管.md'), '单位边际贡献等于单价减去单位变动成本。');
  await click('导入我的试卷');
  await click('新建 Wiki');
  await page.locator('#wiki-name').fill('财管备考');
  await page.locator('#wiki-path').fill('"' + materials + '"');
  await click('创建或接入');
  await wait('已创建「财管备考」');
  assert.equal(await page.locator('#library-options option').first().innerText(), '财管备考');
  const select = page.locator('#wiki-library');
  const library = await select.inputValue();
  assert.notEqual(library, 'default');
  await page.reload();
  await page.locator('#wiki-directory').getByText('财务管理', { exact: true }).click();
  await page.locator('#wiki-directory').getByText('中级财管', { exact: true }).click();
  await page.waitForFunction(() => document.querySelector('#wiki-content')?.value.includes('单位边际贡献'));
  assert.equal(await select.inputValue(), library);
  await page.locator('#wiki-query').fill('变动成本');
  await click('搜索');
  await wait('找到 1 个页面');
  await page.locator('#wiki-content').evaluate((el) => {
    const pos = el.value.indexOf('单价');
    el.setSelectionRange(pos, pos + 2);
  });
  await click('加入选词填空');
  assert.match(await page.locator('#paper-text').inputValue(), /财管备考 · sources\/财务管理\/中级财管.md/);
  await select.selectOption('default');
  await page.locator('#wiki-query').fill('变动成本');
  await click('搜索');
  await wait('没有匹配的页面');
  assert.equal(await page.locator('#wiki-content').inputValue(), '');
  await click('新建 Wiki');
  await page.locator('#wiki-path').fill(materials);
  await click('创建或接入');
  await wait('已接入「财管备考」');
  assert.equal(await select.inputValue(), library);
  assert.equal(await select.locator('option').count(), 2, '自建库 + 游戏目录内置库');
  await page.setViewportSize({ width: 320, height: 800 });
  await fit('wiki-mobile');
});

check('右上角切换试卷与素材库，恢复草稿并隔离模考', async ({ page, click, wait, heading, fit }) => {
  const folder = path.join(work, '中会切换', 'wiki');
  fs.mkdirSync(path.join(folder, 'sources'), { recursive: true });
  fs.writeFileSync(path.join(folder, 'index.md'), '# 2026 中级会计\n## 五年真题\n[[sources/实务|中级会计实务]]');
  fs.writeFileSync(path.join(folder, 'sources', '实务.md'), '测试用材料中，单价减去单位变动成本。');
  const top = page.locator('header #projects');
  await top.waitFor();
  await page.evaluate(() => { location.hash = 'wiki/missing'; });
  await wait('这台电脑上找不到该素材库');
  assert.equal(await page.locator('#wiki-query').isDisabled(), true);
  await click('新建 Wiki');
  await page.locator('#wiki-name').fill('2026 中级会计');
  await page.locator('#wiki-path').fill(folder);
  await click('创建或接入');
  await wait('已接入「2026 中级会计」');
  assert.equal(await page.locator('#wiki-query').isEnabled(), true);
  assert.deepEqual(await top.locator('optgroup[label="素材库"] option').allTextContents(), ['2026 中级会计', '内置知识库']);
  await top.selectOption({ label: '内置知识库' });
  await heading('内置知识库');
  await top.selectOption({ label: '2026 中级会计' });
  await heading('2026 中级会计');
  await click('中级会计实务');
  await page.locator('#wiki-content').waitFor();
  assert.match(await page.locator('#wiki-content').inputValue(), /单位变动成本/);
  await page.locator('#wiki-content').evaluate((el) => {
    const pos = el.value.indexOf('单价');
    el.setSelectionRange(pos, pos + 2);
  });
  await click('加入选词填空');
  await wait('已加入草稿');
  assert.match(await page.locator('#paper-text').inputValue(), /2026 中级会计 · sources\/实务.md/);
  await click('核对试卷');
  await wait('1 题 · 满分 2 分');
  await page.locator('[name=name]').fill('材料练习');
  await top.selectOption({ label: '内置知识库' });
  await heading('内置知识库');
  assert.equal(await page.locator('[name=name]').inputValue(), '材料练习');
  await page.locator('#wiki-files').selectOption('topics/练习材料.md');
  await page.waitForFunction(() => document.querySelector('#wiki-content')?.value.includes('交接前'));
  await click('保存并进入看板');
  await heading('材料练习');
  await click('立即开练');
  await page.locator('#response').fill('还在想');
  await top.selectOption({ label: '2026 中级会计' });
  await heading('五年真题');
  await page.reload();
  await heading('五年真题');
  assert.equal(await top.locator('option:checked').innerText(), '2026 中级会计');
  for (const width of [1400, 1060, 768, 375, 320]) {
    await page.setViewportSize({ width, height: 800 });
    await fit('素材库-' + width);
  }
  await top.selectOption({ label: '材料练习' });
  await wait('草稿已保存');
  assert.equal(await page.locator('#response').inputValue(), '还在想');
  await click('很确定');
  await click('本轮小结');
  await click('今日看板');
  await click('限时模考');
  await wait('提前交卷');
  assert.equal(await top.isDisabled(), true);
  await page.evaluate(() => { location.hash = 'wiki/default'; });
  await wait('提前交卷');
  assert.equal(await page.locator('#wiki-panel').count(), 0);
  await click('提前交卷');
  await heading('模考已交卷');
  assert.equal(await top.isEnabled(), true);
});

check('PDF 题面与解析跳页、返回目录和题目出处', async ({ page, click, wait, fit }) => {
  const folder = path.join(work, '训练材料', 'wiki');
  fs.mkdirSync(path.join(folder, 'sources'), { recursive: true });
  fs.writeFileSync(path.join(folder, 'index.md'), [
    '# 练习库',
    '[[sources/讲义#PDF 第 2 页 · OCR · 待核|计算分析题]]',
    '[[sources/讲义#PDF 第 3 页 · 文字层|答案解析]]',
  ].join('\n'));
  const notes = ['题目目录', '第一步应该先写出等式。', '● ⑧等式的左右两边应当相等，等式\n两侧可同时加同一个数。'];
  fs.writeFileSync(path.join(folder, 'sources', '讲义.md'), notes.map((note, i) =>
    '## PDF 第 ' + (i+1) + ' 页 · ' + (i === 1 ? 'OCR · 待核' : '文字层') +
    '\n\n[查看原页](../讲义.pdf#page=' + (i+1) + ')\n\n' + note + '\n'
  ).join('\n'));
  await click('导入我的试卷');
  await click('新建 Wiki');
  await page.locator('#wiki-path').fill(folder);
  await click('创建或接入');
  await click('计算分析题');
  await page.locator('#wiki-content').waitFor();
  assert.equal(await page.locator('#wiki-number').inputValue(), '2');
  assert.match(await page.locator('#wiki-original').getAttribute('href'), /#page=2$/);
  await page.setViewportSize({ width: 320, height: 810 });
  await fit('pdf-mobile');
  await click('返回目录');
  await click('答案解析');
  await page.locator('#wiki-content').waitFor();
  assert.equal(await page.locator('#wiki-number').inputValue(), '3');
  await page.locator('#wiki-content').evaluate((el) => {
    const start = el.value.indexOf('等式');
    el.setSelectionRange(start, start + 2);
  });
  await click('加入选词填空');
  await wait('已加入草稿');
  assert.match(await page.locator('#paper-text').inputValue(), /训练材料 · sources\/讲义.md · PDF 第 3 页 · 文字层/);
  assert.ok((await page.locator('#paper-text').inputValue()).includes('|______的左右两边应当相等。|'));
  await click('核对试卷');
  await wait('1 题 · 满分 2 分');
  assert.equal(await page.locator('[name=name]').inputValue(), '训练材料 · 练习');
});

check('Word 答卷预览、判分与重做', async ({ page, click, wait, heading, fit }) => {
  await click('导入我的试卷');
  await heading('导入一张试卷');
  const upload = page.locator('#upload');
  const buffer = execFileSync(
    executable,
    ['-B', '-X', 'utf8', '-c', 'import sys; from tests.test_word import docx; sys.stdout.buffer.write(docx())'],
    { cwd: source, windowsHide: true }
  );
  const file = { name: '答卷.DOCX', mimeType: 'application/octet-stream', buffer };
  assert.match(await upload.getAttribute('accept'), /\.docx/);
  await upload.setInputFiles({ ...file, buffer: Buffer.from('bad') });
  await wait('无法读取');
  await upload.setInputFiles(file);
  await wait('5 题 · 满分 5 分');
  assert.equal(await page.locator('[name=name]').inputValue(), '业务自测卷');
  assert.match(await page.locator('[name=prior]').inputValue(), /4\|1：80/);
  assert.ok(!(await page.locator('#paper-text').inputValue()).includes('�'));
  await click('核对题目与分值');
  await wait('纸质/电子');
  await fit('word');
  await page.setViewportSize({ width: 360, height: 800 });
  await fit('word-mobile');
  await click('保存并进入看板');
  await wait('同卷实得 2.5 分');
  await page.reload();
  await wait('5 题有独立记录');
  assert.equal(await page.getByText('按原卷续做', { exact: true }).count(), 0);
  await click('查看原卷判分');
  await heading('原卷判分');
  await wait('2.5 / 5 分');
  await heading('失分题 · 2 题');
  await wait('原答 AC · 卷末答案 ABC');
  await click('查看失分专项');
  await page.getByText('开始这一专项').first().click();
  await page.locator('#choices label').first().click();
  await click('很确定');
  await click('本轮小结');
  await heading('本轮小结');
  await click('今日看板');
  await click('查看原卷判分');
  await wait('2.5 / 5 分');
  await heading('失分题 · 2 题');
  await click('复盘记录');
  await page.getByText('第 2 题 ·', { exact: false }).first().click();
  await wait('漏选 B 签字');
  await wait('出处 · 办事指南第二条');
  await click('导入资料');
  await upload.setInputFiles(file);
  await wait('5 题 · 满分 5 分');
  await page.getByLabel('仅导入题目').check();
  assert.notEqual(await page.locator('[name=name]').inputValue(), '业务自测卷');
  await click('保存并进入看板');
  await wait('0 题有独立记录');
  await click('按原卷续做');
  await wait('提交（含附件）应选（　）。');
  assert.equal(await page.locator('#choices input:checked').count(), 0);
});

check('误选二进制文件后可继续编辑', async ({ page, click, wait, heading }) => {
  await click('导入我的试卷');
  await heading('导入一张试卷');
  await click('填入示例');
  const draft = await page.locator('#paper-text').inputValue();
  const upload = page.locator('#upload');
  await upload.setInputFiles({ name: '卷.txt', mimeType: 'text/plain', buffer: Buffer.from([255, 1]) });
  await wait('无法读取 UTF-8');
  assert.equal(await page.locator('#paper-text').inputValue(), draft);
  await upload.setInputFiles({ name: '卷.doc', mimeType: 'application/msword', buffer: Buffer.from([1]) });
  await wait('另存为 .docx');
  await click('核对试卷');
  await wait('5 题 · 满分 10 分');
});

check('三题快练、刷新、双击和交卷', async ({ page, click, wait, heading, fit }) => {
  await heading('先从一张卷子开始');

  await click('立即开练');
  await wait('选择把握并提交本题');

  for (let i = 0; i < 3; i++) {
    await wait('选择把握并提交本题');
    if (await page.locator('#choices label').count()) {
      await page.locator('#choices label').first().click();
    } else {
      await page.locator('#response').fill('星期四');
    }
    await wait('草稿已保存');
    if (!i) {
      await page.reload();
      await wait('选择把握并提交本题');
      assert.equal(await page.locator('#choices input:checked').count(), 1);
    }
    await page.getByRole('button', { name: '很确定' }).evaluate((btn) => {
      btn.click();
      btn.click();
    });
    await wait('参考答案');
    await click(i < 2 ? '下一题' : '本轮小结');
  }
  await heading('本轮小结');
  assert.equal(await page.locator('main details:not(details details)').count(), 3);
  await click('查看失分专项');
  await heading('错因专项');

  await click('今日看板');
  await heading('当前估分');

  for (const width of [1060, 820, 390, 360, 320]) {
    await page.setViewportSize({ width, height: 810 });
    await fit('dashboard');
  }
  await click('选题与范围');
  await heading('试卷顺序');
  await fit('paper');
  await page.locator('[name=score]').fill('70');
  await click('记录正式成绩');
  await wait('正式成绩 70 分 · 通过');
  await click('限时模考');
  await wait('提前交卷');
  await page.locator('#choices label').nth(1).click();
  await page.getByRole('button', { name: '没把握' }).click();
  await wait('第 2 / 12 题');
  assert.equal(await page.getByText('参考答案').count(), 0);
  await click('提前交卷');
  await heading('模考已交卷');
  await fit('exam-summary');
});

check('分步练习、独立得分和复核', async ({ page, click, wait, heading, fit }) => {
  await click('从拆题到独立作答');
  const steps = page.locator('.step-answer');
  await steps.first().waitFor();
  assert.equal(await steps.count(), 5);
  for (const [i, value] of [
    '60-40=20',
    '20000+4000=24000',
    '24000/20=1200',
    '1200件',
    '1200×20-20000=4000',
  ].entries()) {
    await steps.nth(i).fill(value);
  }
  await click('很确定');
  await heading('本题得满分');
  await click('换题独立验证');
  await wait('完整答卷');
  assert.equal(await steps.count(), 0);
  const reply = '每件能贡献 80 − 50 = 30 元。合计需要 36,000 + 9,000 = 45,000 元。至少卖 1,500 件。';
  await page.locator('#response').fill(reply);
  await wait('草稿已保存');
  await page.reload();
  await wait('完整答卷');
  assert.equal(await page.locator('#response').inputValue(), reply);
  await click('很确定');
  await heading('还有得分点可补');
  await wait('6 / 10');
  assert.equal(await page.locator('.rubric .miss').count(), 2);

  for (const width of [1120, 820, 420, 390, 360, 320]) {
    await page.setViewportSize({ width, height: 810 });
    await fit('math feedback');
  }
  await click('复核本题分数');
  await page.locator('[name=score]').fill('7');
  await page.locator('[name=reason]').fill('依自编卷人工核定');
  await click('保存复核');
  await wait('复核 6 → 7');
  await click('本轮小结');
  await heading('本轮小结');
  await wait('7 / 10');
  await click('复盘记录');
  await heading('复盘记录');
  await page.locator('main summary').first().click();
  await wait('依自编卷人工核定');
  await page.locator('form.retag select').first().selectOption('计算失误');
  await click('更新错因');
  await click('错因专项');
  await wait('计算失误 · 1 题');
  await fit('weaknesses');
});

check('试卷续做、重复载入与知识页', async ({ page, click, wait, heading, fit }) => {
  await click('导入我的试卷');
  await heading('导入一张试卷');
  await click('填入示例');
  const paper = await page.locator('#paper-text').inputValue();
  await click('核对试卷');
  await wait('5 题 · 满分 10 分');

  await page.locator('[name=done]').fill('2');
  await click('保存并进入看板');
  await heading('当前估分');
  await click('按原卷续做');
  await wait('第 3 题 · 判断');
  await page.locator('#choices label').last().click();
  await click('没把握');
  await heading('本题得满分');
  await page.locator('.knowledge[open]').waitFor();
  await click('结束本轮');
  await heading('本轮小结');
  await click('导入资料');
  await page
    .locator('#upload')
    .setInputFiles({ name: '卷.txt', mimeType: 'text/plain', buffer: Buffer.from(paper) });
  await page.waitForFunction((value) => document.querySelector('#paper-text').value === value, paper);
  await click('核对试卷');
  await click('保存并进入看板');
  await wait('已接续原进度');
  await click('导入资料');
  await heading('导入一张试卷');
  await page.waitForFunction(() => document.querySelector('#wiki-files')?.options.length > 1);
  for (const width of [1150, 910, 768, 420, 360, 320]) {
    await page.setViewportSize({ width, height: 810 });
    await fit('import-' + width);
  }
  await page.locator('#wiki-files').selectOption('topics/练习材料.md');
  await page.waitForFunction(() => document.querySelector('#wiki-content')?.value.length > 0);
  await page.locator('#wiki-content').evaluate((el) => {
    const row = el.value.split('\n').find((l) => l.length > 20 && l.includes('复核'));
    if (!row) throw Error('No matching paragraph');
    const pos = el.value.indexOf(row) + row.indexOf('复核');
    el.setSelectionRange(pos, pos + 2);
  });
  await click('加入选词填空');
  assert.ok((await page.locator('#paper-text').inputValue()).includes('______'));
  await click('核对试卷');
  await wait('1 题 · 满分 2 分');
  await page.locator('[name=name]').fill('选词测试');
  await click('保存并进入看板');
  await heading('选词测试');
  await click('立即开练');
  await page.locator('#response').fill('复核');
  await click('很确定');
  await heading('本题得满分');
  await wait('出处 · topics/练习材料.md');
  await click('知识点展开');
  await wait('把「复核」放回原句');
  await click('查看上下文');
  await page.locator('.knowledge textarea').waitFor();
  await fit('knowledge-mobile');
  await click('本轮小结');
  await heading('本轮小结');
  await page.locator('#projects').selectOption({ label: '我的单位考试' });
  await heading('我的单位考试');
  await wait('1 题有独立记录');
});

check('错题自动展开、另查依据、复盘与交卷保密', async ({ page, click, wait, heading, fit }) => {
  await click('导入我的试卷');
  await page.locator('#paper-text').fill(
    '多选|交接|2|哪些是交接前的工作？|复核/跳过/交接确认|AC|待复核|50|topics/练习材料.md'
  );
  await click('核对试卷');
  await page.locator('[name=name]').fill('逐题复核');
  await click('保存并进入看板');
  await click('立即开练');
  await page.locator('#choices label').nth(1).click();
  await click('很确定');
  await page.locator('.knowledge[open] .evidence').first().waitFor();
  await wait('原题备注提示需要复核');
  await click('另查依据');
  await page.getByLabel('查证关键词').fill('不存在的依据');
  await click('查找原文');
  await wait('没有定位到对应段落');
  await page.getByLabel('查证关键词').fill('交接');
  await click('查找原文');
  await page.locator('.lookup + div .evidence').waitFor();
  await page.setViewportSize({ width: 320, height: 820 });
  await fit('lookup');
  await click('本轮小结');
  await heading('本轮小结');
  await page.locator('main summary').first().click();
  await page.locator('.knowledge[open] .evidence').first().waitFor();
  await click('今日看板');
  await click('限时模考');
  await wait('提前交卷');
  assert.equal(await page.locator('.knowledge').count(), 0);
  await click('提前交卷');
  await heading('模考已交卷');
  await page.locator('main summary').first().click();
  await page.locator('.knowledge[open] .evidence').first().waitFor();
});

check('留空看讲解、重做再继续、模考留空', async ({ page, click, wait, heading, fit }) => {
  await click('导入我的试卷');
  await page.locator('#paper-text').fill([
    '多选|交接|2|交接需要哪些步骤？|复核/跳过/交接确认|AC|核对步骤|50|topics/练习材料.md',
    '判断|交接|1|交接前需要复核。||对|先复核|20',
    '填空|交接|1|交接前先完成______。||复核|核对顺序|25',
  ].join('\n'));
  await click('核对试卷');
  await click('保存并进入看板');
  await click('按原卷续做');
  await page.setViewportSize({ width: 320, height: 800 });
  await fit('空答入口');
  await click('很确定');
  await wait('请先作答');
  await click('没把握');
  await wait('未作答');
  await wait('A 复核、C 交接确认');
  await page.locator('.knowledge[open] .evidence').first().waitFor();
  assert.doesNotMatch(await page.locator('main').innerText(), /比题库少选|漏选/);
  await fit('空答讲解');
  await page.getByRole('button', { name: '立即重做本题' }).evaluate((btn) => {
    btn.click();
    btn.click();
  });
  await wait('第 1 / 3 题');
  await page.reload();
  await wait('短时订正');
  assert.equal(await page.locator('.knowledge, #choices input:checked').count(), 0);
  await page.locator('#choices label').first().click();
  await page.locator('#choices label').last().click();
  await click('很确定');
  await heading('订正结果');
  await click('下一题');
  await wait('第 2 / 3 题');
  await click('纯蒙的');
  await page.locator('.answerline').getByText('未作答').waitFor();
  await page.locator('.knowledge[open]').waitFor();
  assert.ok((await page.getByRole('heading', { name: '参考答案' }).boundingBox()).y < 800);
  await click('下一题');
  await click('不会，看答案');
  await wait('参考答案');
  await click('本轮小结');
  await wait('0 / 4 分');
  await wait('重做 1 次');
  assert.equal(await page.locator('details[data-attempt]').count(), 4);
  await click('今日看板');
  await click('限时模考');
  await wait('第 1 / 3 题');
  await click('纯蒙的');
  await wait('第 2 / 3 题');
  assert.doesNotMatch(await page.locator('main').innerText(), /参考答案|立即重做本题|不会，看答案/);
  await click('提前交卷');
  await heading('模考已交卷');
  await page.locator('main summary').first().click();
  await page.locator('.knowledge[open] .evidence').first().waitFor();
});

check('跳过后补看、历史错题订正和草稿恢复', async ({ page, click, wait, heading, fit }) => {
  await click('立即开练');
  await click('跳过，稍后做');
  await wait('本题已跳过');
  assert.equal(await page.locator('.knowledge').count(), 0);
  await click('查看答案与讲解');
  await wait('参考答案');
  await page.reload();
  await page.locator('.knowledge[open]').waitFor();
  assert.equal(await page.locator('form.regrade').count(), 0);
  await click('立即重做本题');
  await wait('第 1 / 3 题');
  await click('没把握');
  await click('下一题');
  await click('跳过，稍后做');
  await click('下一题');
  await wait('第 3 / 3 题');
  if (await page.locator('#choices label').count()) await page.locator('#choices label').first().click();
  else await page.locator('#response').fill('草稿答案');
  await wait('草稿已保存');
  await click('复盘记录');
  const row = page.locator('details[data-attempt="2"]');
  await row.locator('summary').first().click();
  await row.getByRole('button', { name: '查看答案与讲解' }).click();
  await row.locator('.knowledge[open]').waitFor();
  await row.getByRole('button', { name: '立即重做本题' }).click();
  await wait('第 1 / 1 题');
  await page.reload();
  await wait('短时订正');
  await click('纯蒙的');
  await heading('订正结果');
  await click('返回原轮次');
  await wait('第 3 / 3 题');
  await wait('草稿已保存');
  if (await page.locator('#choices label').count()) {
    assert.equal(await page.locator('#choices input:checked').count(), 1);
  } else {
    assert.equal(await page.locator('#response').inputValue(), '草稿答案');
  }
  await click('不会，看答案');
  await click('本轮小结');
  await heading('本轮小结');
  await wait('跳过 2 题');
  await click('查看失分专项');
  await page.setViewportSize({ width: 320, height: 800 });
  await heading('错因专项');
  await fit('错题入口');
  await click('查看答案与讲解');
  await page.locator('details[data-attempt][open] .knowledge[open]').waitFor();
  await page.locator('details[data-attempt][open]').getByRole('button', { name: '立即重做本题' }).click();
  await wait('第 1 / 1 题');
  await fit('单题订正');
});

check('导入原答、追练、草稿和同卷模考', async ({ page, click, wait, heading, fit }) => {
  await click('导入我的试卷');
  await click('填入示例');
  await click('核对试卷');
  await click('录入已有作答（选填）');
  const prior = page.locator('[name=prior]');
  await prior.fill('1|A|很确定\n2|A|没把握\n3|错|纯蒙的\n4|复核|已看解析');
  await click('保存并进入看板');
  await heading('当前估分');
  await wait('3 题有独立记录');
  await wait('4 题需加强');

  await click('错因专项');
  await wait('多选漏项 · 1 题');
  await wait('曾丢 3 分');
  await click('复盘记录');
  await heading('复盘记录');
  await page
    .locator('main details')
    .filter({ hasText: '第 2 题' })
    .first()
    .locator('summary')
    .first()
    .click();
  await wait('漏选 C 日期');
  await click('错因专项');
  await wait('曾丢 3 分');
  await page.getByRole('button', { name: '开始这一专项' }).first().click();
  await wait('短时订正');
  await page.locator('#choices label').first().click();
  await page.locator('#choices label').last().click();
  await click('很确定');
  await heading('本题得满分');
  await click('本轮小结');
  await heading('本轮小结');
  await click('今日看板');
  await wait('1 次');
  await click('按原卷续做');
  await wait('第 5 题 · 简答');
  const response = page.locator('#response');
  let changes = 0;
  page.on('request', (r) => {
    if (r.postDataJSON()?.action === 'draft') changes++;
  });
  await response.pressSequentially('abcdefghijklmnopqrstuvwx', { delay: 6 });
  await wait('草稿已保存');
  await page.reload();
  await wait('完整答卷');
  assert.equal(await response.inputValue(), 'abcdefghijklmnopqrstuvwx');
  assert.ok(changes < 12, 'draft request count: ' + changes);
  await response.fill('先复核，再移交');
  await click('很确定');
  await heading('本题得满分');
  await click('本轮小结');
  await heading('本轮小结');
  await click('今日看板');
  await click('限时模考');
  await wait('提前交卷');
  await page.locator('#choices label').last().click();
  await click('提前交卷');
  await heading('模考已交卷');
  await wait('2 / 10 分');
  await wait('已见题');
});

check('单步训练和人工核分', async ({ page, click, wait, heading, fit }) => {
  await click('从拆题到独立作答');
  await wait('选择把握并提交本题');
  await click('结束本轮');
  await heading('当前估分');
  await page.locator('#budget').selectOption('3');
  await click('立即开练');
  await wait('本轮只练');
  assert.equal(await page.locator('.step-answer').count(), 1);
  await page.locator('.step-answer').fill('60-40=20');
  await click('很确定');
  await heading('本题得满分');
  await wait('2 / 2');

  await click('本轮小结');
  await heading('本轮小结');
  await wait('2 / 2 分');
  await click('今日看板');
  await wait('0 题有独立记录');
  await click('选题与范围');
  await page.getByRole('button', { name: '独立作答' }).last().click();
  await wait('完整答卷');
  await page.locator('#response').fill('需要1500件，折算后每件30元，利润9000');
  await click('很确定');
  await click('复核本题分数');
  await page.locator('[name=score]').fill('10');
  await page.locator('[name=reason]').fill('人工核验了有效的等价答卷');
  await click('保存复核');
  await wait('人工确认');
  await click('本轮小结');
  await heading('本轮小结');
  await click('今日看板');
  await wait('1 题有独立记录');
});

check('限时、范围与自动交卷', async ({ page, click, wait, heading, fit }) => {
  await click('导入我的试卷');
  await click('填入示例');
  await click('核对试卷');
  await click('保存并进入看板');
  await heading('当前估分');
  await click('选题与范围');
  await page.locator('[name=scope]').last().uncheck();
  await page.locator('[name=name]').fill('限时 3 题');
  await click('保存考试设置');
  await heading('范围内估分');
  page.removeAllListeners('dialog');
  page.on('dialog', (d) => d.accept('0.06667'));
  await click('限时模考');
  await wait('第 1 / 3 题');
  await page.locator('#choices label').last().click();
  await click('很确定');
  await wait('第 2 / 3 题');
  await page.locator('#choices label').first().click();
  await wait('草稿已保存');
  await page.reload();
  await wait('第 2 / 3 题');
  assert.equal(await page.locator('#choices input:checked').count(), 1);
  await page.getByText('模考已交卷').waitFor({ timeout: 6500 });
  await wait('3 / 8 分');
  await click('复盘记录');
  await wait('到时交卷');
});

check('千题卷交互耗时', async ({ page, click, wait, heading, fit }) => {
  await click('导入我的试卷');
  const text = Array.from({ length: 1000 }, (_, n) =>
    n === 1
      ? '简答|回忆|1|写明次序||复核完毕后提交'
      : '判断|流程|1|第 ' + (n + 1) + ' 项是否符合复核程序||对'
  ).join('\n');
  await page.locator('#paper-text').fill(text);
  await click('核对试卷');
  await wait('1000 题 · 满分 1000 分');
  await click('保存并进入看板');
  await heading('当前估分');
  const tick = () => Math.round(performance.now());
  const before = tick();
  await click('按原卷续做');
  await wait('选择把握并提交本题');
  const enter = tick() - before;
  await page.locator('#choices label').first().click();
  const first = tick();
  await click('很确定');
  await heading('本题得满分');
  const submit = tick() - first;
  await click('下一题');
  await wait('完整答卷');
  const response = '先核对凭证。'.repeat(500);
  const from = tick();
  await page.locator('#response').fill(response);
  await wait('草稿已保存');
  const save = tick() - from;
  await page.reload();
  await wait('完整答卷');
  assert.equal(await page.locator('#response').inputValue(), response);
  console.log(
    JSON.stringify({
      browser: page.context().browser().version(),
      count: 1000,
      enter,
      submit,
      characters: response.length,
      save,
    })
  );
  assert.ok(enter <= 2000 && submit <= 1000 && save <= 2000);
});

check('并发页签', async ({ page, click, wait, heading, base }) => {
  await click('立即开练');
  await wait('选择把握并提交本题');
  const tab = await page.context().newPage();
  await tab.goto(base + 'study.html#practice');
  await tab.locator('#choices label').first().waitFor();
  await page.locator('#choices label').last().click();
  await wait('草稿已保存');
  await tab.locator('#choices label').first().click();
  await tab.getByText('此页进度已更新', { exact: false }).waitFor({ timeout: 4000 });
  assert.equal(await tab.locator('#choices input:checked').inputValue(), 'D');
  await page.getByRole('button', { name: '很确定' }).click();
  await wait('参考答案');
  await tab.getByRole('button', { name: '很确定' }).click();
  await tab.getByText('参考答案').waitFor({ timeout: 4000 });
  await tab.close();
  await click('结束本轮');
  await heading('本轮小结');
  assert.equal(await page.locator('main details:not(details details)').count(), 1);
});

check('不同格式追加知识页题目', async ({ page, click, wait, heading }) => {
  await click('导入我的试卷');
  await heading('导入一张试卷');
  const sources = [
    '判断,章,1,已复核方可移交,,对',
    '判断\t章\t1\t已复核方可移交\t\t对',
    JSON.stringify([{ type: '判断', topic: '章', points: 1, stem: '已复核方可移交', answer: '对' }]),
  ];
  await page.locator('#wiki-files').selectOption('topics/练习材料.md');
  await page.waitForFunction(() => document.querySelector('#wiki-content')?.value.length > 0);
  for (const source of sources) {
    await page.locator('#paper-text').fill(source);
    await page.locator('#wiki-content').evaluate((el) => {
      const pos = el.value.indexOf('复核');
      el.setSelectionRange(pos, pos + 2);
    });
    await click('加入选词填空');
    await click('核对试卷');
    await wait('2 题 · 满分 3 分');
  }
});
