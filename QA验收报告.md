# QA 验收报告 · 挑战做题王 v1.1.0（开源版）

验收日期：2026-12-25（v1.0.0 收口） / 2026-12-26（v1.1.0 原创美术重绘与开源复验）　　验收环境：Windows 11 · PowerShell 7.7 · Python 3.12.7 · Node v24.14.0 · Chrome 159.0.8154.113

## 1. 结论

- 需求（`游戏方案.md`）与规格（`SDD-挑战做题王.md` R01–R18）范围内功能全部实现，自动化测试全绿，关键页面经真实 Chrome 截图逐张目检。
- **前三项收口（解耦 + 导入边界确认 + 单文件）已完成**：① 移除 `flow_drill`（校园财务演练）与 `unit_classic`（原项目演练卷），只保留 5 包 136 题通用/会计题；`WIKI` 改为 `ROOT / 'wiki'`，不读上级工作区 `wiki/`、`raw/`；原助手个人库默认不读（`legacy_path=None`，UI 默认无同步按钮）。② 确认导入能力与联网边界（见第 8 节）。③ 交付单个 HTML 直开版 `dist/挑战做题王-单文件版.html`（11.35 MB / 11,896,450 字节），免 Python、免 CMD。
- **v1.1.0 原创美术与女性角色 IP 风险已全部收口**：10 张 WebP（6 立绘 + 4 背景）已全部替换为本地离线 ComfyUI（Krea 2 Turbo，纯本机推理、零付费 API）从零绘制的「黑白水墨粗笔 + 宣纸泼墨 + 蓝白校服局部钴蓝上色」原创漫画插画，**不截取、不使用任何参考视频（含 `BV1rpUVzyENc`）的画面帧**。挑战者由日系少女感的「粉衣少女小桃」改为原创男高中生「小舟」（蓬松黑色短碎发、不戴眼镜、蓝白校服），守擂方「做题王」为寸头方框眼镜男高中生，全部立绘与背景**均无女性角色或剪影**，主动避开早期第三方动漫女性形象风险。游戏显示标题改为《挑战做题王》（默认昵称「小舟」，内部剧情 `side` 枚举保留兼容）。原创插画与 QA 截图统一随 MIT-NC 授权（`LICENSE` 第 3 条、`web/assets/ASSETS.md`），旧 `girl-*.webp` 已删除。
- **15 张 QA 截图全部用新美术重拍并逐张目检**：含 12 张服务端版（桌面 1440 宽、手机 390×844/题卡自适应）与 3 张单文件 `file://` 实拍；结算页完整显示「本场结算 · 你赢了！」与双方表情差分，中断保护图完整显示暂停横幅与「继续作答」按钮，手机答题图完整显示 A–D 选项与三个技能且不被底部固定栏遮挡。
- 未覆盖项见第 6 节：真实付费大模型扣费、实体手机真机热测。

## 2. 实际运行命令与通过数字

全部命令在项目根目录执行；浏览器测试只用自写 `copyTree` 复制到系统临时目录，`--port 0` 随机端口 + 临时 DB，**不触碰**真实 `18766` / `18768` 与任何个人库。

