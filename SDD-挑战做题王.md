# SDD ·《挑战做题王》规格驱动开发与软件设计说明

版本 1.0 · 2026-12-25

> 本文的 SDD 同时指 **Spec-Driven Development（规格驱动开发）** 与 **Software Design Document（软件设计说明）**。沿用原项目《首版规格与验证》第 92–107 行的流程：场景 → R 编号与可观察验收 → 数据契约 → 先写失败行为测试 → 最小实现 → 缺陷补回归 → 浏览器真实入口复验。原自习模块继续遵守《首版规格与验证》，冲突处以本文对新增游戏模块的规定为准。

## 1. 系统上下文与目录所有权

- 原项目 `../考前复习突击小助手` **保持不变**；其正在运行的服务（`127.0.0.1:18766`）与个人库（`%LOCALAPPDATA%\ExamSprint\personal.db`）不受本副本启动、测试或导入影响。
- 本副本根目录：独立的 `<游戏根目录>`（文档与产物不写真实个人工作区绝对路径）。
- 本游戏默认端口 `18768`；默认数据库 `%LOCALAPPDATA%\ExamDuel\game.db`；`/health` 返回 `{'service': 'ExamDuel'}`，实例头为 `X-ExamDuel-Instance`；`instance_id` 继续绑定副本 `ROOT` 与 DB 路径。
- **与工作区解耦**：`server.WIKI = ROOT / 'wiki'`、`server.RAW = ROOT / 'raw'`，只在游戏目录内解析默认库，**绝不读取上级工作区的 `wiki/` 与 `raw/`**；目录内无 `wiki/` 时 `libraries()` 返回空库。游戏绝不修改其所在目录之外的任何知识库文件；原助手个人库默认也不读（`legacy_path=None`）。

### 1.1 技术栈与分层

- Python 3.12 标准库（`http.server` + `sqlite3` + `urllib`/`http.client` + `zipfile`），无强制第三方运行依赖；PDF 建库 OCR 依赖沿用原可选说明。
- 原生 HTML/CSS/ES2022 JavaScript（无打包器、无外部 CDN、无 Google Fonts），WebP/SVG 本地静态资产，Web Audio 合成音效。
- 依赖方向（禁止反向或循环导入）：

```text
bank.py (原有解析与确定性判分)
  ├── question_packs.py (180 道内置题、24 面 SVG 旗、5 章元数据)
  └── duel.py (纯函数对战引擎、计分、影子、技能、Elo、每日任务)

ai_bridge.py (纯校验 + OpenAI 兼容 HTTP 代理，可注入 transport)
server.py (SQLite 事务/版本/幂等、静态与 CSP、AI 非事务调用、原库只读导入、自习 Store)
  ├── web/study.html + app.js/wiki.js/explain.js/style.css (原自习 UI)
  └── web/index.html + duel.js + duel.css (游戏大厅、对战舞台、战绩、设置、自习 iframe 壳)
```

### 1.2 状态所有权

| 状态 | 权威所有者 | 浏览器职责 |
|---|---|---|
| 自习项目、轮次、草稿、模考 deadline、判分 | `engine.py` + SQLite `projects` | 渲染、输入、防抖保存、版本冲突重载 |
| 对战斗、HP、连击、灵感、技能、计时、做题王计划、结算 | `duel.py` + SQLite `duel_battles` | 乐观禁用、单调时钟平滑进度条、发送意图 |
| 玩家昵称、积分、段位、剧情解锁、错题本、徽章、历史样本、存档版本 | SQLite `duel_profile`（单行） | 只提交白名单偏好，不接受客户端指定分数/Elo |
| API Key | 页面内存（可选 sessionStorage） | 每次需调用 AI 的请求临时放入本机后端代理请求体；服务端不写库、不记日志 |
| AI 连接参数（URL/model/超时/allowLocal） | localStorage（不含 Key） | 表单持久化非敏感偏好 |
| 游戏音量/减弱动效/高对比等本地外观 | localStorage（不含隐私） | try/catch 包裹，配额失败不白屏 |

## 2. 需求编号与可观察验收

| 编号 | 需求与玩家场景 | 关键验收例 |
|---|---|---|
| R01 | 独立副本、一键启动网页游戏，不与原助手互抢端口/DB/启动项 | 原 `18766` 服务运行时本游戏仍可启动；`--open` 打开 `/#home`；重复启动复用同库实例；`service == 'ExamDuel'` |
| R02 | 顶部一级切换「对战大厅 / 自习教室 / 战绩图鉴 / 设置」，自习完整保留原功能 | 游戏大厅点自习后 iframe 加载 `/study.html`；原 18 条浏览器测试改从 `/study.html` 跑全部通过；切回游戏草稿仍在 |
| R03 | 默认大厅 30 秒可懂：蓝白少年、做题王、三种对手、5 题规则、开始挑战、去自习 | 首屏主 CTA 可见且 ≥44px；首次进入不强制看不可跳过动画；规则弹窗可开关且焦点归还 |
| R04 | 五章剧情、战前/胜/败对话、逐章解锁、一键评审解锁全部、真结局 | 通关 ch1 解锁 ch2；败北不解锁但给弱项建议；开启评审解锁后五章均可直接进入；全通关标记结局可看烟花舞台 |
| R05 | 标准答案对手严格全对、公开基准落笔时间 | 预生成 boss 答案经 `grade` 必满分；答对且用时 ≤ bossSeconds 先手破防；超时但答对仍后手破防且吃少量压迫 |
| R06 | 过去的我：同题复现过去答案与用时，其余按历史中位速度与正确率；无足够历史明示 | 同题上次错选 B，本次 boss 写 B 且本地判分相同；样本 <3 时显示积累中且本局 `rated=False` |
| R07 | AI API 驱动做题王：批量预生成、本地标准答案判分、缺失/失败逐题回退并明示 | 请求体含题干选项但不含标准答案/解析/错题历史；401/429/超时/坏 JSON/非法字母均不卡死，回退题数与标签准确 |
| R08 | AI 密钥与网络安全：Key 不落盘/不进导出/不进 DOM 文本；SSRF 防护 | localStorage 无 Key；默认拒绝私网/环回/链路本地/云元数据 IP 与非 HTTPS；勾选 allowLocal 也只允许私网/环回且永拒 `169.254.*` 与重定向 |
| R09 | 实时对局状态机、服务端时钟、输入校验、多选部分分、待复核保护 | 四选项位置固定；`hint` 排除项原位禁用不移位；`grade is None` 本回合平局不伤血；多选漏选无错项得 partial，错项 0 分 |
| R10 | 防连点/键盘竞态：同 round 重复提交、双击下一题、迟到请求不污染下一题 | 双击选项、Enter+点击同帧、同 key 重试、不同 key 带旧 `round` 的 `next` 均只生效一次；旧 `rev` 返回 409 由前端无感重载 |
| R11 | 暂停/切后台/刷新/休眠/断连保护：玩家时间不白白流失 | `visibilitychange` hidden 发送 pause；恢复可见保持暂停等玩家继续；心跳间隔 >8s 判定中断并在最后心跳时刻冻结；回溯 6s 与暂停恢复数学精确 |
| R12 | 计时边界与超时使用已保存草稿：最后时刻提交、超时 draft、网络宽限 | 纯函数 `limitMs-1` 未超时、`limitMs` 到时；超时交 `draft`；服务端超时 >limit+1500ms 后普通提交也按超时处理 |
| R13 | 胜负唯一判据、Elo 与段位、分享文本一致 | KO 优先（对方 0 且己方 >0 胜；双 0 平）；题完未 KO 比较剩余 HP 比例 `hp/hpMax`，完全相等平局；分享同时写对题数、HP 与积分变化 |
| R14 | 错题本、掌握标记、错题复仇与一键送进自习教室 | 错/漏题入本，复习局全对且非辅助标已掌握；空错题复仇给友好提示；同步自习生成/复用确定性项目并定位 iframe 项目 |
| R15 | 本机原助手试卷与资料库**只读**同步到独立 DB，隐私内容不打包 | 源 DB 与 WAL/SHM 复制到临时目录读取；源文件 hash/mtime 不变；同名不同指纹改名、同指纹复用；不复制 requests；附带的讲解卡只合并属于已导入题的卡 |
| R16 | 对战/自习分类与题源：5 个内置包共 136 题、24 面本地 SVG 旗、我的自习试卷、错题池（无 `flow_drill`/`unit_classic`） | 内置题全量经 `clean_question` 与 `grade` 满分验证；导入自习试卷的长 topic 按关键词归并到通用考点类别；图片 URL 不含国家拼音/代码 |
| R17 | 静态资源白名单、安全响应头、CSP 与同源自习 iframe 共存 | 未认证跨源 404；`..`、`%2e%2e`、反斜杠、盘符、NUL、越界符号链接均拒绝；CSP `frame-ancestors 'self'`、`X-Frame-Options: SAMEORIGIN`；无内联脚本/样式需求 |
| R18 | 战绩、段位、徽章、今日 3 任务、存档导入导出、题目报错导出、素材说明 | 导出 JSON 不含 Key；导入先预览确认、白名单清洗，坏档原子拒绝；报错可导出给开发团队；素材页说明原创 AI 水墨插画与 MIT-NC 授权边界 |

## 3. 唯一规则定义（禁止 UI/分享另写一套）

### 3.1 时间、计时与暂停

- 服务端时间统一为 Unix 毫秒整数 `now_ms`。纯函数测试显式传入 `now_ms`；HTTP 层取 `int(time.time() * 1000)`。
- 浏览器进度动画基准：`snapshot.serverNowMs + (performance.now() - snapshotPerfNow)`，若 `paused` 则用 `pausedAtMs` 冻结；每次动作返回重新对齐，不在浏览器内自判分数。
- `round.openedMs` 为本题逻辑起点；`elapsedMs = max(0, effectiveNow - openedMs)`，未暂停时 `effectiveNow = now_ms`，暂停时 `effectiveNow = pausedAtMs`。
- 暂停：`pausedAtMs = now_ms`；恢复：`round.openedMs += max(0, now_ms - pausedAtMs)`，`pausedAtMs = None`。因此剩余时间不受暂停时长影响。
- `limitMs`：由 `question_limit_ms(q, assist, difficulty)` 给出；`assist == 'untimed'` 时为 `None`（无倒计时、无超时失败、答对无先手速度惩罚），其余见 3.2。
- 心跳：浏览器在 `phase == 'question' and !paused` 时每 3 秒调用 `duel_ping`；服务端只更新 `duel_battles.heartbeat_ms`，不改 `revision`、不写 `requests`。`load/bootstrap` 或任何对战写操作进入前，若未暂停且 `now_ms - heartbeat_ms > 8000`，执行中断恢复：在 `max(openedMs, min(now_ms, heartbeat_ms))`（有 `limitMs` 时再不超过 `openedMs + limitMs`）处置 `pausedAtMs`，`pauseReason = '连接中断保护'`。若 `pagehide` 已发出 `duel_pause` 成功，则以服务端已暂停为准。
- **心跳/迟到暂停例外（v1.0.2）**：
  - `duel_ping` 本身也要先判中断恢复：读整行拿 `phase/payload/revision/heartbeat_ms`，`recover_interruption` 为真则 `_save_battle(..., bump=True)` 冻结并返回，**不刷新** `heartbeat_ms`；只有未过期才更新心跳。
  - `duel_pause` 同样先 `recover_interruption`：命中时把 `pauseReason` 追加 `· 请求迟到：<客户端 reason>`（截 80 字），不再执行 `duel.pause`，因此冻结点始终落在最后一次心跳而不是迟到的请求到达时刻。
  - 写操作（`duel_submit`/`duel_skill`/`duel_draft`）命中中断恢复时返回 `recoveredPause: True`，本次请求**不执行、也不写 `requests` 回执**（避免留下未执行请求的假回执），前端保留本地作答并明示「尚未生效，请重新提交」。

