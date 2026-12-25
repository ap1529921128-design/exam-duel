# 游戏美术素材清单与生成说明（ASSETS · v1.1.0）

## 1. 来源与授权边界

- **完全原创 AI 插画**：本目录 `characters/` 下 6 张人物立绘与 `bg/` 下 4 张场景图，均为 v1.1.0 版本**从零全新生成的 AI 水墨插画**，**不截取、不使用任何参考视频（包括早期参考的 B 站 `BV1rpUVzyENc`）的画面帧或像素**。旧版的 10 张视频矩形裁切图（含 `girl-*.webp`）已全部从仓库删除。
- **授权**：全部插画属于本项目原创资产，随仓库 [LICENSE](../../LICENSE) 的 **MIT-NC（仅限非商业用途）** 统一授权：个人学习、课堂练习、非营利教学可自由使用与修改；未经著作权人书面许可不得商用。
- **角色 IP 规避设计**：
  - 早期评审版少女「粉衣少女小桃」源自参考视频中的日系动漫女生形象（原题包禁词表亦含 `阿滋漫画`、`春日步` 等 IP 词），存在第三方动漫角色形象风险。
  - v1.1.0 起**彻底取消女性角色**：挑战者改为原创男高中生「小舟」（蓬松黑色短碎发、不戴眼镜、干净少年脸、蓝白运动校服），守擂者「做题王」为寸头粗黑框方眼镜男高中生，两者外观特征明确区分，均为通用中国校服男生原型，不对应任何特定动漫 IP。
  - 4 张场景背景全部为**无人物空场景**，连原截图背景里窗边的女生剪影也一并彻底移除。
- **参考图风格说明**：水墨表现手法（黑白浓墨 + 干笔飞白 + 宣纸纹理 + 蓝白校服钴蓝局部上色）参考了用户提供的黑白水墨男高中生插画风格；风格与题材手法本身不构成对具体角色形象的复制，所有人物长相与构图均由模型重新生成。
- **音频**：全部音效由 Web Audio 振荡器实时合成，不含任何原视频音乐或外部音频素材。

## 2. 生成工具与工艺（无付费 API、无去水印修补）

- **生成环境**：本机离线运行的 ComfyUI（`127.0.0.1:8188`，启动参数含 `--offline`、`--disable-all-custom-nodes`，仅监听本机回环）。
- **模型组合**：Krea 2 Turbo INT8 主模型（`krea2_turbo_int8_convrot.safetensors`）+ Qwen3-VL 4B INT8 文本编码器（`type=krea2`）+ Qwen-Image VAE；采样参数 `euler` / `simple`、CFG `1.0`（base 预设不叠加风格 LoRA），全部在本机 RTX 4070 显卡本地完成，**未调用任何付费云端生图 API**。
- **工艺路线**：
  1. 基准立绘（`boss-neutral`、`hero-neutral`、`hero-happy`）与 4 张背景用**文生图（txt2img）**生成，步数 8。
  2. 为保证同角色三态五官/发型/服装高度一致，表情差分（`boss-happy`、`boss-hit`、`hero-hit`）以各自角色的合格基准立绘为底图做 **img2img（图生图）局部重绘**（步数 12，denoise 0.60～0.68），仅改变面部表情与手势、叠加漫画集中线，不重画角色身份特征。
  3. 仅做中心等比裁切（对齐目标比例）与 Lanczos 缩放，最后编码为 WebP（q90 立绘 / q88 背景）。**没有任何去水印、擦除字幕、克隆图章或局部像素修补**，因为生成原图本身就无水印、无字幕、无文字。
- **人工目检**：10 张 WebP 均已逐张用图像查看工具目检确认：角色性别与造型符合设定、表情差分明确、无可读文字/汉字/水印、无女性人物或剪影。

## 3. 逐张资产明细