| # | 命令 | 结果 |
|---|---|---|
| 1 | `& "$env:LOCALAPPDATA\ExamSprint\venv\Scripts\python.exe" -B -X utf8 -m unittest discover -s tests` | **233 / 233 OK**（22.1s） |
| 2 | `& "$env:TEMP\exam-duel-clean-venv\Scripts\python.exe" -B -X utf8 -m unittest discover -s tests`（干净 venv，仅装 `pypdfium2==5.13.0`） | **233 / 233 OK**（21.7s） |
| 3 | `$env:NODE_PATH = Join-Path $env:APPDATA 'npm/node_modules/openclaw/node_modules'; node --test tests\browser_duel.cjs` | **15 / 15 pass**（97.6s） |
| 4 | 同上 `node --test tests\browser.cjs` | **18 / 18 pass**（27.9s） |
| 5 | `node --test tests\browser_single_html.cjs`（单文件 HTML `file://` 直开 5 组 E2E，含 AI 两段重放本地 mock 与刷新持久化） | **5 / 5 pass**（9.2s） |
| 6 | `node --check`（`web\duel.js`/`app.js`/`wiki.js`/`explain.js`、`tools\single_html_boot.js`、3 个 `.cjs` 测试） | 全部通过 |
| 7 | 从 `dist/挑战做题王-v1.1.0.zip`（103 个文件，约 18.56 MB）解压到全新临时目录（上一级无 `wiki/`）后跑真实 Chrome 冒烟（`启动游戏.cmd --no-open --port <随机> --db <临时>` 拉起 → 大厅 3 张男立绘加载成功 → `accounting_finance` 3 题局 → 结算「你赢了！」→ 自习 iframe → 设置分隔线） | **SMOKE_OK**（全程 4.6s），页面错误与 console error 为空，结束后 `taskkill` 清理临时服务 |
| 8 | 在解压副本跑 `unittest discover -s tests`（干净 venv，`pypdfium2==5.13.0`，`cwd=解压目录`，**上一级不放任何 `wiki/`**） | **233 / 233 OK**（21.6s） |
| 9 | 对**解压副本顶层**的 `挑战做题王-单文件版.html` 以 `file://` 直开跑解压副本内的 `tests/browser_single_html.cjs`（`SINGLE_HTML_PATH` 指向解压出的 HTML） | **5 / 5 pass**（8.7s） |

第 3 组性能冒烟实测（v1.1.0 复跑 `PERF_RESULT`）：大厅可交互 `181ms`，提交到反馈渲染中位 `59ms`（4 次采样 57/59/59/58），自习教室加载 `63ms`。

**外发包解压后的目录布局**：`server.py` 里 `WIKI = ROOT / 'wiki'`，只解析游戏目录内的 `wiki/`，**绝不读取项目上一级目录的 `wiki/` 与 `raw/`**（`test_never_reads_parent_workspace_wiki_or_raw` 专门覆盖）。外发压缩包本身不含 `wiki/`、`raw/`（`tools/build_dist_zip.py` 硬性排除）或任何个人 DB。因此解压到任意位置、上一级没有任何知识库时，第 8 项 233 项测试仍全绿；对战、自习做题与导入试卷、AI、错题等全部功能正常，无库时答后讲解降级提示 `libraryUnavailable`。

## 3. 本轮修复的缺陷与回归覆盖

### 3.1 独立审计发现的 6 项缺陷（`tests/test_duel_audit.py`，20 项，先 Red 后 Green）

| 级别 | 缺陷 | 修复 | 回归测试类 |
|---|---|---|---|
| 高 | 心跳过期时 `duel_ping` 仍刷新心跳，掩盖中断；迟到的 `duel_pause` 把冻结点落在请求到达时刻 | `duel_ping` 先判 `recover_interruption`，命中则冻结并 bump、不刷新心跳；`duel_pause` 命中时把原因追加为 `· 请求迟到：<reason>` | `HeartbeatProtectionTests`（5 项） |
| 高 | 命中中断恢复的写操作仍写 `requests` 回执，留下「未执行却已回执」的假记录，同 `key` 重试会被误判为已完成 | 恢复分支删掉 `_put_receipt(...)`，保留 `recoveredPause: True` | `RecoveredPauseReceiptTests`（2 项） |
| 中 | 原库同步不校验脏 `attempts`/`exams`，坏记录会让大厅或开局 500 | 新增 `_clean_attempt` / `_clean_imported_state` / `_json_safe`，丢弃坏记录并同步重写 `index`/`retry_of`/`exams[].indices`，返回 `attemptsDropped`/`examsDropped` | `LegacyImportAuditTests`（6 项） |
| 中 | 错题本信任内层 `uid`，伪造或过期的 uid 让错题永远无法掌握、合并导入可顶掉本机错题 | `uid` 一律由 `duel.question_uid(q)` 推导，按 `(-lastAt, -wrongCount, uid)` 排序去重 | `WrongBookAuditTests`（5 项） |
| 中 | 每日任务把「用技能辅助的满分」也计入 `correct`/`speed` | 两类均加 `and not e.get('assisted')` | `DailyTaskAuditTests`（2 项） |
| 低 | 原库读不出时抛出底层异常，前端只看到 500 | 读取封装为 `read_copy()`，重试一次后抛 `ValueError`（映射 400），不写半份数据 | `test_unreadable_or_incompatible_legacy_source_is_rejected` |