### 3.2 题目时限与做题王落笔参数

难度表 `DIFF_META`：

| key | 中文 | `timeFactor` | `bossRatio`（标准落笔占限时比例） | `bossPower` | 默认 `oppRating` | 默认 boss HP |
|---|---|---|---|---|---|---|
| `easy` | 轻松 | 1.20 | 0.88 | 12 | 1080 | 85 |
| `normal` | 标准 | 1.00 | 0.78 | 14 | 1220 | 100 |
| `hard` | 高手 | 0.86 | 0.68 | 16 | 1380 | 110 |
| `expert` | 巅峰 | 0.74 | 0.58 | 18 | 1540 | 120 |

`question_limit_ms(q, assist, difficulty)`：
- 先算 `rawSec = q['seconds'] * DIFF_META[difficulty]['timeFactor']`。
- 题型上下界：单选/判断 `[10, 60]`，多选 `[14, 70]`，填空 `[15, 60]`，简答 `[45, 120]`（秒）。先按上下界夹住再乘辅助系数。
- `assist == 'standard'` → `int(sec * 1000)`；`relaxed` → `int(sec * 1.6 * 1000)`；`untimed` → `None`。结果保证正整数毫秒。

做题王有效落笔秒数 `effectiveBossSeconds = plan['seconds'] * (1.3 if round['flowActive'] else 1.0)`。前端 Boss 进度 `<progress>` 值为 `min(1, elapsedMs / (effectiveBossSeconds*1000))`。

### 3.3 玩家得分与统一交锋矩阵

- `score, hits = bank.grade(q, value)`。
- **待复核保护**：`score is None` → `outcomeKind='ungraded'`，双方伤害均为 0，HP 不变，连击不变，灵感不变，`stats['ungraded'] += 1`，不计入错题本与历史样本；feedback 中仍展示 `reference/note/source` 并提示「本题触发人工复核条件，本回合平局不伤血」。排位局（`rated=True`）根本不选简答，所以排位不会出现未判分题。
- 以下 `mult = 1.25 if round['flowActive'] else 1.0`；辅助作答（`round['assisted']`）不享受速度分，仅降低基础破防伤害。
- `playerRatio = score / points`：

| 情形 | `outcomeKind` | 对做题王伤害 | 对玩家伤害 | 连击 / 灵感 / bossStreak |
|---|---|---|---|---|
| 满分，未辅助，非 untimed，且 `elapsedMs <= effBossSeconds*1000` | `fast_win` | `round((20 + min(comboBefore,5)*2 + speedBonus) * mult)`，`speedBonus = round(8 * max(0, 1 - elapsedMs/limitMs))` | 0 | combo+1；focus+1（上限 5）；bossStreak=0；`fastWins+1` |
| 满分，辅助作答（优先标 `assisted_win`），或慢于 boss / untimed（标 `slow_win`） | `assisted_win` / `slow_win` | `round((12 if 辅助 else 14) * mult)` | 仅当未辅助、非 untimed 且慢于 boss 时 `max(3, round(bossPower*0.35))`，否则 0 | combo+1；focus+1；bossStreak=0 |
| 部分分 `0 < score < points`（如多选漏项） | `partial` | `round(12 * (score/points) * mult)` | boss 满分时 `max(5, round(bossPower*0.5))`，否则 4 | combo=0；focus 不变；bossStreak=0；`partial+1` |
| 0 分或超时 | 超时 `timeout`；boss 也未满分 `both_wrong`；否则 `wrong` | 0 | `round((bossPower*(1.25 if 超时 else 1) + min(bossStreakBefore,4)*2) * (0.5 if boss也未满分 else 1.0))` | combo=0；focus 不变；bossStreak+1；`wrong+1`（超时另 `timeout+1`） |

- 结算上限：双方 HP 始终夹到 `[0, hpMax]`；`focus` 夹到 `[0, 5]`。
- `correctFull` 统计所有满分题（含辅助满分），`assisted` 统计辅助作答次数（不论得分）。所有伤害只用本节矩阵计算，保证唯一事实来源。

### 3.4 胜负、Elo、错题掌握的唯一函数

- 终局只在 `phase == 'feedback'` 调用 `advance` 时进入 `phase == 'finished'`（保留最后一题解析反馈；当 `playerHp<=0 or bossHp<=0 or roundIndex+1==len(questions)` 时 feedback `willEnd=True`）。认输 `concede` 直接从非结束状态进入 `finished`。
- `judge_outcome(s)` 唯一判胜：
  - `concede` 非排位 → `'retreat'`；排位认输 → `'lose'`（正常负场 Elo，不加倍惩罚）。
  - `bossHp <= 0 and playerHp > 0` → `'win'`；`playerHp <= 0 and bossHp > 0` → `'lose'`；双方均 `<=0` → `'draw'`。
  - 其余（题组耗尽双方都存活）：比较四舍五入到 6 位小数的 `playerHp / playerHpMax` 与 `bossHp / bossHpMax`，大者胜、小者负、相等 `'draw'`。
- 结果页、剧情判断、Elo、徽章、分享文案只读 `result` / `outcome`，禁止前端重新计算胜负。
- Elo（起始 `1200`）：
  - 期望胜率 `E = 1 / (1 + 10 ** ((opponentRating - rating) / 400))`；实际分胜 1 / 平 0.5 / 负 0。
  - `K = 40 if ratedGames < 20 else 16`；`delta = clamp(round(K * (actual - E)), -K, K)`；胜至少 `+1`，负至多 `-1`；新分 `max(100, rating + delta)`。
  - 段位 `rank_title(rating)`：`<1100` 错题新手；`1100–1249` 自习起步；`1250–1399` 规则熟手；`1400–1549` 解题强手；`1550–1699` 抢答专家；`>=1700` 做题王挑战者。
  - `rated=True` 仅当：`assist=='standard'`、`mode in ('story','free')`、`len(questions)>=5`、所有题 `eligibility(q, rated=True)==''`、且 `opponentMode != 'ghost' or ghost['ready']`。不满足时 `unratedReason` 给出具体中文原因（练习/宽松限时/无压练习/错题复仇/题数不足 5/含需复核简答/历史样本不足）。
- 错题本 mastery：错题进入 `wrongBook[uid]`；在**另一场对战**（`battleId != entry.lastBattleId`）中未辅助满分答对，则 `mastered=True`、记录 `masteredAt`。`wrongBook` 按 `lastAt` 降序最多保留 500 条，超出淘汰最旧记录。

## 4. `duel.py` 纯函数契约（独立开发严格按此签名）

模块仅导入标准库与 `bank`（`grade, checked_choice, choice, normalize, LABELS`）。不读写 SQLite、不调网络、不读系统时钟（时间一律参数传入）。**所有修改型函数先完成全部校验，再修改 `s`；抛 `ValueError` 时入参 `s` 必须保持不变**（测试用 `copy.deepcopy` 比对）。

常量与签名：

