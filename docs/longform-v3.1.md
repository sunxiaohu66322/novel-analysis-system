# 长篇分析 v3.1：大纲已并入分析流程

> 2026-12-10 晚 · 提示词 `longform-v3` · 页面 `/longform`

## 一、你问的三件事

### 1. "这本书没有逐章档案（旧提示词跑出的 run 不含 chapterSummaries）" 是什么情况

不是模型坏，也不是对接坏，是**新旧数据不可混用**：

- 你点开的那本是**旧提示词（longform-v1 / v2）跑出来的 run**。v1/v2 的批次只产出"题材/人物/风格"这类判断，
  **没有逐章档案**（`chapterSummaries`）。大纲是从逐章档案往上拼的，没有档案就拼不出幕/卷。
- 每次改提示词，缓存键里的 `promptVersion` 就变，旧批次不会被复用——这是**故意**的，
  否则你看到的大纲会是"用旧判断伪装成新结果"。
- 代码已经不再用"提醒你重跑"来挡路：现在**分析一结束就自动出大纲**，旧 run 只需点一次继续/重跑，
  大纲会跟着一起出来。

### 2. 进度出错能不能接上

能，而且已经接上过两次：run 20 跑到 L3 时我把容器重建了，重启后它的状态自动变成 `paused / recovered`，
点"继续"后从 L3 接着跑，**没有重算已完成的 7 个批次**，然后自动补出了大纲。机制：

- 批次级断点：`longform_batches.status`，`running` 重启后统一改回 `pending`
- 相似度键：`cache_key = sha256(sourceHash|batch|promptVersion|modelFingerprint|inputHash)`

### 3. 大纲应该和分析一起出来（已改）

`run()` 现在的阶段顺序：

```
map（逐批分析） → l2（分维度阶段汇总） → l3（全书报告） → outline（大纲） → beats（前 3 章细纲）→ done
```

| 阶段 | 产出 | 失败时 |
|:--|:--|:--|
| outline | `outline.json/.md`（幕、节奏、情节线、伏笔、逐章计划、接口位） | 写兜底大纲并标 `degraded`，不阻塞完成状态 |
| beats | `beats/第NNNN章.*`，默认前 `LONGAN_AUTO_BEATS_CHAPTERS=3` 章 | 单章失败用逐章档案兜底，不阻塞 |

页面状态栏会显示"已自动产出：大纲 N 幕 · 细纲 N 章"，不需要再点。

## 二、今天修的具体两个 bug（都是我自己写的）

| bug | 现象 | 根因 | 修法 |
|:--|:--|:--|:--|
| 大纲永远降级 | `degraded: true`，`parts` 为空，报 `'report_brief'` | `OUTLINE_USER_TEMPLATE` 要 `{report_brief}`、`{events}` 两个占位符，代码只传了 `body` | 传 `report_brief=_report_brief(report)` + `events=逐章事件表` |
| 人物卡 2/3 空壳 | 卡里全是 `[待作者确认]` | 让模型把整张 Markdown 塞进 JSON 字段，引号/换行一多就解析失败 | 新增 `pipeline.render_text()`：纯文本生成，不解析 JSON |

修完实测（run 20，《电话那一边的母女》）：

```
outline degraded=False
logline: 我因无聊结识周薇并发生亲密关系，随后在职场与旧友间卷入利益、欲望与体面的隐秘拉扯。
part 1 第一章：偶遇与暗涌 [1,1]
pacing 1 · interface 1 · chapterPlan 1
```

## 三、本地模型 vs 对接：怎么一眼分清

打开 `/longform` 页头或 `GET /api/v1/longform/model-log`：

| 症状 | 说明 | 看哪里 |
|:--|:--|:--|
| `state: busy` 长时间不动 | 模型在算（输出 7–9 t/s，6k 输入约 3–4 分钟/批） | `entries` 里 `phase=start` 的时间 |
| `error` + `Connection refused` | 端点没了（节点重启换端口 / 进程崩） | `endpoint` 字段，系统会自动切到下一个能答的 |
| `error` + `503 structured_output_failed` | 网关不支持 json_object / 输出被截断 | 已在 `llm_client` 自动退回普通模式 |
| 失败但不是上面两种 | 模型输出不合格（JSON 不完整） | 批次 `error` 字段 + `schemaIssues` |

## 四、现在怎么用

1. 页面选书 → 开始分析（`LONGAN_MAX_INPUT_TOKENS=6000 / OUTPUT=4000` 是当前生产值）。
2. 跑到 `done` 时，大纲、前 3 章细纲已经在了；标签页直接能看、能下载 MD。
3. 想改方向：改大纲 JSON 或在大纲页重新生成；细纲按章补（`?chapters=1,2,5-8`）。
4. 人物卡：点「生成人物卡」，现在是纯 Markdown 输出，模型失败才走兜底。
5. 复写：`POST /runs/{id}/rewrite` 逐章出正文 → `assemble` 拼成 `book.md/.txt`。

## 五、还没做的

- 39 章整本一次跑完没测（模型输出只有 7–9 t/s，整本 4–6 小时）；
- 大纲幕划分在只有 1 章时只能是 1 幕，章数够多才会正常分幕；
- 人物卡质量仍取决于逐章档案厚度，档案薄的配角会大量 `[待作者确认]`（这是设计，不编造）。