另有「过去的我」脏样本防护：`_build_ghost` 对 `score`/`at` 做有限数校验、`atMs` 夹 `[0, 4e12]`、非 list 的 `attempts` 跳过（`test_in_db_dirty_attempts_do_not_break_ghost`）。

### 3.2 截图目检发现的 2 项 UI 缺陷

| 缺陷 | 根因 | 修复 | 回归断言 |
|---|---|---|---|
| 设置页「高对比模式」下方只有一个 2px 孤立圆点，看不出是分隔线 | `hr` 复用段落样式 `.source-line`，在 grid 容器里被 UA 的 `margin-inline: auto` 压成 0 宽 | 新增 `.panel-divider`（`width: 100%` + `border-top`），`hr` 改用该类 | 第 11 组：分隔线 `width ≥ 200` 且 `height ≤ 4` |
| 中断保护暂停时玩家只看到右下角 toast，找不到「继续作答」 | 暂停横幅在页面顶部，而玩家已滚到题目区 | 新增 `revealPausedBanner()`，横幅不在视口内时自动滚入（尊重减弱动效、弹窗打开或页面隐藏时不滚） | 第 15 组：滚到底部后触发保护暂停，断言横幅完整落在视口内 |

### 3.3 浏览器 E2E 第 15 组「中断保护」

心跳请求在客户端被假应答（等价断网/休眠），服务端收不到心跳：

- 过期后提交**不结算、不扣血、不播答错音**，本地选择不被服务端旧草稿覆盖，toast 明示「尚未生效，请重新提交」；
- 冻结点落在最后一次心跳（`pausedAtMs - openedMs < 8000`）；
- 迟到 `pagehide` 暂停同样在最后心跳冻结，横幅含「中断」与「请求迟到」；
- 恢复后本地作答同步为服务端草稿，重新提交才结算。

## 3.4 v1.1.0 原创美术重绘与素材替换核验

- **图像来源与生成方式**：本机离线 ComfyUI（Krea 2 Turbo INT8 + Qwen3-VL 4B 文本编码 + Qwen-Image VAE），全程在本机 GPU 推理，未调用任何付费生图 API 或可灵积分。先用 txt2img 产出基准立绘与 4 张空场景，再以 img2img（denoise 0.60–0.68）派生 `happy`/`hit` 表情差分以锁定五官、发型、眼镜与蓝白校服一致性。
- **立绘规格**：6 张均为 `640×560` WebP；`boss-*` 从 1024×1024 原图按左边界 `200/200/224`、宽 768 高 672 裁切以保证脸部与持笔手部完整入框。
- **授权一致性**：`web/duel.js` 中 `ASSETS_NOTICE_TEXT` 与 `web/assets/ASSETS.md` 第 4 节文本逐字一致；`LICENSE` 英文第 3 条 `Original Artwork Coverage` 与中文第 3 条明确美术与截图随 MIT-NC 授权，中文第 4 条「按现状提供」担保免责保留完整；`tests/browser_duel.cjs` 第 1 组对素材说明弹窗关键词断言通过。
- **仓库与工作树清洁**：`girl-happy.webp`、`girl-hit.webp`、`girl-neutral.webp` 已删除；本地 `dist/` 下旧版 `粉衣少女挑战做题王-单文件版.html` 与 `粉衣少女挑战做题王-v1.0.0.zip` 已删除，防止误传旧截图产物。

## 4. 截图目检

目录：`QA截图/`（15 张：12 张服务端版最终代码 + 新水墨立绘重拍 + 3 张单文件 `file://` 版实拍）。已用 `view_image` 逐张目检：标题《挑战做题王》、昵称「小舟」、两张男性原创水墨立绘（小舟与做题王）比例一致（8:7 双卡等高）、表情差分清晰、背景无女性人物、5 包 136 题正确、无文字溢出或按钮遮挡；脚本捕获的 `pageerror` 与 console error 为空（`ERRORS []`）。