```python
VERSION = 1
OPPONENT_MODES = ('standard', 'ai', 'ghost')
ASSIST_MODES = ('standard', 'relaxed', 'untimed')
DIFFICULTIES = ('easy', 'normal', 'hard', 'expert')
SKILLS = ('hint', 'rewind', 'flow')
DIFF_META = {...}  # 按 3.2 表

def question_uid(q: dict) -> str: ...
    # sha256(json.dumps([type,stem,options,answer,source], ensure_ascii=False).encode()).hexdigest()[:24]
def canonical_answer(q: dict) -> str: ...      # 填空取 answer.split('~')[0].strip()，其余 q['answer']
def display_answer(q: dict) -> str: ...        # 填空把 ~ 替换为 ' / '，其余 q['answer']
def standard_answer(q: dict) -> str: ...
    # 返回经 grade 验证必得满分的字符串；无法做到抛 ValueError
    # 有 rubric 时优先 '。'.join(step['accept'][0] for step in rubric)，再试 q['answer']；其余用 canonical_answer
def eligibility(q: dict, allow_rubric: bool = False, rated: bool = False) -> str: ...
    # 返回 '' 表示可入对战池，否则中文原因；检查 dict/type/stem/options/answer 与 standard_answer 可满分
    # 简答只有 allow_rubric 且非 rated 且有 rubric 才可；填空需非空 answer；选择/判断需非空 answer
def public_question(q: dict) -> dict: ...
    # {uid,type,topic,category,points,stem,options,partial,seconds,flag}
    # category=q.get('category') or q['topic']；flag 仅当匹配 ^[0-9a-f]{12}$ 否则 ''
    # 绝不包含 answer/note/source/rubric
def question_limit_ms(q: dict, assist: str = 'standard', difficulty: str = 'normal') -> int | None: ...
def wrong_answer(q: dict, rng) -> str: ...     # 返回合法且经 grade < points（非 None）的干扰答案
def ghost_profile(samples: list[dict]) -> dict: ...
    # samples 元素: {uid, answer, seconds(float|None), score(int|None), points, atMs(int), assisted(bool)}
    # 返回 {sampleCount, accuracySamples, medianSeconds, accuracy, byQuestion:{uid:{answer,seconds,atMs}}, ready}
    # 有效速度样本：非 assisted 且 1 <= seconds <= 600；medianSeconds 为其 statistics.median
    # accuracy 用非 assisted 且 score 非 None 样本做拉普拉斯平滑 (fullCorrect+1)/(n+2)，夹 [0.3, 0.95]
    # byQuestion 取每个 uid atMs 最新的非 assisted 样本；ready = (len(byQuestion) >= 3 or sampleCount >= 3)
def new_battle(config: dict, questions: list[dict], ghost: dict, now_ms: int, ai_moves: dict | None = None) -> dict: ...
    # config 支持 id, mode('story'|'free'|'revenge'), chapterId, chapterTitle, sourceLabel, scopeLabel,
    # opponentMode, assist, difficulty, seed(int), boss({name,hp,power,speedRatio,rating} 可选覆盖)
    # 校验 3 <= len(questions) <= 20；rated 候选时所有题必须满足 eligibility(q, allow_rubric=False, rated=True)==''，
    # 非 rated 且 allowRubric 时简答才可有条件入池（config 可带 allowRubric bool 默认 False；rated=True 时若题池含简答直接抛 ValueError）
    # seed 用 random.Random(seed) 局部实例预生成全部 plans（含每题 bossAnswer/seconds/source/label/aiFallback）
    # 玩家 hpMax=100，focus=2，maxFocus=5，roundIndex=0，phase='question'，history=[]，log=[]，stats 全 0
    # ai_moves 以 question_uid(q) 为键：{'answer': str, 'seconds': float|None}
def effective_boss_seconds(s: dict) -> float: ...
def effective_elapsed_ms(s: dict, now_ms: int) -> int: ...
def is_timed_out(s: dict, now_ms: int) -> bool: ...  # phase=='question'、未暂停、limitMs 非 None 且 now_ms-openedMs >= limitMs
def view(s: dict, now_ms: int) -> dict: ...
    # 纯读不改 s。返回安全快照（不含答案/note/source/rubric 于未结算题，不含未来 plans，不含当前未结算 bossAnswer）：
    # version,id,phase,paused,pauseReason,serverNowMs,mode,chapterId,chapterTitle,sourceLabel,scopeLabel,
    # opponentMode,assist,difficulty,rated,unratedReason,opponentRating,ratingBefore,
    # playerHp,playerHpMax,bossHp,bossHpMax,bossName,focus,maxFocus,combo,maxCombo,bossStreak,
    # roundIndex,totalRounds,question(public_question),history(已结算轮安全摘要),feedback(当前反馈或None),log(末8条),
    # roundState: {
    #   openedMs,limitMs,elapsedMs,remainingMs,deadlineMs(=openedMs+limitMs 或 None),bossSeconds(有效秒),
    #   bossProgress(0..1),draft,hidden(list[int]),hintText,assisted,hintUsed,rewindUsed,flowActive,
    #   bossSource,bossSourceLabel,aiFallback,canHint,canRewind,canFlow,canAct(phase=='question' and not paused)
    # },
    # result: None 或 {outcome,outcomeLabel,headline,summary,advice(list[str]),ratingBefore,ratingAfter,ratingDelta,
    #                  rated,unratedReason,perfect,correctFull,totalRounds,stats,maxCombo,durationSec,
    #                  shareText,forfeit}
    # shareText 同时写对题数、HP 百分比与积分变化；perfect = totalRounds>0 and correctFull==totalRounds and assisted==0
def draft(s: dict, answer, now_ms: int) -> dict: ...
    # phase=='question'、未暂停；str<=1000 字；若为选择/判断且非空，须是合法子集字母（多选允许部分字母草稿），单选草稿最多1个合法字母
def submit(s: dict, answer=None, now_ms: int = 0, timeout: bool = False, client_elapsed_ms=None, expected_round=None) -> dict: ...
    # 若 expected_round is not None and expected_round != s['roundIndex']：直接原样返回 s（陈旧重复提交）
    # 若 phase=='feedback' 且 expected_round == s['roundIndex']：原样返回 s（同题重复交卷幂等）
    # phase=='finished'：原样返回 s；其他非法阶段抛 ValueError
    # paused 抛 ValueError；timeout=True 且未到时抛 ValueError
    # 超时取值：优先显式 answer（非 None 时），否则 round['draft']；非超时超过 limitMs+1500ms 用 draft 判超时
    # 选择答案经 checked_choice 规范化；填空/简答 <=1000 字；判分按 3.3 矩阵；设置 feedback，phase='feedback'
def skill(s: dict, name: str, now_ms: int) -> dict: ...
    # hint: focus>=1, 未 hintUsed -> focus-1, hintUsed=True, assisted=True。
    #   单选：按选项顺序最多隐 2 个非正确答案 index；多选：最多隐 1 个错项；判断/2 选项单选/填空：hidden=[]，hintText 取 q['note']（空则通用线索）
    #   单选/多选同时给简短提示文本（如「已排除 N 个干扰项，本题按辅助作答计」）。hidden 保持原 options 下标。
    # rewind: limitMs 非 None, focus>=1, 未 rewindUsed -> delta=min(6000,当前elapsedMs)，openedMs+=delta，focus-1，rewindUsed=True
    # flow: focus>=3, 未 flowActive -> focus-3，round['flowActive']=True（仅当前题有效，下题重开为 False）
def pause(s: dict, now_ms: int, reason: str = '手动暂停') -> dict: ...     # 仅 question 阶段；幂等；feedback/finished 状态调用原样返回不报错（便于切后台保护）
def resume(s: dict, now_ms: int) -> dict: ...                             # 仅 question 且已暂停；openedMs 平移；未暂停幂等原样返回
def recover_interruption(s: dict, now_ms: int, last_heartbeat_ms: int) -> bool: ... # 修改 s 时返回 True，无需恢复 False；仅未暂停 question 且 now-last>8000
def advance(s: dict, now_ms: int, expected_round=None) -> dict: ...
    # 陈旧 expected_round != s['roundIndex'] 或 phase=='finished' 原样返回；phase!='feedback' 抛 ValueError
    # 若最后一题或任一方 HP<=0：算 outcome、填 result、phase='finished'、finishedAtMs=now_ms
    # 否则 roundIndex+1，用已存 plans[roundIndex] 开新 round（hidden/hint/assisted/rewind/flow 全重置），round.openedMs=now_ms
def concede(s: dict, now_ms: int) -> dict: ...  # 幂等；按 3.4 置 retreat 或 lose 并进入 finished
def judge_outcome(s: dict) -> str: ...          # win/lose/draw/retreat
def elo_delta(rating: int, opponent_rating: int, outcome: str, rated_games: int) -> int: ...
def rank_title(rating: int) -> str: ...
def daily_tasks(events: list[dict], day_str: str, extra: dict | None = None) -> list[dict]: ...
    # 本地日期 YYYY-MM-DD 校验；按 date.toordinal() 从 6 个模板固定选 3 个不重复任务：
    # play(完成2场), correct(满分答对5题), win(获胜1场), speed(3秒内满分3次), study(自习完成3题,取 extra['study'] 或 events 中 kind=='study' 的 count 合计), skill(使用技能2次)
    # events 固定字段 {date:'YYYY-MM-DD', kind:'submit'|'skill'|'finish'|'study', full?:bool, elapsedMs?:int, outcome?:str, count?:int}
    # 返回 [{'id','label','progress','target','done'(bool)}]，progress 夹到 [0,target]
```

`plans[i]` 生成细则（`new_battle` 内部）：
- `limitSec = (limitMs or int(clamp(q.seconds, 10, 60)*1000)) / 1000`（untimed 用参考秒夹住做落笔标尺但不限时）。
- `standard`：`answer = standard_answer(q)`，`seconds = limitSec * clamp(boss.speedRatio or 1.0, 0.6, 1.4) * DIFF_META[difficulty]['bossRatio']`，`source='standard'`，`label='标准答案化身'`。
- `ai`：从 `ai_moves` 按 `uid` 取 `answer`；对选择/判断用 `checked_choice` 规范化，填空非空 `strip()`；调用 `grade(q, ans)` 必须为数值（非 None）才接受。`seconds` 若有限数字夹到 `[limitSec*0.3, limitSec*0.95]`，缺省 `limitSec*0.8`；`source='ai'`，`label='AI 作答'`。无效或缺失时走基准回退：`accuracy=0.68` 用局部 rng 抽 full/`wrong_answer`，时间 `limitSec*0.85` 乘 `0.9~1.1` 抖动并夹到 `[limitSec*0.3, limitSec*0.95]`，`source='ai-fallback'`，`label='AI 回退基准替身'`，`aiFallback=True`。
- `ghost`：
  - `ghost['byQuestion']` 有该 `uid` 且答案可判为数值（填空允许任意字符串含空串直接 `grade`）：`answer` 原样用，`seconds` 若有效夹到 `[limitSec*0.2, limitSec*0.98]`，否则用历史中位或 `limitSec*0.85`；`source='ghost-replay'`，`label='复现你的历史作答'`。
  - 否则 `ghost['ready']`：按 `ghost['accuracy']` 用局部 rng 决定标准满分答案或 `wrong_answer`；时间 `medianSeconds`（为空时 `limitSec*0.85`）乘 `rng.uniform(0.85,1.15)` 夹到 `[limitSec*0.3, limitSec*0.98]`；`source='ghost-pace'`，`label='按你的历史均速推演'`。
  - 未 ready 且无同题记录：`accuracy=0.65` 基准替身，时间 `limitSec*0.88`，`source='baseline-shadow'`，`label='新手基准影子（样本不足）'`。
- `flowActive` 只在运行时改变 `effective_boss_seconds`，预生成 `plan.seconds` 存基础秒数即可。
- `stats` 初始键：`correctFull, assisted, partial, wrong, timeout, ungraded, fastWins, under3s` 全 0。满分非辅助且 `elapsedMs < 3000` 时 `under3s+1`。
- `feedback` 字段至少包含：`questionUid, playerAnswer, playerScore, points, timedOut, assisted, elapsedMs, bossAnswer, bossScore, bossSeconds, bossSource, bossSourceLabel, outcomeKind, headline, damageToBoss, damageToPlayer, playerHpBefore, playerHpAfter, bossHpBefore, bossHpAfter, combo, focus, reference(display_answer), note, source, rubric(list), hits, willEnd`。

## 5. 题库 `question_packs.py` 契约

```python
def packs() -> list[dict]: ...
    # 每个: {'id','title','subtitle','scopeLabel','icon','tags':[str], 'questions':[full q]}（返回深拷贝，外部修改不污染缓存）
def pack_catalog() -> list[dict]: ...
    # 不含 answer/note/source：{id,title,subtitle,scopeLabel,icon,tags,questionCount,categories:[{name,count}],ratedCount}
def get_questions(pack_ids=None, categories=None) -> list[dict]: ...  # 深拷贝；pack_ids None 表示全部包；categories 过滤 q['category']
def get_pack(pack_id: str) -> dict: ...      # 单包完整信息（含 questions 深拷贝），未知 id 抛 ValueError
def chapters() -> list[dict]: ...            # 固定 ch1..ch5，深拷贝
def normalize_topic(topic: str) -> str: ...  # 个人试卷杂乱 topic 归并：工会与党建经费 / 税费与申报 / 采购与维修 / 预算编制 /
                                            # 教育收费与价格 / 报销与票据 / 会计职责与内控 / 资产与装备 / 精简主题(<=16字)
```

### 5.1 固定包 ID 与精确题数（合计 136）

> 解耦变更：移除 `flow_drill`（校园财务演练）与 `unit_classic`（原项目演练卷），不携带特定单位演练设定与历史卷，保留普通会计财管与通用常识题。

| `packId` | 标题 | 题数 | 内容约束 |
|---|---|---|---|
| `accounting_finance` | 会计与财管基础 | 36 | 会计等式、借贷、权责发生制、折旧、边际贡献、本量利、复利现值/终值、比率、预算与财务概念；数值自含可复算，source 标「会计与财管基础自编题（非真题）」 |
| `speed_logic` | 速算与审题逻辑 | 28 | 百分比、单位、数列、条件逻辑、限定词与排除法；source「速算与逻辑自编题」 |
| `world_capital` | 首都与环球地理 | 24 | 首都、邻国、大洲大洋、地形河流海峡等稳定常识，中文规范国名，source 标公开地理常识核对（不杜撰文号） |
| `world_flag` | 旗帜速认 | 24 | 24 面指定国家/地区旗帜本地原创 SVG，题目 `type='单选'`，4 个中文国家名选项，`flag` 为 12 位小写 hex 哈希代号，题面如「观察旗帜，它属于哪个国家？」，`source='公开国旗几何规范原创绘制（常识核对）'` |
| `world_trivia` | 科学·历史·体育通识 | 24 | 科学 8、历史 8、体育 8（共 24），选稳定无争议常识，source 分别标科学/历史/体育公开常识自编题 |

- 所有题调用 `bank.clean_question` 后附加 `uid`、`category`、`flag`（非旗题 `''`）、`difficulty`（1–3 int）。136 题全部为带非空 `answer` 的客观/填空题（单选 89、判断 19、多选 14、填空 14），无 rubric 简答题。
- 每题 `note` 给 15–90 字解析或审题口诀，`points` 统一设 10（14 道多选 `partial=4`，其余 `partial=0`）；`seconds` 贴合节奏（判断/单选/多选/填空均在 15–40 秒区间）。
- 禁止选项重复、正确答案不在 `A..` 范围内、多选 `partial` 大于等于满分、两个选项含义相同造成双解。`bank.clean_question` 要求填空等价答案以 `~` 分隔且每个等价项 `grade` 都得满分。

