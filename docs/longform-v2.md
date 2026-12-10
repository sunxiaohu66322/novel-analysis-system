# 长篇分析 v2：大纲 / 细纲 / 复写包

> 2026-12-10 · 提示词版本 `longform-v2` · 代码：`app/prompts/longform/v2.py`、`app/services/longform/{schema,outline_service}.py`、`app/api/routes/longform_outline.py`、`dashboard/longform.html`
> 上一次的实现说明见 `docs/longform.md`（v1），差距分析见 `docs/longform-rewrite-gap.md`。

## 一、补了什么

| 产物 | 接口 | 文件 | 内容 |
|:--|:--|:--|:--|
| 逐章档案 | （L1 批次自动产出） | `chapters.json` | 每章：功能/视角/时间/地点/人物/事件/节拍/道具/伏笔埋收/成人段落位置 |
| 全书大纲 | `POST …/outline` | `outline.json` `outline.md` | logline、主角目标、核心冲突、失败代价、幕（目标/阻碍/转折/高潮/结果/节拍/钩子）、节奏钩子表、情节线、伏笔计划、逐章事件表 |
| 逐章细纲 | `POST …/beats` | `beats/第NNNN章.json/.md`、`beats.json` | 每章节拍表：目标/人物/地点/进入状态/动作/阻碍/转折/情绪/字数预算/原句锚点 + 释放信息 + 章末钩子 + 文风要求 + 不许改的硬事实 |
| 复写包 | `POST …/rewrite-pack` | `rewrite-pack.json/.md` | `globalPrompt`（system）+ 每章 `system`/`prompt`，字段直接对齐 OpenAI 兼容接口 |

## 二、提示词

- `longform-v2` 在 L1 增加 `chapterSummaries`，L2 增加 `chapterEvents`，L3 增加 `outline`。
- 版本开关在 `app/prompts/longform/__init__.py`：`current = v2`。回退只改这一行。
- 缓存键含 `promptVersion`，**v1 跑出的旧批次不会被 v2 误复用**；旧 run 不带 `chapterSummaries`，生成大纲时会返回 409 并说明原因。

## 三、兜底策略（不允许写空文件）

| 场景 | 行为 |
|:--|:--|
| 大纲模型输出被截断 | 用 L3 的 `outline` + 逐章事件表拼装，标 `degraded: true` |
| 细纲单章失败 | 用该章 L1 逐章档案改写成节拍表，标 `degraded: true`，其他章继续 |
| 旧 run 无逐章档案 | 409，提示用 v2 重跑批次 |

## 四、落盘与幂等

```
data/converted/longform/run-{id}/
  chapters.json        # 逐章档案（pipeline 在 L2 前写）
  outline.json/.md     # 全书大纲
  beats/第NNNN章.json/.md
  beats.json           # 细纲合集
  rewrite-pack.json/.md
```

所有写入都是「临时文件 + 原子 replace」，进程被杀不会留下半截 JSON。每条产物都记录 `runId / sourceHash / model / promptVersion`。

## 五、参数建议（实测）

模型 joyfox-35b（ctx 8192，单槽），v2 每批输出比 v1 大一倍左右（多了逐章档案）：

| 参数 | 建议值 | 原因 |
|:--|:--|:--|
| `LONGAN_MAX_INPUT_TOKENS` | **2400** | v1 时 4096 能过；v2 批次输出常 900—1300 token，输入 4000+ 会把 ctx 撑满导致拆小重跑 |
| `LONGAN_MAX_OUTPUT_TOKENS` | **2400** | L2/L3/细纲都要写长 JSON；固定 2000 容易触顶 |
| 细纲生成 | 每章一次模型调用 | 39 章 ≈ 39 次；建议先跑 `?chapters=1,2,3` 试水 |

## 六、v2 的已知副作用

- 批次输出更长 → 单批耗时长；长书（39 章）一次性跑完约 2—4 小时（视并发情况）。
- 逐章档案由模型按批产出，个别章可能漏（`missingChapters` 会如实列出）；缺章不影响大纲生成，但细纲会少那几章。