| 文件 | 内容 | 目检结论 |
|---|---|---|
| `01-home.png` | 大厅首屏、三对手、五章、题包、每日任务 | 正常 |
| `02-free-config.png` | 自由挑战配置区与战书预览 | 正常 |
| `03-battle-question.png` | 答题页（立绘、倒计时、落笔条、题干） | 正常 |
| `04-battle-feedback.png` | 交锋反馈页（三方答案、伤害、解析） | 正常 |
| `05-battle-result.png` | 结算页（「你赢了！」、双方水墨立绘差分、指标、分享文案、按钮）、逐题复盘 | 正常（标题完整在视口内） |
| `06-records.png` | 战绩图鉴、Elo 曲线、徽章墙、错题本 | 正常 |
| `07-study.png` | 自习教室 iframe | 正常 |
| `08-settings-ai.png` | AI 设置与偏好、未启用同步时的「试卷与知识导入」面板、导入导出 | 正常（无误导性可点同步按钮，分隔线已修） |
| `single-01-home.png` | 单文件版 `file://` 大厅首屏（人物与烟花背景全内嵌） | 正常 |
| `single-02-result.png` | 单文件版满分对战获胜结算页与徽章解锁 | 正常 |
| `single-03-study.png` | 单文件版自习教室自建试卷（`单文件自建试卷`）看板 | 正常 |
| `09-mobile-home.png` | 手机竖屏大厅 | 正常 |
| `10-mobile-question.png` | 手机竖屏单选答题页（题干 + A–D 选项 + 三技能）+ 固定底栏 | 正常（选项与技能均在固定底栏上方） |
| `11-mobile-answered.png` | 手机竖屏单选「已选」状态 | 正常（已选高亮清晰、无遮挡） |
| `12-interruption-paused.png` | 中断保护暂停横幅 + 「继续作答」按钮 + 双方立绘 + 冻结倒计时 | 正常（横幅与按钮完整可见） |

## 5. 平衡模拟（固定种子，每组 300 局）

| 难度 | 5 题 低/中/高 胜率 | 10 题 低/中/高 胜率 |
|---|---|---|
| easy | 59.0% / 92.0% / 99.3% | 59.3% / 98.3% / 100% |
| normal | 23.7% / 79.7% / 98.7% | 25.0% / 93.0% / 100% |
| hard | 13.0% / 63.0% / 95.3% | 2.3% / 65.0% / 100% |
| expert | 13.0% / 41.3% / 95.3% | 2.3% / 22.7% / 100% |

各档均非必输或无脑必胜：低水平在标准难度约四分之一胜率，高水平稳定取胜，难度越高差距越大。

## 6. 未覆盖项与已知边界

- **未做真实付费大模型扣费实测**：AI 对手与「AI 讲这题」全部以本机 mock HTTP server 与注入 transport 验证协议、超时、401/429/500 回退与坏 JSON；真实供应商的计费、限流与内容策略未验证。
- **未做实体 iPhone / Android 真机热测**：已用 Chrome 设备视口矩阵覆盖 `320×568`、`360×640`、`390×844`、`768×1024`、`1440×900`（第 12 组，零横向溢出、触控按钮 ≥44px、末选项不被固定底栏遮挡），但真机浏览器差异（Safari / 微信内置等）未验证。
- **未在非 Windows 平台验证**：`启动游戏.cmd` / `启动助手.cmd` 仅适用 Windows；Linux / macOS 需自行 `python3 server.py --open`。
- 默认游戏库 `%LOCALAPPDATA%\ExamDuel\game.db` 在验收机上未生成（全程用临时 DB），首次启动时创建。
- **单文件版未做真实付费大模型扣费实测**：两段式 AI 在 Python 单测中对照单次直连逐字段验证一致，在真实 Chrome 中以 `page.route` 拦截 DoH 与 AI 接口做本地 mock 跑通；**`file://` 的 `Origin: null` 跨域要求真实 AI 服务商允许 CORS**，部分国内接口若不允许浏览器跨域会被拦截并按既有规则回退基准替身（界面明示原因）。
- **单文件版存档介质**：存在当前浏览器 `file://` 的 IndexedDB（IDBFS）中，清理浏览器站点数据会清空存档；与服务端版 `%LOCALAPPDATA%\ExamDuel\game.db` 不是同一文件，跨版本迁移请用「设置 → 导出/导入存档 JSON」。
- **单文件版 Wiki 建库边界**：受浏览器限制，单文件版不能读取本机文件夹建 Wiki（按钮隐藏并附说明）；接入本地 PDF/Markdown 文件夹建库请用服务端版（方式 B）。联网自动抓取新知识库两版均不支持。