### 5.2 旗帜清单与文件

国家 24 个：法国、德国、意大利、日本、中国、加拿大、英国、美国、韩国、瑞士、瑞典、挪威、芬兰、丹麦、比利时、爱尔兰、荷兰、俄罗斯、乌克兰、波兰、印度尼西亚、希腊、奥地利、捷克。

- 用 Python 脚本确定性生成 `web/assets/flags/<hash12>.svg`，hash12 = `sha256('exam-duel-flag:' + 中文国名.encode('utf-8')).hexdigest()[:12]`。文件名不含国家代码。
- SVG 几何按各国官方旗帜比例与色带准确绘制，viewBox 标准（瑞士正方形 `0 0 400 400`，其余 `0 0 600 400`；加拿大枫叶用清晰对称多边形；美国 13 条纹 + 9 行交错 50 星；韩国太极两仪与四组卦条；中国大星在左上方、四小星拱卫且各小星一个尖角指向大星中心）。无 `<script>`、无外链 `href`、无文字标注。根元素含 `xmlns="http://www.w3.org/2000/svg"`。
- 正确选项位置在 4 个选项中确定性轮换/散布，不能永远 A；干扰项优先同洲或相似配色国家以增加辨识难度。

### 5.3 五章元数据

`chapters()` 返回固定 5 项，字段：
`id('ch1'..'ch5'), index(1..5), title, subtitle, packIds(list), categories(None 或 list), count(5), difficulty('easy'|'normal'|'hard'), boss({'name':'做题王','hp':85..125,'power':11..16,'speedRatio':1.0 左右,'rating':1100..1580}), unlockRequires(None 或前一章 id), intro(list[{'speaker','side'('girl'|'boss'|'narrator'),'text'}] 3~4 句), winLines(2 句), loseLines(2 句), rewardTitle`。
- `ch1`：`packIds=['speed_logic']`，`difficulty='easy'`（「自习室的熄灯铃」，boss HP 85）。
- `ch2`：`packIds=['accounting_finance']`，`difficulty='normal'`（「镜面反光与草稿纸」，boss HP 95）。
- `ch3`：`packIds=['accounting_finance','speed_logic']`，`difficulty='normal'`。
- `ch4`：`packIds=['world_capital','world_flag','world_trivia']`，`difficulty='normal'`（「课间百科 · 烟花换脑」）。
- `ch5`：全部 5 包混合，`difficulty='hard'`，boss HP 125。
- 每句台词原创，30–75 字，呼应遮光看烟花、镜面反射、关灯复盘错题、烟花和解，但**不出现「大阪/春日步/阿滋漫画大王」等原作角色名，也不照搬原 MV 字幕长句**。片尾不提「30%」。

## 6. AI 代理 `ai_bridge.py` 契约

仅标准库。所有网络/格式异常抛 `AIError`（继承 `ValueError`），消息为中文用户可读且已脱敏；绝不把 API Key 写进异常文本。

### 6.1 函数签名

```python
class AIError(ValueError): ...

def validate_config(cfg: dict, resolver=None) -> dict: ...
    # 返回规范化 {baseUrl, endpoint, apiKey, model, timeoutSec, allowLocal}
    # baseUrl 必填 str 8..300；默认必须 https://；allowLocal=True 时允许 http:// 仅当目标解析 IP 全为 loopback/private
    # 永远拒绝：用户信息(user:pass@host)、非 http(s) scheme、fragment、link-local(169.254.0.0/16, fe80::/10)、
    #           unspecified(0.0.0.0/::)、multicast、reserved、云元数据地址；DNS 解析任一 IP 违规即拒
    # allowLocal=False 时，除 scheme 必须 https 外，解析 IP 若为 loopback/private 也拒绝（防 DNS 重绑定到内网）
    # endpoint 规范化：baseUrl 去尾 '/'；若以 '/chat/completions' 结尾直接用；否则追加 '/chat/completions'（支持 /v1 与根路径）
    # apiKey 可选，长度 <=512，禁止 \r \n（防 Header 注入）；model 必填 1..120 且无控制字符；timeoutSec 数值 3..20 默认 12
    # resolver 可注入：callable(host, port) -> list[str]（IP 字符串列表）；默认 socket.getaddrinfo 解析去重

def generate_moves(cfg: dict, questions: list[dict], transport=None, resolver=None) -> tuple[dict, dict]:
    # questions: 完整内部 q（函数内部只提取 type/stem/options 及 uid->token 'q1','q2'...）
    # 返回 (moves_by_uid, meta)
    # moves_by_uid: {uid: {'answer': str, 'seconds': float|None}}
    # meta: {'requested': N, 'answered': M, 'fallback': N-M, 'reason': ''或安全原因}
    # 发送 prompt 绝不包含 q['answer']/note/source/rubric/玩家昵称/历史错题；只给 key(token), type, stem(截1500字), options(每项截200字)
    # 要求模型仅返回 JSON {"answers":[{"key":"q1","answer":"A","seconds":12.5}, ...]}，判断用 对/错，多选用字母如 AC，填空简短精确
    # 输出解析支持纯 JSON、```json 围栏、前后带少量说明文字（扫描 '{' 用 json.JSONDecoder().raw_decode 找到含 answers list 的对象）
    # 未知 key、重复 key 取首个合法、超长 answer(>300字)丢弃；选择/判断用 checked_choice 验证，非法项跳过并计 fallback
    # 网络或整体格式失败时不抛出导致开局中止？约定：validate_config 失败或 generate_moves 内部抛 AIError 由 Store 捕获后整局回退；
    # generate_moves 自身在 HTTP/解析彻底失败时抛 AIError，在仅部分 answers 非法时返回合法子集并在 meta 计数。

def test_connection(cfg: dict, transport=None, resolver=None) -> dict:
    # 发送最小测试 messages（不要题库内容）：要求回复 {"ok":true}，max_tokens=16；返回 {'ok': True, 'model': model, 'latencyMs': int}
    # transport 可注入，方便无付费测试。

def explain_answer(cfg: dict, q: dict, player_answer: str, transport=None, resolver=None) -> str:
    # 仅在用户答后主动点击时调用：发送本题题干/选项、玩家答案、题库参考答案，要求 <=150 字通俗讲解、若与参考答案有分歧只提示核对不要声称改判
    # 返回纯文本 strip 后 <=1200 字；空文本或异常抛 AIError。
