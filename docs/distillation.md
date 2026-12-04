# 全书蒸馏（小说蒸馏）设计与实现

> 版本：distill-v1 · 2026-12-04
> 代码：`app/services/style_fingerprint.py`、`app/services/distiller.py`、`app/db/distillation_repo.py`、`app/api/routes/distillation.py`、`dashboard/distill.html`
> 迁移：`migrations/008_book_distillation.sql`

## 一、为什么这么拆（调研依据）

"小说蒸馏"在工程上不是一次大模型调用，而是**分层 map-reduce**。三条公开依据：

| 来源 | 做法 | 本系统的取舍 |
|:--|:--|:--|
| **BookNLP**（`booknlp/booknlp`，953★，MIT） | 书籍级 NLP 管线：人物识别 → 别名与指代消解 → **对白归属** → 人物画像 | 采纳"人物卡片 + 人物关系"作为独立一层；不引入其 NER 模型，改用 LLM 从章级档案聚合，避免再装一套深度学习依赖 |
| **BooookScore**（`lilakk/BooookScore`，ICLR 2024） | 长文档摘要必须**分段摘要再合并**，并评估一致性与连贯性，避免整本一次塞进模型导致幻觉/丢内容 | 采纳"逐章 map → 全书 reduce"；章级档案落库，可断点续跑 |
| **ai-novel-screenplay-analyzer**（`ops120/...`，中文长篇小说分析工作台） | 人物关系、章节脉络、**关系演化**、断点恢复、私有部署 | 采纳"关系带 turning_chapter（转折章）"与"进度落库可续跑" |

同时对齐本机既有资产：`小说工厂\TRAE技能包\文风偏好.md`（P1–P26，2135 行）里的判断维度——句法指纹、场景四立、心理潜流、章末钩子、称谓堕落链——被落成"技法 + 配方 + 禁忌"三段，而不是泛泛的文学评论。

## 二、四层结构

```
第 1 层  章级档案（每章 1 次 LLM）
   summary / function / conflict / hook / pov
   emotion_curve[3] / characters[] / techniques[] / golden_lines[]

第 2 层  人物与关系（全书 1 次 LLM）
   characters[]: name aliases role goal arc voice first_chapter key_chapters[]
   relations[]:  source target type tension turning_chapter

第 3 层  全书综合（1 次 LLM）
   genre premise theme structure pacing
   narrative_devices[] motifs[] strengths[] weaknesses[]
   techniques[]: name how example_chapter reusable
   recipe: voice_rules / scene_template / dialogue_rules / hook_rules / taboo / imitation_prompt

第 4 层  文风指纹（纯 Python，0 次 LLM，0 成本，可复算）
   句长分布 · 对话占比 · 段落形态 · 标点密度 · 用字丰富度 · 四字格密度
   比喻/感官词密度 · 逐章节奏曲线
```

**关键设计：数字不交给模型。** 句长、对话比、标点密度这类可计算的东西由 `style_fingerprint.py` 从正文直接算，LLM 只做判断（结构、技法、配方）。这样：

- 同样的书重复跑，指纹完全一致；
- 模型换掉，指纹不变，只有判断会变；
- 报告里"文风指纹"表的每个数字都能被人工复核。

## 三、数据落地

表 `book_distillations`（独立于 `books.status`，不污染索引状态机）：

| 列 | 用途 |
|:--|:--|
| `status` | pending / running / ready / failed |
| `stage` | `fingerprint` / `chapter:N` / `characters` / `synthesis` / `done` |
| `progress_current/total` | 面板进度条 |
| `fingerprint` | `{metrics, notes}` |
| `chapter_profiles` | 章级档案数组（每章完成即写，故障可续） |
| `characters` / `relations` | 人物与关系 |
| `structure` / `techniques` / `recipe` | 全书综合 |
| `report_md` | 完整 Markdown 报告 |
| `model` / `prompt_version` | 可追溯是哪个模型、哪版提示词产出的 |

唯一键 `(book_id, version)`，重跑同版本会覆盖，换版本保留历史。

## 四、接口

| 方法 | 路径 | 说明 |
|:--|:--|:--|
| POST | `/api/v1/books/{id}/distill` | 启动蒸馏（后台线程），返回 run_id / 章节数 / 模型 |
| GET | `/api/v1/books/{id}/distillation` | 最新一次结果（含进度、全部 JSON、report_md） |
| GET | `/api/v1/books/{id}/distillation/report.md` | 下载 Markdown 报告 |
| GET | `/distill` | 面板页（选书 → 开始 → 进度 → 报告 → 下载） |

防重入：同一本书已有 `running` 时返回 409。没有章节文本时返回 409 并提示先索引。

## 五、模型可替换

`.env` 新增：

```ini
DISTILL_MAX_INPUT_CHARS=8000      # 单章喂给模型的字符上限
DISTILL_LLM_BASE_URL=             # 空 = 复用主 LLM
DISTILL_LLM_MODEL=                # 空 = 复用 LLM_MODEL
DISTILL_LLM_API_KEY=
```

用途：显卡只有一张时，蒸馏可以借用**当前正在跑的那个 35B**（例如换到 8099 端口的实例），不必和主配置抢 8080。

## 六、已知限制

- 每章 1 次 LLM 调用，10 章 + 2 次聚合 ≈ 12 次请求；本机 3.8 t/s 时约 30–40 分钟。
- 单章超过 `DISTILL_MAX_INPUT_CHARS` 会被首/中/尾采样，长章中段细节可能丢失；需要全文可调大该值。
- 人物识别靠 LLM 从章级档案聚合，不读全文，极小配角可能漏。
- 目前只处理已有 `chapters` 文本的书（先完成索引）。
<!-- autopublish check: watcher picks up source changes and pushes -->
