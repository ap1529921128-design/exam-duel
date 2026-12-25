# 挑战做题王

版本 **v1.1.0** · 2026-12-25 · 开源协议：**MIT-NC（MIT + 非商业使用限制）**

仓库：<https://github.com/ap1529921128-design/exam-duel>

从 `考前复习突击小助手` 独立复制并扩展的单机优先网页游戏。蓝白校服少年「小舟」向班里的「做题王」递出战书：在完整保留的**自习教室**与五题一局的**限时对战**之间形成「自习 → 对决 → 错题回炉 → 再验证」闭环。

> **原创美术与角色说明（v1.1.0 起）**：全部 10 张人物立绘与场景背景（WebP）均为围绕本作原创角色、在本地离线 AI 模型（ComfyUI + Krea 2 Turbo）全新绘制的**黑白水墨 + 蓝白校服局部上色**漫画风插画，**不截取、不使用任何参考视频的画面帧**。挑战者设定为原创男高中生「小舟」（不含任何女性角色，主动避开早期参考视频中动漫少女形象的第三方 IP 风险）；「做题王」为寸头方框眼镜男高中生原创形象。音效全部由 Web Audio 实时合成。清单与生成说明见 `web/assets/ASSETS.md`，游戏内「素材说明」弹窗也常驻说明。

## 0. 开源协议与素材授权边界（MIT-NC）