```

### 6.2 默认 HTTP transport 安全规则与 transport 注入接口

- `transport` 注入协议：`transport(endpoint, headers, payload, timeout_sec, max_bytes) -> dict`（返回解析后的 JSON dict，或者为便于测试允许返回 HTTP 响应映射？固定为返回已解析 JSON dict；真实默认 transport `_http_json(endpoint, headers, payload, timeout_sec, max_bytes)` 负责 HTTP 状态与字节上限）。若 mock transport 抛 `AIError` 原样上抛。
- 默认 transport 使用 `urllib.request` + 自定义 OpenerDirector：**禁止自动跟随 30x 重定向**（自定义 `HTTPRedirectHandler.redirect_request` 返回 `None`，30x 变 `HTTPError` 后统一映射为 `AIError('AI 接口不允许跳转地址')`）。
- 请求 JSON 最小兼容字段：`{'model': model, 'messages': [...], 'max_tokens': max_tokens}`（不加 `temperature` 或 `response_format` 以兼容推理模型和本地 Ollama）。Header：`Content-Type: application/json`；`apiKey` 非空时加 `Authorization: Bearer ...`。
- 响应体上限 `max_bytes=1_000_000`（多读 1 字节判断超限，超限报 `AIError('AI 返回内容过大')`）；连接与读取超时 `timeoutSec`。
- HTTP 401/403 → `API 密钥或接口权限不正确`；429 → `AI 请求过于频繁或额度不足`；30x → 禁止跳转；超时/socket timeout/URLError reason timeout → `AI 响应超时`；其它非 200 → `AI 服务返回 HTTP <code>`（不把原始 HTML 错误体拼进用户消息）。所有异常文本用 `.replace(apiKey, '***')` 脱敏。
- 解析 `data['choices'][0]['message']['content']`：字符串直接用；若为 list，拼接其中 dict 的 `text` 字段；否则报 `AIError`。外层 data 非 dict 也报 `AIError`。

## 7. SQLite 与 Store 扩展

### 7.1 数据库隔离与表结构

`Store.__init__(self, path, ai_explainer=None, legacy_path=None, ai_transport=None)` 新增可选参数（保持原有前两个位置参数兼容）：
- `path`：游戏 DB 路径；`self.legacy_path` **默认为 `None`**：仅当显式传入非空 `legacy_path` 或设置了环境变量 `EXAM_DUEL_LEGACY_DB` 时才设为对应 `Path`，**不再默认回退到 `%LOCALAPPDATA%\ExamSprint\personal.db`**。单文件版 `web_runtime.store()` 固定传 `legacy_path=None` 并 `os.environ.pop('EXAM_DUEL_LEGACY_DB', None)`。
- 除原 `projects`、`requests`、`libraries` 外，创建：
  - `duel_battles(id TEXT PRIMARY KEY, phase TEXT NOT NULL, revision INTEGER NOT NULL, start_key TEXT UNIQUE, payload TEXT NOT NULL, heartbeat_ms INTEGER NOT NULL, updated_ms INTEGER NOT NULL)`
  - `duel_profile(id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, payload TEXT NOT NULL, updated_ms INTEGER NOT NULL)`，首次无行插入 `default_profile()`
  - `question_reports(id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT NOT NULL, category TEXT NOT NULL, detail TEXT NOT NULL, stem TEXT NOT NULL, reference TEXT NOT NULL, battle_id TEXT, created_ms INTEGER NOT NULL)`
  - 索引 `CREATE INDEX IF NOT EXISTS idx_duel_battles_updated ON duel_battles(updated_ms DESC)`。
- 清理：插入新对局后删除 `phase='finished'` 且不在最近 80 场完成局之内的旧 `duel_battles` 行（未完成局永不清理）。

### 7.2 默认档案 `default_profile()` 与清洗

字段（`version=1`）：
```
nickname='小舟', rating=1200, ratedGames=0,
ratingHistory=[{'at': ms, 'rating': 1200}],
stats={'played':0,'won':0,'lost':0,'drawn':0,'correctFull':0,'totalScored':0,'maxCombo':0,'perfectWins':0},
story={'seen':{}, 'unlockedChapter':1, 'cleared':{}, 'endingSeen':False, 'unlockAll':False, 'skipDialogue':False},
wrongBook={},   # uid -> {uid, q(完整题快照含答案解析), origin:{kind,packId/projectId}, wrongCount,lastAnswer,lastAt,lastBattleId,mastered,masteredAt}
runs=[],        # 最近 20 场 {id,at,mode,opponentMode,sourceLabel,outcome,rated,rounds:[{uid,answer,seconds,score,points,assisted}]}
samples=[],     # 最近 600 条历史作答样本 {uid,answer,seconds,score,points,atMs,assisted}（仅正常结算的计分题）
events=[],      # 最近 400 条今日任务事件 {date(本地YYYY-MM-DD), kind, full?, elapsedMs?, outcome?, count?}
badges={},      # badgeId -> unlockedAtMs
preferences={'instantSubmit':False,'sound':True,'volume':0.5,'reducedMotion':False,'highContrast':False},
recovered=False
```
- 读取时做字段级白名单修复（类型不对、NaN/inf、越界数值修正到合法范围；`rating` 夹 `[100,4000]`；`wrongBook` 单条需含可 `clean_question` 的 `q`，非法单条丢弃）；`payload` 若 JSON 解析失败，先把原文写入 `<db>.profile-corrupt-<ms>.bak`（不覆盖同名已有文件），再落回默认档案并设 `recovered=True`。能恢复部分字段时优先恢复部分字段。
- **`wrongBook` 的 `uid` 口径（v1.0.2）**：`uid` 一律由 `duel.question_uid(cleaned_q)` 从题目本身推导，**不信任内层 `entry['uid']`**（伪造或过期的内层 uid 会让错题永远无法被掌握，也会让合并导入用另一道题顶掉本机错题）。同一 uid 只保留一条：按 `(-lastAt, -wrongCount, uid)` 排序后 `setdefault` 去重（保留最新），累计满 500 条即停。
- `public_profile(p, rev, study_today=0, today_str)` 输出前端视图：包含档案白名单字段、`revision: rev`、`rankTitle`、`unmasteredCount`、`dailyTasks`（调 `duel.daily_tasks`）、`wrongList`（最多 100 条，每条含 `uid, question(public_question), wrongCount, mastered, lastAt, reference(display_answer), note, source`）、徽章列表元数据与已解锁时间（徽章静态表含 id/title/desc，如 8 枚徽章定义在 server 或独立小模块，前端直接渲染）。

### 7.3 `Store.call(cmd, now=None, now_ms=None)` 游戏 action

保持原有 action 行为兼容；新增 `duel_*` / `ai_test` / `legacy_import` 分支在原项目 `preview` 与 SQLite 项目 switch 之前处理（避免要求原项目 `id/rev`）。`now` 为原秒级整数，`now_ms` 默认 `int(time.time()*1000)`（若外部显式传了 `now` 秒数但未传 `now_ms`，用 `now*1000` 便于老测试模拟时间；测试游戏也统一传 `now_ms`）。

| action | 参数 | 语义与返回 |
|---|---|---|
| `duel_bootstrap` | 无 | 读（必要时持久化中断暂停保护）：返回 `{serverNowMs, profile, activeBattle(view或None), recentBattles(末8场摘要), packs(pack_catalog), chapters(附 unlocked/cleared), projects(含 eligibleCount/categories), ghostInfo({sampleCount,medianSeconds,accuracy,ready}), legacyAvailable, legacyLabel}` |
| `duel_load` | `id` | 返回 `{battle:view, profile}`；不存在报 ValueError；加载前做中断保护 |
| `duel_ping` | `id` | 只更新活跃题心跳毫秒；返回 `{ok:True, serverNowMs}` |
| `duel_start` | `key, mode, chapterId?, packIds?, projectId?, categories?, count?, opponentMode?, assist?, difficulty?, allowRubric?, aiConfig?` | 见 7.4；返回 `{battle:view, profile, aiMeta}` |
| `duel_draft` | `id,rev,key,answer` | `duel.draft`；返回 `{battle,profile}` |
| `duel_submit` | `id,rev,key,answer?,timeout?,clientElapsedMs?,round` | 普通或超时提交；成功计分题生成今日 submit 事件（事件写入可在本场内暂存于 `s['_pendingEvents']`，结算或每次提交时同步入 profile.events？为避免同题重复事件：在每次非幂等实际结算 feedback 的 submit 后立即把该题事件追加到 profile.events 并落库，结算时再写 finish 事件，保证幂等）；返回 `{battle,profile}` |
| `duel_skill` | `id,rev,key,skill` | `hint/rewind/flow`；实际消耗灵感成功时计今日 skill 事件；返回 `{battle,profile}` |
| `duel_next` | `id,rev,key,round` | `duel.advance`；进入 finished 时同一事务结算 profile；返回 `{battle,profile,unlockInfo}` |
| `duel_pause` | `id`（rev/key 可选） | **保护性暂停免 rev/key**：事务内幂等 `duel.pause`，若状态改变则 revision+1 持久化；返回 `{battle,profile}`（解决切后台/刷新 409） |
| `duel_resume` / `duel_concede` | `id,rev,key` | 对应纯函数；concede 若进入 finished 结算 profile；返回 `{battle,profile}` |
| `duel_update_profile` | `rev(档案revision),key,nickname?,preferences?,storyFlags?` | 白名单更新：`nickname` 1–16 字去控制符；`preferences` 仅已知 bool/音量 0..1；`storyFlags` 仅 `unlockAll(bool)`、`skipDialogue(bool)`、`endingSeen(bool)`；写 `requests` project 为 `'duel:profile'` 防重；返回 `{profile}`，冲突 409 |
| `duel_sync_wrong_study` | 无 | 从未掌握错题（最多 60 题）生成原自习项目，名称 `错题复仇自习·N题·hash6`（同题集重名同指纹直接复用），`limit=max(1,round(total*0.6))`、`goal` 夹到 `[limit,total]` 用 `round(total*0.85)`；返回 `{projectId,name,total,reused}`；空错题抛 ValueError |
| `duel_study_pack` | `packId` | 将某内置包的所有题（`clean_question` 清洗）创建/复用原自习项目：`自习·<包名>`，`limit` 约 60% 总分、`goal` 约 85% 总分（保证 0<limit<=goal<=total）；返回 `{projectId,name,reused}` |
| `duel_ai_explain` | `id,round,aiConfig` | 只读游戏状态（不改 rev/HP/分）：仅允许 `s['phase']=='feedback'` 且 `s['roundIndex']==round`，用 `ai_bridge.explain_answer`；返回 `{text}`；AI 并发信号量忙碌时友好报错 |
| `ai_test` | `aiConfig` | `ai_bridge.test_connection`，并发信号量保护；返回测试结果 |
| `duel_report` | `uid,category,detail,battleId?` | `category` 限 `答案有误/题目歧义/出处过时/表述不清/其他`，detail ≤500 字可空字符串，stem/reference 由服务端根据内置/项目/当前 battle 找，找不到也允许只记 uid 与 detail；最多 500 条；返回 `{ok:True,id}` |
| `duel_export` | 无 | 返回 JSON 可序列化 `{app:'exam-duel',version:1,exportedAtMs,profile(清洗后的完整个人档案，不含任何Key),questionReports}` |
| `duel_import` | `payload(dict),mode('merge'|'replace'),rev,key,confirm(True)` | 校验 `payload.app=='exam-duel' and payload.version==1`、`confirm is True`，白名单清洗；`replace` 覆盖档案（服务端 revision 递增），`merge` 规则固定：错题并集（同 uid 取 lastAt 新者）、徽章并集、剧情 cleared/seen 并集与 unlockedChapter 取大、`stats` 数值字段相加、`runs/samples/events` 按 id/uid+atMs 去重后截断、`rating/ratingHistory/ratedGames` 保持本机当前值防刷分；写 `requests` 幂等；返回 `{profile,summary}` |
| `legacy_import` | 可选 `key` | 见 7.5；返回 `{sourceFound, imported, reused, renamed, librariesImported, cardsMerged, skipped, attemptsDropped, examsDropped}`（后两项为入库清洗时丢弃的脏记录数）；源库读不出或格式不兼容抛 `ValueError` → 400 |

错误码沿用 `Handler.do_POST`：`Conflict` → 409（扩展 `Conflict(msg, extra=None)`，JSON 附带 `extra` 如 `{'battleId': ...}`）；`ValueError`（含 `AIError`）→ 400；`sqlite3.Error/OSError` → 503。所有异常关闭连接回滚未提交事务，不留下半更新行。

### 7.4 `duel_start` 并发与 AI 非事务调用

- 使用 `self.duel_start_lock = threading.Lock()`：非阻塞获取失败抛 `Conflict('正在创建另一场对战，请稍候')`；`finally` 释放。
- 快速只读预检：若已有 `phase != 'finished'` 的战斗，抛 `Conflict('上一场对战尚未结束，请继续或先结束本场', {'battleId': row_id})`（但若同一 `key` 重试则优先按幂等命中返回原局）；若 `key` 已在 `requests(project='duel:start')` 有回执且 digest 一致，按 `duel_battles.start_key` 找回原战斗直接返回其当前 view 与 profile；digest 不同抛 `Conflict('该请求编号已被使用')`。`key` 必填 8..80 字符，否则 ValueError。
- 选题（读 SQLite，不持写事务）：
  - `mode=='story'`：校验章节存在；若未通关前置章节且 `not profile.story['unlockAll']` 抛 ValueError('请先通关前一章，或在设置中开启“解锁全部剧情”')。使用 chapter `packIds/categories/count/difficulty/boss`（客户端不得覆盖章节 pack/difficulty 刷关；客户端可传 `opponentMode/assist`）。
  - `mode=='free'`：若 `projectId` 指定则从该自习项目取题（过滤 `categories` 若给定），否则从 `packIds`（默认全部 5 包）与 `categories` 过滤取题。`count` 必须是 3..15 的整数（bool 不算 int）。候选池不足 `count` 时抛 `ValueError(f'当前范围只有 {len(pool)} 道可对战题（需要 {count} 题）')`，不静默少出题。`origin` 记录 `{kind:'project',projectId}` 或 `{kind:'pack',packIds}`。
  - `mode=='revenge'`：从未掌握 `wrongBook` 快照取池，`count` 默认 10、范围 1..15 整数，取 `min(count, len(pool))`；池空抛 `ValueError('错题本里还没有未攻克的题目，先去挑战几场吧')`。
  - 候选过滤：非 rated 且 `allowRubric=True` 时允许带 rubric 简答，其余按 `eligibility(q, allow_rubric=allow_rubric and not rated_candidate, rated=False)`；为了准确判断 rated，先按 `assist/opponentMode/mode` 初筛并检查 eligible。
  - 抽样排除上一场完成对战已出现的 `uid`（候选充足时先剔除），用 `secrets.randbits(32)` 作种子与 `random.Random(seed).sample` 抽题，顺序保持抽出的顺序。config 里写回 `allowRubric` 与 `origin`（供 wrongBook 来源记录）。
- AI 模式：在**不持有 SQLite 事务**情况下调用 `ai_bridge.generate_moves(aiConfig, selected_questions, transport=self.ai_transport)`。若抛 `AIError` 或 `ValueError`，不中止开局：按 `ai_moves={}` 让 `duel.new_battle` 全部走 `ai-fallback` 基准替身，并在 `aiMeta={'requested':len(selected),'answered':0,'fallback':len(selected),'reason':str(error)}` 明示。
- 落库：`BEGIN IMMEDIATE` 再次检查无其它 `phase!='finished'` 对局（防多实例竞争）；插入 `duel_battles`，写 `requests(project='duel:start', key, digest)`；提交。AI 失败回退仍正常开局。`aiMeta` 持久化在 battle state `s['aiMeta']` 中，`view` 可带 `aiMeta` 供 UI 显示。

### 7.5 结算入档、错题事件与 `legacy_import`

- 每次非幂等实际 `duel.submit` 完成一题计分结算（非 ungraded）时，同事务更新 profile：
  - `samples` 追加 `{uid, answer:playerAnswer, seconds:round(elapsedMs/1000,2), score, points, atMs:now_ms, assisted}`（保留最近 600 条）；
  - 每次计分提交都追加 `{date:本地YYYY-MM-DD, kind:'submit', full:bool(score==points), elapsedMs, assisted}`（`full` 含辅助满分）；`duel.daily_tasks` 的 `correct`/`speed` 两类**只统计 `assisted` 非真的满分**（与 `speed_3` 徽章同口径），用过技能的满分题不计入每日任务。
  - `duel.skill` 实际成功扣费时追加 `{date, kind:'skill'}`。
- 结束一场对战时（`phase` 变为 finished 且 `s.get('rewardsApplied')` 非 True）：
  - 重新用**当前 profile.rating** 计算 Elo（若 `s['rated']` 且 outcome in win/lose/draw），`s['ratingBefore']=当前rating`、`s['ratingAfter']=新分`、`s['ratingDelta']=差`，更新 `s['result']`（重新调用 `duel.advance` 不方便，允许 `duel.py` 暴露 `apply_external_rating(s, before, after)` 或 Store 直接更新 `s['result']['ratingBefore'/'ratingAfter'/'ratingDelta']` 和重新拼 `shareText`——在 `duel.py` 增加公开函数 `apply_rating(s, before, after) -> None` 专门原子更新 result 里的 rating 三字段与 shareText，测试覆盖）。`ratedGames` 若 rated 且 outcome 非 retreat 加 1；`ratingHistory` 追加 `{at, rating}` 保留 100 点。
  - 更新 `stats`（非 retreat 时 played 与 won/lost/drawn；`correctFull/totalScored/maxCombo/perfectWins` 累计）、错题本（错或 partial 且非 ungraded 入 `wrongBook`；错题跨场未辅助满分掌握），`runs` 追加本场玩家轮次 `{uid,answer,seconds,score,points,assisted}`（存最近 20 场，用于 ghost 同题回放补充——Store 构建 ghost samples 时也把 `runs.rounds` 转成 samples 合并 `s['samples']`，runs 的 `atMs` 用每轮结束时间存入 round 记录里 `atMs`），`events` 追加 `finish`（非 retreat）与剧情 `cleared/unlockedChapter`（win 时按 `chapterId` 解锁下一章，最高 `len(chapters)`；全 5 章 cleared 时标记可显示结局），8 枚徽章判定，设 `s['rewardsApplied']=True` 与 battle payload 同事务保存。
  - 徽章静态定义 8 枚：`first_win`（赢下 1 场）、`speed_3`（单次 3 秒内满分答对）、`combo_5`（单场最高连击 ≥5）、`perfect`（无辅助且实际题全满分获胜）、`champion`（通关全部 5 章剧情）、`self_study`（自习教室完成至少 1 次已判分作答，bootstrap/load 时也可补发）、`ghost_hunter`（过去的我模式获胜）、`ai_battler`（完成一场 AI 对手对战）。前端展示 id/title/desc/unlockedAt。
- 构建 `ghost` context：合并 profile `samples` 与 `runs` 中 rounds（runs rounds 优先带 `atMs`），再扫描本库自习项目 `attempts` 中 `not skip, not correction, mode not in ('拆题','已看解析'), score is not None` 的记录，按 `s['items'][a['id']]` 算 `question_uid` 生成 `{uid, answer:a['answer'], seconds:(a['seconds'] if 1<=a['seconds']<=600 else None), score, points:q['points'], atMs:int(a['at']*1000), assisted:bool(a.get('confidence') in ('没把握','纯蒙的'))}`，与 profile samples 一起传给 `duel.ghost_profile`（合并总量最多取最近 3000 条防超大项目卡顿）。这样自习与对战共同塑造「过去的我」。
  - **脏数据防护（v1.0.2）**：只有 `s['attempts']` 是 list、`a['id']` 是范围内整数、`items[idx]` 是 dict、`score` 与 `at` 都是有限数值时才生成样本；`atMs` 夹到 `[0, 4e12]`；`question_uid` 抛错的记录跳过。脏样本不会让「过去的我」开局 500。
- `legacy_import`：
  - `self.legacy_path is None`（默认未开启）时直接返回 `{sourceFound:False, imported:0, reused:0, renamed:0, librariesImported:0, cardsMerged:0, skipped:0}`（以及清洗计数 0），不访问文件系统。
  - 若 `self.legacy_path.resolve() == self.path.resolve()` 抛 ValueError。
  - 不存在时返回 `{sourceFound:False, imported:0, reused:0, renamed:0, librariesImported:0, cardsMerged:0}`，不报 500。
  - 用 `TemporaryDirectory()` 复制源 `personal.db` 及存在的 `-wal`、`-shm` 到临时目录（临时副本文件名也叫 `personal.db` 使 WAL 能配对），再 `sqlite3.connect` 只读查询复制件。绝不直接写源文件。
  - **读取失败语义（v1.0.2）**：复制与只读查询封装为内部 `read_copy()`，失败重试一次后抛 `ValueError('原助手数据库无法读取或格式不兼容，请确认原助手已关闭且文件完好')`（`server.py` 映射 400），**不写入任何半份数据**。
  - 对每个源 `projects` 行：`s = json.loads(payload)`，检查 dict 且 `s['items']` 非空 list；把每题经 `bank.clean_question` 清洗（保留 `source` 等字段），计算指纹 `sha256(encode([name, cleaned_items]))`（与 server `fingerprint` 对 `{'name':name,'items':cleaned_items}` 一致——直接调用现有 `fingerprint({'name':..., 'items':...})`）；若指纹已存在计 `reused`；若同名不同指纹把名称加 `（同步）` 或 `（同步2）` 重算指纹；插入新行 `revision=0, last_key='', updated=now`。**不复制 requests**，清掉进行中 `s['run']=None, s.pop('paused',None), s['last_round']=[]`，历史 `attempts/exams` 保留。`s['scope']` 若因清洗 topic 不变则不变；`s['items']=cleaned_items`。
  - 把源 `libraries` 中文件夹当前存在的行插入本库 `libraries`（按 folder 判重，同 id 冲突换 uuid）。
  - 若源同目录有 `source_path.with_suffix('.explanations.json')`，只合并且 `question_key(cleaned_q)` 命中的卡片到本库 `read_cards` 对应 sidecar（`self.path.with_suffix('.explanations.json')`，用临时文件 + `os.replace` 原子写，已存在 key 不覆盖）。
  - 幂等：第二次执行 `imported=0`、已同步计 `reused`。整个源导入批量在同一 SQLite 事务写入 projects/libraries，sidecar 在事务提交前或成功后安全写入（测试验证无半批项目）。
  - **入库前清洗（v1.0.2）**：`_clean_attempt` / `_clean_imported_state` / `_json_safe` 把旧库状态收敛成引擎可安全读取的形状——无法解析或结构不合法的 `attempts`/`exams` 记录直接丢弃（返回新增 `attemptsDropped` / `examsDropped` 计数），丢弃时同步重写 `index` / `retry_of` / `exams[].indices` 的下标引用，`exposure` 弹出交给引擎重建，`scope/limit/goal/exam/done/actual` 规范化，`NaN`/`Infinity` 一律置 `null`。

## 8. HTTP、静态资源与 CSP 改造（`server.py`）

- `STATIC` 映射：
  - `/` 与 `/index.html` → `web/index.html`（新游戏大厅）
  - `/study.html` → `web/study.html`（原自习页面）
  - `/duel.js` → `text/javascript`，`/duel.css` → `text/css`
  - 保留 `/app.js`、`/wiki.js`、`/explain.js`、`/style.css` 供 `study.html`。
- `/assets/`：
  - 先 `unquote(urlsplit(self.path).path)`；若含 `\\`、`:`、NUL，或任一路径段为 `''`、`..` 或 `.`，直接 404。
  - 限制在 `ROOT/web/assets` 内，后缀白名单 `.webp, .png, .jpg, .jpeg, .svg, .ico` 及正确 MIME；拒绝符号链接/联接点、目录、大小 >5MB、解析后不在 assets 根内的路径。复用 `send_body`（保持 no-store 防旧图缓存）。
  - 提供本地 `web/assets/icon.svg`（原创粉蓝 VS 书本图标 SVG，无脚本）并在 HTML 引用 `<link rel="icon" href="/assets/icon.svg" type="image/svg+xml">`，避免默认 favicon 404。
- CSP（所有 `send_body` 响应）：
  `default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; media-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'`
  另加 `X-Frame-Options: SAMEORIGIN`。前端不使用任何内联 `<script>`、内联 `on*` 事件属性或 `style="..."` 属性（进度条用 `<progress>` 的 `.value` 属性，图标用 class/静态 SVG `<img>` 或不含脚本的外置 SVG）。