| 最终文件 | 尺寸（宽×高） | 文件大小 | 编码 | 用途与 `object-position` |
|---|---:|---:|---|---|
| `characters/hero-neutral.webp` | 640×560 | 74,712 B（73.0 KB） | WebP quality=90 | 挑战者「小舟」常态：自信微笑、右手持笔左手持空白试卷；`portrait-hero`，`object-position: 50% 38%`，容器 `.portrait-hero-wrap`（`aspect-ratio: 8 / 7`，与原尺寸精确一致） |
| `characters/hero-happy.webp` | 640×560 | 71,324 B（69.7 KB） | WebP quality=90 | 挑战者「小舟」开心/答对/胜利：握拳欢呼大笑；`portrait-hero`，`object-position: 50% 38%`，容器 `.portrait-hero-wrap`（`aspect-ratio: 8 / 7`，与原尺寸精确一致） |
| `characters/hero-hit.webp` | 640×560 | 106,732 B（104.2 KB） | WebP quality=90 | 挑战者「小舟」受击/答错受挫：八字眉张嘴惊愕、抓头发冒汗与漫画集中线；`portrait-hero`，`object-position: 50% 38%`，容器 `.portrait-hero-wrap`（`aspect-ratio: 8 / 7`，与原尺寸精确一致） |
| `characters/boss-neutral.webp` | 640×560 | 70,854 B（69.2 KB） | WebP quality=90 | 做题王常态：平静自信、手持中性笔；`portrait-boss-neutral`，`object-position: 50% 38%`，容器 `.portrait-boss-wrap`（`aspect-ratio: 8 / 7`，与英雄方卡统一等高） |
| `characters/boss-happy.webp` | 640×560 | 85,956 B（83.9 KB） | WebP quality=90 | 做题王胜利/从容：眯眼开怀大笑、举笔比手势；`portrait-boss-happy`，`object-position: 50% 38%`，容器 `.portrait-boss-wrap`（`aspect-ratio: 8 / 7`，与英雄方卡统一等高） |
| `characters/boss-hit.webp` | 640×560 | 85,210 B（83.2 KB） | WebP quality=90 | 做题王受击/破防：抱头张嘴惊呼、夸张放射集中线与墨点；`portrait-boss-hit`，`object-position: 50% 38%`，容器 `.portrait-boss-wrap`（`aspect-ratio: 8 / 7`，与英雄方卡统一等高） |
| `bg/classroom-night.webp` | 1280×720 | 137,020 B（133.8 KB） | WebP quality=88 | 深夜无人自习教室（日光灯冷白光束、空白黑板、蓝窗框点缀）；CSS `background-image: url(...)` 配 `background-size: cover`（CSS 内联于单文件版打包时自动替换为 data URI） |
| `bg/classroom-fireworks.webp` | 1280×720 | 146,444 B（143.0 KB） | WebP quality=88 | 夜晚教室窗外蓝白水墨烟花（无人空教室、试卷桌面）；CSS `background-image: url(...)` 配 `background-size: cover`（CSS 内联于单文件版打包时自动替换为 data URI） |
| `bg/study-warm.webp` | 1280×720 | 149,706 B（146.2 KB） | WebP quality=88 | 午后阳光自习教室（宣纸暖米色墨韵、蓝色练习册点缀、无人）；CSS `background-image: url(...)` 配 `background-size: cover`（CSS 内联于单文件版打包时自动替换为 data URI） |
| `bg/fireworks-sky.webp` | 1280×720 | 156,896 B（153.2 KB） | WebP quality=88 | 夜空蓝白泼墨烟花与教学楼剪影（纯场景、无人）；CSS `background-image: url(...)` 配 `background-size: cover`（CSS 内联于单文件版打包时自动替换为 data URI） |

补充说明：
- 全部 10 张 WebP 合计 `1,084,854` B（约 `1059.4 KiB`），体积小、本地秒开。
- 前端引用约定：
  - 人物立绘文件名：`hero-neutral.webp` / `hero-happy.webp` / `hero-hit.webp` 与 `boss-neutral.webp` / `boss-happy.webp` / `boss-hit.webp`（位于 `web/assets/characters/`）。
  - 单文件版打包器 `tools/build_single_html.py` 会递归内联 `web/assets/` 下全部资源，并在构建时改写 `portraitCard` 使用 `window.__packAsset(src)`，新增/改名图片只需保证 `duel.js` 中的路径与实际文件名一致。
- 另：`web/assets/flags/` 下 24 面国旗 SVG 与 `icon.svg` 沿用原有图标资源，非本次重绘范围。

## 4. 游戏内可见的「素材说明」文案（与 `web/duel.js` 中 `ASSETS_NOTICE_TEXT` 完全一致）

```text
【素材来源与使用说明】
本作当前版本的 6 张人物肖像卡（挑战者小舟与做题王各 3 种状态）和 4 张教室/烟花场景背景图，全部为围绕本作原创角色设定、由 AI 图像生成模型全新绘制的水墨漫画风插画，不截取、不使用任何参考视频的画面或帧。
角色均采用通用的中国男高中生原创形象（蓝白运动校服、短发或方框眼镜），不沿用任何特定动漫角色 IP。为避开第三方动漫女性角色形象风险，本作挑战者设定为原创男生小舟，全部人物与背景画面中均不含女性角色。
本项目代码与上述原创美术素材统一按仓库 LICENSE 的 MIT-NC（仅限非商业用途）协议开放使用，允许个人学习与非营利教学，商用需另行取得著作权人书面许可。

【玩法参考说明】
对战节奏与题库领域参考公开网页游戏 Smartest Country（https://smartestcountry.com/）的限时短局问答、Elo 积分与多学科范围思路；本作题库均为自编/公开常识整理，未抓取或复制其私有题库、代码、商标或排行数据，亦不存在真实联网陌生人匹配。
```