- **本项目的源代码与自编文档**：采用 [LICENSE](LICENSE) 中的 **MIT-NC（MIT License with Non-Commercial Restriction）**——在 MIT 许可基础上增加**仅限非商业用途**限制：个人学习、课堂练习、非营利研究可自由使用、修改与再分发；**未经著作权人书面许可不得商用**（不得售卖软件/衍生品、付费托管或 SaaS、付费课程捆绑、商业化集成等）。
- 注意：MIT-NC 不是 OSI 认证的开源许可证（OSI 不允许歧视商业用途），属于「源码公开 / 非商业使用」（source-available, non-commercial）。GitHub 仓库的 License 识别通常会显示为 `Other`，属正常现象。
- **原创美术随 MIT-NC 授权**：v1.1.0 已将早期取自参考视频 `BV1rpUVzyENc` 的 10 张截图裁切全部替换为原创 AI 水墨插画，`QA截图/` 也已用新美术重拍。这些原创插画与实拍截图统一随本仓库 [LICENSE](LICENSE) 的 MIT-NC 条款授权（同样仅限非商业用途），不再存在第三方视频截图的授权障碍。历史 `v1.0.0` 版本曾含视频截图，其 Release 下载附件已撤回。
- 直接使用现成版本：到 GitHub 仓库的 [Releases](https://github.com/ap1529921128-design/exam-duel/releases/tag/v1.1.0) 下载附件 `exam-duel-single-file.html`（对应仓库内 `dist/挑战做题王-单文件版.html`，Release 附件用纯 ASCII 名以避免 GitHub 剥除中文附件名）即可双击直玩；需要本机文件夹建 Wiki 等功能则下载 `exam-duel-v1.1.0.zip` 解压后用 `启动游戏.cmd`。
- 本地重新构建发行产物：

```powershell
py -3.12 -B -X utf8 tools\build_single_html.py --download   # 生成 dist/挑战做题王-单文件版.html
py -3.12 -B -X utf8 tools\build_dist_zip.py                 # 生成 dist/挑战做题王-v1.1.0.zip
```

## 1. 快速启动

### 方式 A（最省事，推荐）：一个 HTML 双击直开（免 Python、免 CMD）

直接双击 **`dist/挑战做题王-单文件版.html`**（约 11.35 MB），用新版 Chrome 或 Edge 打开即可：

- 内嵌 Python 3.12 + SQLite（Pyodide 0.26.4）、全部题库与判分代码、自习页与全部图片/旗帜资源：**不启动 `18768` 端口、不需要本机 Python、不需要解压或联网下载依赖**。
- 存档保存在当前浏览器 `file://` 的 IndexedDB（IDBFS）中，刷新或关闭重开仍在；**与 CMD 服务版的 `%LOCALAPPDATA%\ExamDuel\game.db` 互不相通**。换电脑或换浏览器前可在「设置 → 导出存档 JSON」备份。
- 单文件版**不读取上级 `wiki/`、不读取原助手个人库**，界面也不提供「同步原小助手」按钮。
- **导入新知识 / 新试卷：支持。** 在自习教室「导入资料」粘贴文本，或选择 `.txt/.md/.csv/.tsv/.json/.docx` 文件导入，保存后自动进入大厅自由挑战的「我的自习试卷」下拉范围。
- **导入新 Wiki（本机文件夹建库）：单文件版不支持，服务端版支持。** 浏览器限制下网页读不到本机文件夹，因此单文件版隐藏「新建 Wiki」按钮；用下方方式 B 服务端版可在自习页接入本机 Markdown/PDF 文件夹建 Wiki 并检索、出题。
- **联网获取新知识库：不支持（两版都不支持）。** 不会自动从网上抓取或订阅知识库；唯一访问外网的功能是用户主动配置的 AI 对手 / AI 讲解接口。
- 单文件版 AI 说明：AI 域名解析改由浏览器 DoH（`https://dns.google/resolve`）完成，聊天请求由浏览器 `fetch` 直连，仍走 Python `ai_bridge` 同一套 SSRF 协议与网段校验（云元数据、私网、环回拦截规则不变）与失败回退基准替身。**要求目标 AI 接口允许浏览器跨域（CORS，来源 `Origin: null`）**；不允许跨域的接口会被浏览器拦截并自动回退，不影响判分。
- 重新生成单文件（在源码根目录执行）：

```powershell
py -3.12 -B -X utf8 tools\build_single_html.py --download   # 首次从官方 CDN 下载 Pyodide 0.26.4 并校验 SHA256
# 或已有本地 Pyodide 0.26.4 六个文件时：
py -3.12 -B -X utf8 tools\build_single_html.py --pyodide-dir <目录>
```

### 方式 B（完整服务端版）：本机 Python + CMD 启动

环境要求（仅方式 B 需要）：

- **Python 3.12+**（开发与验收使用 3.12.7）。核心对战、自习做题、导入试卷、AI 代理均只用 Python 标准库；只有自习教室里的「本地 PDF 建 Wiki」功能需要 `pypdfium2==5.13.0`。
- Chrome 或 Edge（Windows 双击启动默认调用系统默认浏览器打开 `http://127.0.0.1:18768/#home`）。

启动方式（任选其一）：

1. 双击 `启动游戏.cmd`：以 `server.py --detach` 拉起完全脱离命令窗口的后台服务（不继承调用方句柄，测试或管道捕获输出时不会阻塞），就绪后打印访问地址并自动打开浏览器。
2. 双击 `启动助手.cmd`：与 `启动游戏.cmd` 内容完全相同的独立副本（保留旧文件名，方便沿用旧快捷方式）。
3. 命令行前台运行（方便看报错）：

```bat
py -3.12 -B -X utf8 server.py --open
```

常用参数与行为：

- `--port <端口>`：默认 `18768`。若该端口被非本游戏程序占用，会自动挑选 `49152–65535` 备用端口并在数据库旁写 `<db名>.<port>.port` 记录；若已有同一游戏目录+同一 DB 的实例在跑，重复启动会直接复用并打开已有地址。
- `--db <路径>`：默认 `%LOCALAPPDATA%\ExamDuel\game.db`，**与原助手 `%LOCALAPPDATA%\ExamSprint\personal.db` 完全分离**。
- `--no-open`（两个 `.cmd` 都支持）：只启动服务不弹浏览器，适合后台或测试。
- 直接双击源码包里的 `web/index.html`（`file://`）：这是服务端版的离线壳页面，会检测本机 `18768` 服务并跳回服务端地址（未启动时给出启动指引）。**想脱离服务直接双击玩，请用方式 A 的 `dist/挑战做题王-单文件版.html`。**
- **知识库目录边界**：知识库默认库只读**游戏目录内**的 `wiki/`（`server.py` 里 `WIKI = ROOT / 'wiki'`），**绝不读取项目上一级目录的 `wiki/` 或 `raw/`**，避免所在工作区的私有资料流入游戏。游戏目录内没有 `wiki/` 时不提供默认库（`libraries` 为空）；对战、自习做题与导入试卷、AI、错题等全部功能正常，自习「答后讲解」无库时降级提示暂不可用（`libraryUnavailable`），Wiki 检索显示空库说明。需要本机 Wiki 时，可在服务端版自习页「新建 Wiki」显式选择本机资料文件夹建库/接入（写入本游戏独立 DB 的 `libraries` 表）。

如需 PDF 建 Wiki 功能，建议安装依赖（或在干净 venv 中安装）：

```bat
py -3.12 -m pip install pypdfium2==5.13.0
```

## 2. 玩法与模块

### 两大模块

- **自习教室（`#study`）**：自习 iframe 完整保留试卷导入（文本/JSON/CSV/TSV/MD/DOCX）、信心标注、快练/续卷/专项/拆题/独立/模考、6 小时短时订正、错因分析、Wiki 检索与 PDF 页码回查、人工核分。iframe 全局只创建一次，切回大厅再回来草稿和 DOM 不丢；在自习里新建的试卷会自动进入大厅「我的自习试卷」对战范围。
- **做题王对战（`#battle`）**：5 题标准局（自由模式可选 3/5/8/10 题，引擎支持 3–15 题；错题复仇 1–2 题边界会自动补足题序）。判分与胜负只由本机标准答案和 `duel.py` 唯一规则决定。

### 三种「做题王」对手

1. **标准答案化身（`standard`）**：答案严格等于标准答案，落笔时间按公开基准系数生成，与玩家比速度与准确率；完全离线。
2. **AI 做题王（`ai`）**：玩家填入 OpenAI 兼容接口（`/chat/completions`），开局批量让 AI 作答，请求体**只含题型/题干/选项，不含标准答案、解析或错题历史**。本机判分；AI 答错就是答错。超时、401/429/500、坏 JSON、非法选项逐题回退到基准替身并在界面明示 `aiMeta`（`requested/answered/fallback`）。反馈期还可用「AI 讲这题」（只给补充讲解，**不改分、不改 HP、不改 revision**）。
3. **过去的我（`ghost`）**：同题复现玩家过去在对战或自习里写下的答案与用时；未见过的题按历史中位速度与平滑正确率推演。可用样本少于 3 条时明示「积累中」并不计 Elo。

### 剧情、题库、成长与错题

- **五章原创剧情「烟花与战书」**：`ch1` 自习室的熄灯铃 → `ch2` 镜面反光与草稿纸 → `ch3` 公式墙上的闪电 → `ch4` 课间百科 · 烟花换脑 → `ch5` 烟花照亮的标准答案，胜利顺序解锁；设置页可一键「解锁全部剧情章节」供评审直接体验，全通关触发烟花真结局舞台。
- **5 个内置包共 136 题**：会计与财管 `accounting_finance`（36）、速算与逻辑 `speed_logic`（28）、世界首都 `world_capital`（24）、世界国旗 `world_flag`（24，配 24 面原创 SVG 旗）、科学人文体育 `world_trivia`（24）。另可勾选自己的自习试卷或按类别筛选。
- **与工作区解耦**：已移除与特定单位业务绑定的 `flow_drill`（课堂流程与单据演练）与 `unit_classic`（原项目经典卷）两个题包，保留普通会计财管与通用常识题；不内置任何私人 Wiki 或工作区文档。所有内置题标明自编题或公开常识口径、不杜撰文号。参考 `smartestcountry.com` 仅借鉴短局、限时、多学科、Elo、旗题等机制思想，**未复制其代码、题库、文案、图标或皮肤**，也不做国家强弱排名。
- **三个灵感技能**：`1` 排除/提示（1 灵感，选项原位禁用不移位）、`2` 时间回溯（1 灵感，最多回退 6 秒）、`3` 心流爆发（3 灵感，做题王落笔放宽 30%、满分解伤害 +25%）。使用技能的题目标记辅助并降低破防收益。
- **保护性暂停**：切后台、刷新、休眠或心跳超过 8 秒未更新时自动冻结计时；回来后由玩家点击继续，不白丢时间、不按超时判错。心跳过期后服务端先在**最后一次心跳时刻**冻结计时，再把这次提交/技能/暂停当作「迟到请求」处理：本次答案**不判分、不扣血、不写请求回执**，本地输入原样保留并在界面明示「尚未生效，请重新提交」；暂停横幅会自动滚入视野，玩家能直接点到「继续作答」。
- **错题闭环**：错/漏题自动进错题本 → 可发起「错题复仇」、跨场未辅助满分标掌握 → 或一键同步为自习教室项目并自动定位。每题反馈页可「题目报错」（错项/歧义/出处过时等），设置页导出 JSON 供开发团队复核。
- **Elo 与分享**：本地 Elo（前 20 场 K=40，之后 K=16）、段位、8 枚徽章、每日 3 任务（`correct`/`speed` 两类只认**未使用辅助**的满分题，用过技能的满分不计入）；判胜统一按 KO 优先、题尽比剩余 HP 比例（`hp/hpMax`），结果页、分享文案、规则弹窗一致。

### 快捷键

- `A–J` 或选项字母：选择选项（输入框聚焦时不触发全局字母/数字快捷键）
- `Enter`：提交答案 / 在反馈页进入下一题（按钮本身有焦点时走按钮原生 click，不重复触发）
- `1` / `2` / `3`：三个技能
- `Esc` / `P`：暂停对局（弹窗打开时 `Esc` 关闭弹窗并归还焦点）

## 3. AI 接入与 Key 安全边界

- 设置页预设：OpenAI、DeepSeek、Kimi（Moonshot）与本地 Ollama，也可自定义 HTTPS Base URL。
- **SSRF 防护**：默认只允许公网 HTTPS，且解析后的所有 IP 都不得为私网、环回、链路本地或云元数据地址（含 `169.254.169.254`），拒绝 URL 内嵌用户名密码、拒绝 HTTP 重定向跟随、限制响应 ≤1MB。
- 勾选 `allowLocal`（允许本机/内网接口）后才允许私网或 `127.0.0.1` / `::1` 环回 HTTP 地址，方便本地 Ollama 与联调 mock；云元数据与链路本地地址**永远拒绝**。测试时若连接本机 mock，请勾选此项。
- **Key 存储**：默认只保存在页面内存；只有用户主动勾选「会话记忆」才写入 `sessionStorage`（关标签页即清）。**任何情况下都不写 `localStorage`、不写 SQLite、不进存档导出 JSON、不进日志或错误回显**。点「立即清除 Key」立即清空内存与 sessionStorage。
- 所有 AI 网络请求在服务端**不持有 SQLite 写事务**，并受超时（3–20 秒可调）与并发信号量（2）限制，不会卡死自习读写。
- **单文件版两段式 AI 重放**：Pyodide 中 `urllib`/`http.client` 与线程阻塞不可用，`web_runtime.py` 用「冻结时刻与随机源试跑 → 外网步骤挂起（继承 `BaseException` 的 `_Pending`）→ JS 异步取回 DNS/聊天结果 → 同一时刻与随机源重放整次请求」实现；单文件版所有 Python 调用共用一条串行队列，重放间隙不会被其他请求改库，抽到的题目与单次直连完全一致。

## 4. 目录与架构

```text
挑战做题王/                        # GitHub 仓库 exam-duel 克隆目录
├─ 游戏方案.md                      # 产品/玩法/剧情/平衡/版权方案
├─ SDD-挑战做题王.md                 # 规格驱动 + 软件设计说明（R01–R18、契约、DoD、变更记录）
├─ QA验收报告.md                    # 实测命令、通过数字、缺陷回归、截图目检、未覆盖边界
├─ README.md                        # 本文
├─ 启动游戏.cmd / 启动助手.cmd        # Windows 一键启动入口
├─ server.py                        # HTTP 服务、api_result（HTTP/单文件共用入口）、CSP/安全头、自习 Store
├─ web_runtime.py                   # 单文件版 Python 桥：复用 Store/api_result、IDBFS dirty 上报、AI 两段重放
├─ duel_service.py                  # 游戏 Store Mixin：持久化、事务、幂等、Elo/错题/任务、可选原库只读同步（默认关）
├─ duel.py                          # 纯函数对战规则与状态机（无 I/O、无时钟、可重放）
├─ question_packs.py                # 5 包 136 题、24 旗映射、5 章元数据（深拷贝只读接口）
├─ ai_bridge.py                     # OpenAI 兼容请求、SSRF 校验、JSON 提取与逐题回退
├─ engine.py / bank.py / explain.py / word_paper.py / wiki_builder.py  # 原自习引擎与导入/讲解/Wiki
├─ web/
│  ├─ index.html / duel.js / duel.css   # 游戏大厅、剧情、对战、战绩、设置（单文件版由打包器内联改写）
│  ├─ study.html / app.js / style.css / wiki.js / explain.js  # 原自习教室
│  └─ assets/                         # 10 张原创 AI 水墨 WebP（含 ASSETS.md）、24 面 SVG 旗、icon.svg
├─ tests/
│  ├─ test_duel.py / test_duel_http.py / test_duel_edge.py / test_packs.py / test_ai_bridge.py
│  ├─ test_sprint.py / test_word.py / test_explain.py / test_wiki.py / test_http.py
│  ├─ test_web_runtime.py             # 单文件 Python 桥与 AI 两段重放确定性/SSRF 单测
│  ├─ browser_duel.cjs                # 新增游戏 15 组 Chrome E2E + 性能冒烟
│  ├─ browser_single_html.cjs         # 单文件 HTML file:// 直开 5 组 E2E（含 AI mock 与刷新持久化）
│  └─ browser.cjs                     # 原自习 18 条 Chrome 回归（走 study.html）
├─ tools/build_single_html.py         # 单文件 HTML 打包器（校验 Pyodide SHA256）
├─ tools/single_html_boot.js          # 单文件浏览器引导、IDBFS 与 fetch 桥模板
├─ tools/sim_balance.py               # 固定种子胜率模拟器
└─ dist/                              # 单文件版 HTML 与完整压缩包（外发产物）
```

持久化：SQLite（`projects`、`requests`、`libraries`、`duel_battles`、`duel_profile` 等），除错题讲解缓存 sidecar `<db>.explanations.json` 外全部在独立 DB 内；所有写接口以 `key` 幂等、以 `rev`/`round` 防陈旧覆盖。

## 5. 测试与平衡模拟命令

### Python 单元/HTTP 集成测试（共 233 项）

有 `pypdfium2` 的环境直接运行：

```bat
py -3.12 -B -X utf8 -m unittest discover -s tests -v
```

或使用独立干净 venv：

```bat
py -3.12 -m venv .venv-test
.venv-test\Scripts\python.exe -m pip install pypdfium2==5.13.0
.venv-test\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -v
```

（若环境无 `pypdfium2`，直接用全局 Python 跑也只会跳过/失败于依赖 PDF 原件渲染的 3 项 Wiki PDF 测试——见 `QA验收报告.md` 的干净环境全量结果。）

### Chrome 真实浏览器测试（Playwright Core + 本机 Chrome）

测试脚本只用自写 `copyTree` 复制到系统临时目录，并使用 `--port 0` 随机高端口与临时 DB，**不触碰**真实 `18766`、`18768` 或个人数据库。

需要本机安装 Node.js（验收为 v24）与 Chrome，并能在 Node 中解析 `playwright-core`（例如 `npm i -g playwright-core` 或已有依赖目录后设置 `NODE_PATH`）：

```powershell
# 按你的实际 playwright-core 所在 node_modules 修改 NODE_PATH
$env:NODE_PATH = Join-Path $env:APPDATA 'npm/node_modules/openclaw/node_modules'
# 可选：非默认 Chrome 路径或非 py -3.12 解释器时显式指定
# $env:SPRINT_CHROME = 'C:\Program Files\Google\Chrome\Application\chrome.exe'
# $env:SPRINT_PYTHON = 'C:\Path\To\python.exe'

# 原自习教室 18 条回归（走 study.html）
node --test --test-reporter=spec tests\browser.cjs

# 游戏对战 15 组全流程 + 响应式矩阵 + 中断保护 + 性能冒烟
node --test --test-reporter=spec tests\browser_duel.cjs

# 单文件版 HTML（file:// 直开）5 组 E2E：启动、满分对战与刷新持久化、自习导入、AI 两段重放（本地 mock，不联网）
node --test --test-reporter=spec tests\browser_single_html.cjs
```

单组调试（示例只跑第 05、12 组）：

```powershell
node --test --test-name-pattern='^(05|12) ' tests\browser_duel.cjs
```

注意：请勿在 Node v24 的测试脚本中对中文路径调用 `fs.cpSync`（本机实测触发原生崩溃 `0xC0000409`），现有脚本均已使用手写 `copyTree`。

### 静态语法与平衡模拟

```powershell
node --check web\duel.js
node --check web\app.js
node --check tests\browser.cjs
node --check tests\browser_duel.cjs
py -3.12 -B -X utf8 tools\sim_balance.py 300
```

## 6. 原助手只读同步与隐私

- **默认完全关闭**：`Store.legacy_path` 默认为 `None`，**不会自动查找或读取 `%LOCALAPPDATA%\ExamSprint\personal.db`**。只有显式传入 `Store(..., legacy_path=...)` 或设置环境变量 `EXAM_DUEL_LEGACY_DB` 且目标文件存在时，`legacyAvailable` 才为 `true`、大厅/设置页才显示「只读同步」按钮；未启用时 `legacy_import` 直接返回 `{sourceFound: false, imported: 0, ...}`。
- **单文件版永不启用**：单文件版 `web_runtime` 固定以 `legacy_path=None` 建库并清除进程内 `EXAM_DUEL_LEGACY_DB`，也不渲染任何同步按钮。
- 在显式开启同步的服务端环境中，点击「同步」时只从指定的源 DB **复制 `.db`、`-wal`、`-shm` 到临时目录后只读打开**。
- 原文件的 SHA256、mtime、大小与 WAL 字节完全不变；不会改动正在运行的原助手 `18766` 服务。
- 同步内容仅限试卷项目、资料库文件夹和已导入题对应的讲解卡；**不复制进行中作答 `run` 与 `requests` 请求回执**，历史作答 `attempts` 仅作为个人记录保留并用于「过去的我」影子样本。
- 同步时会**清洗原库脏数据**：无法解析或结构不合法的作答/试卷记录会被丢弃（返回结果里的 `attemptsDropped` / `examsDropped` 给出条数），被丢弃记录在试卷索引、错题重做链与「过去的我」样本里的引用会同步剔除；`NaN`/`Infinity` 等非法数值一律置空。原库读不出来或格式不兼容时整体失败并提示「请确认原助手已关闭且文件完好」，不会写入半份数据。
- 外发产物（单文件 HTML 与压缩包）本身**不含任何个人 DB、个人讲解 sidecar、个人 Wiki、原视频/原音频、API Key、测试 `.port/.bak/__pycache__`**。

## 7. 给评审开发者的提示与已知边界

- **原创立绘平滑替换**：当前立绘与背景全部为原创 AI 水墨插画（MIT-NC 覆盖，允许非商业使用）。如需替换成自己的美术，保留 `web/assets/ASSETS.md` 中的文件名与尺寸比例（或同步修改 `.portrait-*` 的 `object-position` 类，CSP 禁止内联 `style`）即可平滑替换。
- 严格 CSP（无 `unsafe-inline`）：在 `web/duel.js` 中请继续使用 `h()` 与 `textContent`、`<progress>.value`、CSS class 控制表现，不要写 `innerHTML`、`element.style.*` 或 `onclick=` 属性字符串。
- 未做真实付费大模型扣费实测（全部以本机 mock HTTP server 与注入 transport 验证协议、超时与回退）；未做实体 iPhone/Android 真机热测（已用 Chrome 设备视口矩阵覆盖 `320×568` 至 `1440×900`）。详见 `QA验收报告.md`。
- 单文件版 `dist/挑战做题王-单文件版.html`（约 11.35 MB）已用真实 Chrome 在 `file://` 下跑通 5 组 E2E 与截图目检（`tests/browser_single_html.cjs`）。
- 完整压缩包 `dist/挑战做题王-v1.1.0.zip`（103 个文件，约 18.56 MB）已按第 6 节排除清单生成（内含单文件 HTML 与服务端版全套源码），并从**解压后的副本**重跑单文件直开与服务端启动冒烟。