- `/health`：`service='ExamDuel'`，header `X-ExamDuel-Instance`；`Origin: null` 保留 CORS 检查测试行为。
- `launch`：`--open` 打开 `url + '#home'`（默认端口 18768）；stdout 打印 `挑战做题王  <url>`。`tests/test_http.py` 相应断言更新为 `ExamDuel` 与 `/#home`。
- 启动器：
  - 新 `启动游戏.cmd`：优先使用 Python 3.12（`py -3.12`）直接运行 `pythonw -B -X utf8 server.py --open`（核心零第三方依赖），失败回退 `python`；不修改注册表登录启动项，不创建桌面快捷方式，不触碰原助手 venv。
  - 复制来的 `启动助手.cmd` 改为 `call "%~dp0启动游戏.cmd"` 转发，绝不启动 ExamSprint 环境。
  - `web/study.html` 的 `<title>` 改为 `自习教室 · 挑战做题王`，masthead 增加 `<a class="study-back" href="./index.html">← 返回对战大厅</a>`，品牌文字 `自习教室`。
  - `web/app.js`：仅将磁盘 `file:` 重连地址改为 `http://127.0.0.1:18768/`、`service === 'ExamDuel'`、跳转 `base + 'study.html' + (location.hash || '#practice')`、提示语改「启动游戏.cmd」，`.brand.href` 在 file 模式设为 `./study.html`。其余原逻辑不动。`localStorage` 原有 `currentExam` 键保留供同域父子页共享当前试卷定位。

## 9. 前端页面与交互验收细则（`web/index.html`, `duel.js`, `duel.css`）

### 9.1 路由与生命周期

- hash 视图：`#home`（对战大厅+剧情五章）、`#battle`（当前对局；无活跃局时显示快速配置）、`#records`（战绩/Elo/徽章/今日任务/错题本）、`#settings`（AI 接口/偏好/原库同步/存档/素材说明）、`#study`（自习 iframe）。
- 离开 `#battle`（hash 改变或点导航）若当前 `battle.phase == 'question'`：先乐观锁 UI 并调用保护性 `duel_pause` 后再切换视图；`#study` 内嵌 iframe 只创建一次，隐藏时用 `hidden` 属性保留 DOM 与自习草稿。
- 所有写操作通过单客户端 Promise 队列串行发送，并即时更新本地 UI 锁防连点。收到 409：若返回带 `battleId`（例如有进行中战斗），显示「继续上次对战 / 结束撤退后重开」选择框；其它 409 自动调用 `duel_load`（或 bootstrap）对齐最新状态，给温和提示 `已同步最新战况`，不把异常堆栈抛红屏。
- 倒计时归零：客户端只触发一次 `duel_submit`（`timeout:true` 带上当前输入框最新文本与 `round`），发送前 `submitting` 锁立即禁用全部选项和技能按钮。收到响应后解锁为 feedback。
- 键盘防重：统一 `document.keydown`；若焦点在 `input/textarea/select` 中，除 `Escape` 外不触发全局数字/字母技能快捷键，填空 Enter 正常提交一次并 `preventDefault`；若焦点在 `button` 上，`Enter/Space` 让按钮原生 click 处理，**全局监听不再重复处理 Enter/Space**；忽略 `event.repeat`。结算出现后把焦点移到「下一题」按钮，配合原生 button click + 前端 `submitting` 锁 + 服务端 `round` 幂等三重保护。

### 9.2 弹窗无障碍与素材呈现