## 7. 隐私与原项目隔离核验

- 原项目 `考前复习突击小助手` 目录 3 天内无任何写入；原服务 `127.0.0.1:18766` 复验 `/health` 仍返回 `{"service":"ExamSprint"}`（PID 23100）。
- 原个人库 `%LOCALAPPDATA%\ExamSprint\personal.db` 的 mtime 仍为 2026-12-20 19:48:30，全程未被写入（本轮再次实测复核）。
- 工作区知识库根文件 `index.md`（mtime 2026-12-19）、`log.md`（2026-12-19）、`.wiki-cache.json`（2026-12-19）与 `wiki/`、`raw/` 目录本轮全程未写入。
- 外发压缩包由 `tools/build_dist_zip.py` 生成并自检：顶层 `wiki/`、`raw/`、`dist/` 与任何 `__pycache__`、`*.db*`、`.port`、`.bak`、`.wiki-cache.json` 均不进入 zip；`zip` 内顶层附带单文件 HTML 一份。
- 单文件版 E2E 断言：启动到游玩全程 **0 个真实 http(s) 请求**（非 AI 流程），且显式请求 `http://127.0.0.1:18768/health` 被桥内直接拦截返回 503（浏览器层 `forbidden` 请求为 0）。
- 测试中 API Key 不落 SQLite、`localStorage`、导出 JSON、日志或错误回显（第 7、8 组断言）。
- 外发包不含 `*.db*`、`.port`、`.bak`、`*.explanations.json`、`__pycache__`、原视频/原音频与任何 Key。

## 8. 三项收口需求核对结论

1. **与当前工作区解耦**：已完成。内置题包仅 `accounting_finance`(36)、`speed_logic`(28)、`world_capital`(24)、`world_flag`(24)、`world_trivia`(24)，共 5 包 136 题（保留普通会计与财管知识）；剧情 ch1/ch2 改用 `speed_logic` 与 `accounting_finance`。默认库只读游戏目录内 `wiki/`（当前无此目录，默认库为空），绝不读取上级工作区 `wiki/`/`raw/`；原助手个人库默认 `legacy_path=None` 不读取，界面默认不显示同步按钮；外发包排除一切 `wiki/`、`raw/`、DB 与个人文档路径。
2. **玩家导入新知识 / 新 Wiki / 联网获取新知识库**：
   - 导入新试卷/新知识：**支持（两版均支持）**，自习「导入资料」支持文本、JSON、CSV、TSV、MD、DOCX，导入后可进自由挑战范围（单文件 E2E 已验证导入后出现在 `#free-project`）。
   - 导入/接入新 Wiki（本机文件夹建库）：**服务端版支持**（`wiki_create` 在本机文件夹生成 wiki 并接入 `libraries`）；**单文件版不支持文件夹建库**（浏览器读不到本机文件夹，按钮已隐藏并附说明）。
   - 联网自动获取新知识库：**不支持（两版均无）**。唯一的联网能力是用户自填 OpenAI 兼容接口的 AI 对手、AI 讲这题与连接测试（走同一套 SSRF 校验）。
3. **一个 HTML 直接启动**：已完成。`dist/挑战做题王-单文件版.html`（约 11.35 MB）双击即可在 Chrome/Edge 打开游玩，不依赖 CMD、本机 Python 或 `18768` 端口；内嵌 Pyodide 0.26.4（Python 3.12 + SQLite）运行与 `server.py` 完全相同的 `Store` / `api_result` 逻辑，存档经 IDBFS 持久化到浏览器 IndexedDB，刷新后保留。