- 所有弹窗 `<div class="modal-backdrop" ...><section role="dialog" aria-modal="true" aria-labelledby="...">`：打开时保存 `document.activeElement`，聚焦标题或首个按钮；Tab/Shift+Tab 焦点循环；Esc 关闭非强制弹窗（对局中 Esc 打开暂停框）；关闭后焦点还给打开按钮。
- 立绘展示使用 `.portrait-card` 容器（圆角、`overflow:hidden`、图片 `width:100%; height:100%; object-fit:cover` 配 CSS 类设定位置，**不用内联 style**）。v1.1.0 起 6 张原创水墨立绘统一为 `640×560`（8:7），`.portrait-hero-wrap` 与 `.portrait-boss-wrap` 均为 `aspect-ratio: 8 / 7`，`.portrait-hero` 与各 `.portrait-boss-*` 统一 `object-position: 50% 38%`，确保左右卡片等高对齐。文件名为 `hero-{neutral,happy,hit}.webp` 与 `boss-{neutral,happy,hit}.webp`，做胜利/受击时切换对应图片文件并加状态角标与文字气泡，不单靠表情图差异。
- 旗帜图片：当且仅当 `question.flag` 匹配 `/^[0-9a-f]{12}$/` 时渲染 `<img class="flag-img" src="/assets/flags/<flag>.svg" alt="一面旗帜图案">`（alt 不写国家名，避免读屏泄题！）。
- 题干与选项长度：题干 CSS 类 `.stem-short/.stem-mid/.stem-long` 分档字号；移动端选项单列、最小高度 52px；底部固定提交栏在移动端必须给页面 `padding-bottom: calc(88px + env(safe-area-inset-bottom))`，测试 320×568 与 360×640 不遮挡选项与主按钮。
- 音效：`duel.js` 内建 `SoundFX` 类用 Web Audio，首次 `pointerdown`/`keydown` 创建并 `resume()` AudioContext；切后台或暂停时停止 tick；音量为 0 或 `sound=false` 直接 return，所有 AudioContext 调用 try/catch，浏览器禁用音频不报错。
- 动画：`prefers-reduced-motion: reduce` 或 `preferences.reducedMotion` 时关闭抖动/浮动位移/呼吸光动画，只保留颜色/文字状态切换；逻辑计时完全不依赖 CSS 动画结束事件。

## 10. 测试矩阵与 Definition of Done

### 10.1 Python 单元/集成测试（`unittest`）

- 原有 `test_sprint.py / test_word.py / test_explain.py / test_wiki.py` 不改动逻辑预期（只在 test_http 改服务标识/首页跳转断言）。
- 新增 `tests/test_duel.py`（纯规则）至少覆盖：
  - canonical/standard_answer 对 `~` 填空与 rubric 都满分，wrong_answer 确实 `< points` 且合法；
  - 状态机各 phase 边界、HP/focus/combo/bossStreak 精确数值、3 技能消耗与一次限制、排除原位下标、辅助收益降低；
  - `limitMs-1` / `limitMs` 超时边界、`limitMs+1500ms` 网络宽限、超时交 draft、paused 拒绝提交；
  - 暂停/恢复、回溯、重放确定性（同 seed 同 ghost 同 ai_moves 结果完全一致）、未结算时 `view` JSON 不含 `bossAnswer`/标准 `answer`/`note`（注意 `q['answer']` 的单字母如 `'A'` 可能碰巧在普通文本里，测试应检查 `'bossAnswer' not in view['roundState'] and 'answer' not in view['question'] and 'note' not in view['question']`，并用独特长暗号作为填空答案断言暗号字符串不在序列化结果中）；
  - `expected_round` 陈旧提交/双击 next/幂等不重复扣血与加分；`grade=None` 平局不伤血不进错题样本；
  - KO、双 0 平、题耗尽 HP 比例胜负与平局矩阵；`perfect` 不写死 5（3/8 题也正确）；
  - 标准模式 boss 答案必满分；ghost 复现旧错答与用时；ghost 样本 <3 不计排位；AI 有效/部分缺失/全缺失回退；
  - Elo 强弱胜负增减方向、上下限、前 20 场 K=40 后 K=16；`apply_rating` 同步更新 result 与 shareText；daily_tasks 确定性。
- 新增 `tests/test_packs.py`：136 题精确分布、全题 `clean_question` 通过、每个标准答案与每个 `~` 等价答案均满分、不含 `flow_drill`/`unit_classic` 与工作区耦合、选项无重复、正确选项位置分布非全 A、所有 `flag` 文件存在且 SVG 无 script/外链、国旗文件名不含国家名、章节 pools 数量足够、topic 归并规则覆盖括号备注与文号噪声。
- 解耦回归：`tests/test_wiki.py` 新增 `test_never_reads_parent_workspace_wiki_or_raw`（游戏目录上一级放 wiki/raw 也绝不读取）。
- 单文件回归：`tests/test_web_runtime.py`（4 项 Python 单测，含两段重放与单次直连逐字段一致、DoH 私网结果在 chat 前被拦）与 `tests/browser_single_html.cjs`（5 组真实 Chrome `file://` E2E）。
- 新增 `tests/test_ai_bridge.py`：用本机临时 `ThreadingHTTPServer` mock OpenAI 接口（随机端口）实测真实 HTTP transport：Authorization 头、请求体不含标准答案/note/source、代码围栏与夹带文字 JSON 解析、401/403/429/500/302 跳转拒绝/慢响应超时/超大响应/坏 content/非法选项/部分缺失；SSRF 单测用注入 `resolver` 覆盖 metadata IP、IPv6 link-local、私网 IP、DNS 混合公私 IP、URL 用户信息、CRLF Key、http 非公网拒绝、`allowLocal` 本机环回允许但 metadata 仍拒；Key 不出现在任何错误字符串、返回 meta 或 Store DB 文件中。
- 新增 `tests/test_duel_http.py`：临时 DB + 临时 legacy DB（含 WAL 模式写入）验证完整 HTTP 或 Store 层流程：开始→草稿→答题→下一题→完成入档、重复 key 返回相同结果、旧 rev 409、保护性 `duel_pause` 免 rev、刷新/中断恢复、`duel_bootstrap` 不含答案、AI 讲解不改 HP/分/rev、报错与导出、导出不含 Key、存档导入确认与坏数据原子拒绝、只读 `legacy_import` 源文件 hash/mtime 不变且重复幂等、当前战斗存在时启动返回 409 `battleId`、AI 调用期间自习 `load/list` 不被写锁阻塞（用阻塞 mock transport + 另一线程读自习接口测）、`question_reports` 持久化、坏 profile JSON `.bak` 备份恢复。
- 静态/CSP 安全测试：`/study.html`、`/duel.js`、`/assets/...` 200；编码/反斜杠/盘符/目录遍历/非白名单扩展拒绝；跨源 Origin 拒绝；CSP 与 XFO 值正确；游戏 `index.html` 不含内联 script/内联 style。
- 在干净临时 Python 3.12 venv（安装 `pypdfium2==5.13.0` 以跑原 PDF 测试）中跑 `python -B -X utf8 -m unittest discover -s tests -v` 全绿。

### 10.2 Chrome 真实浏览器测试（Playwright Core + 本机 Chrome）

- 原有 `tests/browser.cjs` 保留全部 18 个场景：启动检查改为 `study.html`、service `ExamDuel`、端口 `18768`、遍历 `web` 时跳过子目录与二进制文件；测试独立 DB/临时目录，绝不连真实 18768 或原 18766。
- 新增 `tests/browser_duel.cjs`（独立临时 DB，捕获 `pageerror`、console error、非本机外部请求、CSP violation）覆盖：
  1. 大厅首屏角色/标题/三种模式卡加载、资产全部 200 且自然宽高 >0、素材说明弹窗含原创 AI 插画说明与 MIT-NC 授权边界、无横向滚动；
  2. 剧情 ch1 战前对话逐句推进与跳过 → 标准答案对战 5 题（用 `sqlite3` 命令行或测试辅助脚本直接读**测试临时 DB**的 payload 拿当前题标准答案来模拟玩家水平，绝不读页面未公开答案；另测盲答错路径）→ 结算页 HP/对题数/积分/分享文案一致 → 解锁 ch2 与首胜徽章；
  3. 双击选项、连按 Enter、双击下一题、快速刷新恢复（题号/HP/草稿一致，已暂停）、中断/暂停恢复时间不丢；
  4. 三种技能真实点击：排除原位禁用不移位、回溯秒数变化、心流激活标识与专注值扣减；
  5. 自习教室联动：大厅进自习 iframe（同源可访问）→ 用 `duel_study_pack` 或原界面导入自建卷 → 做题 → 回大厅 → 该试卷出现在对战范围可选 → 用它开局答题；错题「送进自习教室」后 iframe 自动选中考题项目；
  6. 本机原库只读同步 UI（测试服务以环境变量 `EXAM_DUEL_LEGACY_DB` 指向存在的临时源库，`legacyAvailable=true`）：点按钮后项目出现在自习列表，重复点击不翻倍；未开启同步时大厅与设置页不渲染同步按钮（单文件版亦不渲染）；
  7. AI 模式用本机 Node `http.createServer` 作 OpenAI 兼容 mock endpoint（`allowLocal=true` 仅环回）：成功 AI 答案驱动 boss、AI 500/超时回退仍完整打完一局；检查 Key 不在 `localStorage`、不在导出 JSON、不在错误提示文本中；
  8. AI 设置预设切换、allowLocal 校验失败提示、Key 会话记忆可选；
  9. 错题复仇、错题掌握、题目报错并导出 JSON 下载事件验证文件内容；
  10. 键盘全路径：Tab 焦点可见、弹窗 Tab 循环与 Esc 焦点归还、`A/B` 选择、`Enter` 提交与下一题各只触发一次；
  11. `prefers-reduced-motion` 与高对比/静音开关、localStorage 损坏模拟（写入非法 JSON）不白屏；
  12. 视口矩阵 `320×568, 360×640, 390×844, 768×1024, 1440×900`：大厅、答题页、feedback、结果页、自习、设置均无横向溢出（`scrollWidth <= innerWidth + 1`），主操作按钮不被固定底栏遮挡，触控按钮高度 ≥44px；
  13. 直接打开 `web/index.html`（`file://`）在服务未开时显示「启动游戏.cmd」指引并可重试，服务开启后跳回本服务 `/#home`（复制到临时目录并替换端口常量指向测试端口），绝不跳到 `18766`；
  14. 性能冒烟：本地加载到可交互、对战提交到 feedback 渲染耗时实测并记录。
  15. 中断保护：心跳被假应答（等价断网/休眠）过期后提交不结算、不扣血、不播答错音、本地选择不被服务端旧草稿覆盖；恢复后重新提交才结算；迟到 `pagehide` 暂停在最后心跳冻结且横幅说明「请求迟到」；滚到底部后触发保护暂停时横幅自动滚入视野。

### 10.3 DoD（完成定义）

- 上述所有测试在独立临时数据与干净 venv 全绿；`node --check` 通过。
- 用 Playwright 截取大厅、三种模式配置、对战作答、破防反馈、烟花结算、自习教室、错题本、AI 设置、手机竖屏等关键截图并用 `view_image` 逐张目检（无文字溢出、无立绘拉伸变形、无遮挡、对比清晰）。
- 固定种子策略模拟各水平玩家胜率落在合理设计区间（不是必输或无脑必胜）。
- `dist/` 生成干净外发包 `挑战做题王-v1.0.0.zip`（不含 `*.db*`、`.port`、`__pycache__`、`.bak`、原视频/音频、个人解释缓存或任何 Key），并从**解压后的 zip** 再跑一次启动与浏览器冒烟测试。
- `README.md` 与 `QA验收报告.md` 写明实际运行命令、通过数字、证据截图路径、已修复缺陷回归清单、未覆盖环境与公开上线前必须替换截图立绘的提示。

## 11. 变更日志（SDD 冻结记录）

- v1.0（2026-12-25）：冻结双模块边界、三种做题王公式、唯一判胜规则、`duel.py` 与 `question_packs.py` 与 `ai_bridge.py` 接口、独立 DB/端口、只读同步与 IP/隐私边界。
- v1.0 补充：保护性 `duel_pause(id)` 免 rev/key（只暂停不推进题目）；`duel.py` 增加 `apply_rating(s, before, after)`；`config['allowRubric']` 控制非排位简答入池；`duel.new_battle` 把 `origin`/`aiMeta` 等 config 元数据存入 state 供结算与 view 使用。
- v1.0.1（2026-12-25，实现联调后的精确化澄清，不改变 R01–R18 与冻结数值）：
  1. **超时草稿与 `outcomeKind` 口径**：`feedback.timedOut` 是「到时自动交卷」标记而非独立低分结局；到时提交的草稿若满分仍为 `slow_win`（无先手速度加成，按后手规则结算压迫）、部分分为 `partial`、0 分/空卷才为 `timeout`。`outcomeKind` 固定 8 类（`fast_win, slow_win, assisted_win, partial, wrong, both_wrong, timeout, ungraded`），UI 同时渲染 `outcomeKind` 与 `timedOut` 徽标，不假设 `timedOut => score==0`。
  2. **Store 幂等与 `recoveredPause`**：`duel_submit`/`duel_next` 遇到重复 key、旧 `expected_round` 或 `finished` 原样返回当前视图且不 bump `revision`；客户端以 `history` 长度或视图状态判断是否新结算，不以「请求返回 200」推断重复扣血。写操作发现心跳距 `now_ms` 超过 8000ms 且未暂停时，先执行中断恢复为保护性暂停并返回 `recoveredPause: True`（HTTP 200 但本次不执行提交），玩家须先点击继续再作答。
  3. **`duel.skill` 契约**：成功返回必定实际扣灵感并生效（记 `skill` 事件），非法/不可用技能抛 `ValueError`（HTTP 400）而非静默 no-op；前端以 `key/rev` 队列防重。
  4. **错题掌握与 1–2 题复仇池**：`wrongBook` 仅收 `score is not None and (score == 0 or outcomeKind == 'partial')`；跨场掌握要求另一场不同 `battleId` 中未辅助满分。未掌握池仅 1–2 题时，Store 确定性循环补足至少 3 个回合构造（每题仍独立记录 round/uid），避免引擎 `count>=3` 抛错。`ungraded` 不写 `samples` 与 `submit` 事件。
  5. **`legacy_import` 只读与幂等细节**：源 DB、`-wal`、`-shm` 复制到临时目录配对后只读查询；候选改名 `（同步）`/`（同步2）` 在决定插入前先检查候选名的指纹是否已存在，保证同指纹第二次同步 `imported=0`、计 `reused`；源库含 WAL 未 checkpoint 时同样只读复制、源 `.db/-wal/-shm` 的 sha256/mtime/大小完全不变。
  6. **前端跨路由数据同步**：从 `#study` 等路由切回 `#home/#records/#settings` 时，先本地渲染并静默调用 `duel_bootstrap` 刷新试卷下拉、影子样本、徽章与错题计数（`booted=false` 的首次启动不重复请求）；`#study` iframe 仍只创建一次并用 `hidden` 切显隐。`updateFreeSummaryDom()` 同步维护 `.pack-checkbox.checked` 与 `#free-project.value`，保证「清空勾选/预设范围」后 DOM 勾选态与提交 `packIds/projectId` 一致。损坏的本地偏好 JSON 不视为「用户已有本地偏好」（`hasValidSavedPrefs`），以服务端档案偏好为准。
  7. **美术矩形裁切说明**：因内置生图服务返回 502 且未启用未授权付费生图，立绘与背景采用参考视频纯矩形裁切（避开水印/歌词/字幕区域，不去水印），按 `.portrait-card` + `object-fit: cover` + 固定 `object-position` 类呈现并附强制署名与内部评审限制；24 面 SVG 国旗带显式 `width/height` 固有尺寸与 `object-fit: contain`，`alt` 固定为「一面旗帜图案」避免泄题。
  8. **窄屏答题可用性**：≤760px 答题阶段 `body.battle-question-active` 下顶部三行换行头改为非吸顶（`position: static`），避免约 170px 粘性头部占据手机竖屏近三分之一高度；`.battle-action-bar` 保持固定底部（实测高约 71px，`#submit-status` 视觉隐藏保留 `aria-live`），`#route-battle` 保留 `calc(108px + env(safe-area-inset-bottom))` 底部安全间距。自动化验证除滚到文档底部不重叠外，还要求末选项 `scrollIntoView` 后中心点 `elementFromPoint` 命中可点。
- v1.0.2（2026-12-25，独立审计缺陷修复与截图目检回归，不改变 R01–R18 与冻结数值）：
  1. **心跳与迟到暂停**（高）：`duel_ping` 先判中断恢复，命中则冻结并 bump、**不刷新心跳**；`duel_pause` 先判中断恢复，命中则把客户端原因追加为 `· 请求迟到：<reason>` 而不再执行 `duel.pause`。冻结点始终落在最后一次心跳，不再落在迟到请求到达时刻。
  2. **未执行请求不写回执**（高）：写操作命中中断恢复时删掉 `self._put_receipt(...)`，不再为没执行的请求留假回执（否则重放同一 `key` 会被当成已完成）。
  3. **原库同步清洗**（中）：新增 `LEGACY_STAMP_MAX` / `_clean_attempt` / `_clean_imported_state` / `_json_safe`；丢弃坏 `attempts`/`exams` 时同步重写 `index`/`retry_of`/`exams[].indices`，`exposure` 交给引擎重建，非法数值置 `null`；返回新增 `attemptsDropped`/`examsDropped`。
  4. **错题本 uid 口径**（中）：`uid` 无条件由 `duel.question_uid(q)` 推导，按 `(-lastAt, -wrongCount, uid)` 排序后去重（保留最新），不再信任内层 `uid`。
  5. **每日任务口径**（中）：`daily_tasks` 的 `correct`/`speed` 均加 `and not e.get('assisted')`，只认未辅助满分。
  6. **原库读取失败语义**（低）：`_legacy_import` 读取封装为 `read_copy()`，重试一次仍失败抛 `ValueError`（映射 400），不写半份数据。
  7. **「过去的我」脏样本防护**（中）：`_build_ghost` 对 `score`/`at` 做有限数校验、`atMs` 夹 `[0, 4e12]`、非 list 的 `attempts` 跳过。
  8. **截图目检发现的两处 UI 修复**：设置页分隔线 `hr` 原先复用段落样式 `.source-line`，在 grid 容器里被 UA 的 `margin-inline: auto` 压成 0 宽（只剩一个 2px 圆点），改用 `.panel-divider`；中断保护暂停时横幅在页面顶部而玩家已滚到题目区，新增 `revealPausedBanner()` 让横幅自动滚入视野，玩家能直接点到「继续作答」。
  9. **启动器**：两个 `.cmd` 改为 `server.py --detach`（`spawn_detached` 完全脱离调用方句柄，就绪后才返回），不再用 `pythonw`/`start`；`启动助手.cmd` 与 `启动游戏.cmd` 是内容相同的独立副本。

### v1.1 解耦与单文件收口（2026-12-25）

1. **题库与工作区解耦**：删除 `flow_drill`、`unit_classic` 两个题包，保留 5 包 136 题（`accounting_finance`36 / `speed_logic`28 / `world_capital`24 / `world_flag`24 / `world_trivia`24）与 5 章剧情（ch1/ch2 题源改为 `speed_logic`、`accounting_finance`）。
2. **Wiki 与原库解耦**：`WIKI` 改为 `ROOT / 'wiki'`，不读上级 `wiki/`、`raw/`；`Store.legacy_path` 默认 `None`（仅显式参数或 `EXAM_DUEL_LEGACY_DB` 开启），默认不读 `%LOCALAPPDATA%\ExamSprint\personal.db`；`legacyAvailable=false` 时不显示同步按钮。自习无库时 `explain_attempt` 降级返回 `libraryUnavailable`。
3. **HTTP 入口抽取**：`server.api_result(store, path, content_type, body, now_ms=None)` 集中处理 `/api` 与 `/api/docx` 的长度校验、解析与错误映射，HTTP Handler 与单文件桥共用。
4. **单文件 HTML 版**：新增 `web_runtime.py`（Pyodide 内 Python 桥）与 `tools/build_single_html.py` + `tools/single_html_boot.js`。
   - Pyodide 0.26.4（`pyodide.js`/`pyodide.asm.js` 用 Blob classic script 预载；wasm/stdlib/lock/sqlite3 由拦截的 `fetch` 以内存 `Response` 返回）gzip+base64 内嵌；11 个 Python 模块写 `/home/pyodide/`（不创建 `/home/pyodide/wiki`）。
   - 存档用 `IDBFS` 挂载 `/home/pyodide/data`：先 `syncfs(true)` 读入再 `boot()` 建 Store，每次响应按 `dirty` 串行 `syncfs(false)` 刷回 IndexedDB；`pagehide`/`visibilitychange` 兜底刷盘。
   - 桥接 `window.fetch`（并向自习 iframe 预置 `w.fetch`）处理 `/api`、`/api/docx`（跨 realm `Blob` 用 `arrayBuffer` 鸭子类型识别），对 Windows `file://` 下解析出的 `/C:/api` 路径做兼容；任何发往 `127.0.0.1`/`localhost` 的 `18768`/`18766` 请求在桥内直接短路，其余 `file:` 非页面请求返回 404，绝不回退原生 file fetch。
   - 自习 iframe 通过 `document.open/write/close` 内联挂载（子脚本带同一 CSP nonce），重挂载时替换新 `<iframe>` 节点以获得全新 Window Realm，避免 `document.open` 复用 Window 导致顶层 `const` 重复声明。
   - AI 两段式重放：冻结 `now_ms`、`secrets.randbits`、`uuid.uuid4`；`_Pending(BaseException)` 不被 `ai_bridge` 的 `except Exception` 吞掉；`resolve` 走浏览器 DoH（`https://dns.google/resolve`），`chat` 走浏览器 `fetch`（`redirect:'manual'`、`credentials:'omit'`、超时 AbortController），结果回传 Python 后由 `_check_ip` 做与原有一致的 SSRF 校验。注意：受 `file://` 跨域限制，真实 AI 服务商需允许 CORS（未做付费实测）。
   - CSP：`<meta>` 配置 `script-src 'nonce-…' blob: 'wasm-unsafe-eval'`、无 `unsafe-inline`/`unsafe-eval`，内嵌图片为 `data:` URI。
- v1.1.0（2026-12-25）：全部 10 张立绘/背景替换为本地离线 AI 原创水墨插画（随 MIT-NC 授权），挑战者由粉衣少女改为原创男生「小舟」（默认昵称「小舟」，避开第三方动漫女性角色 IP 风险），游戏显示标题改为《挑战做题王》，人物立绘文件更名 `hero-*.webp`（内部剧情 `side` 枚举值保持兼容），LICENSE 移除旧截图第三方排除条款。
