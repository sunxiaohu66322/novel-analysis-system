# 长篇文学分析（longform）设计与实现

> 版本：longform-v1 · 2026-12-05
> 入口：`http://127.0.0.1:8000/longform`（观察台导航「⑦ 长篇分析」）
> 代码：`app/services/longform/*`、`app/db/longform_repo.py`、`app/api/routes/longform.py`、`app/prompts/longform/v1.py`、`dashboard/longform.html`、`scripts/longform_probe.py`
> 迁移：`migrations/013_longform_analysis.sql`（只新增表，不动原有表）

## 一、它和「全书蒸馏」是什么关系

| 维度 | 全书蒸馏（原有，不动） | 长篇文学分析（新增） |
|:--|:--|:--|
| 输入单位 | 章（固定一章一次） | 真实 Token 预算动态批次（可跨章、可拆章） |
| 预算依据 | 字符上限 `DISTILL_MAX_INPUT_CHARS` | llama.cpp `/tokenize` 真实 Token + 上下文安全余量 |
| 汇总 | 章档案 → 人物 → 全书（3 层） | L1 批次研究 → L2 阶段汇总 → L3 全书报告（可插中间层） |
| 断点 | 每章落库，可续 | 每批落库 + cache_key 复用 + 失败批次缩小重跑 |
| 输出 | Markdown 报告 | 结构化研究 JSON + 报告 + YTX 拆书资产包（ZIP） |
| 存储 | `book_distillations` | `longform_runs` / `longform_batches` / `longform_summaries` |

两者互不写入对方表；长篇分析失败不会影响索引状态机与蒸馏结果。

## 二、四层结构

```
L0  原始文本（books.source_path，SHA-256 与库内一致）
L1  「批次研究」：每批一次模型调用，输出
    coverage / narrativeThemes / characterFunctions / worldRules
    styleFindings / methodFindings / evidence / uncertainties
L2  「阶段汇总」：相邻批次合并，保持顺序，合并重复、核对矛盾、区分局部/长期特征
L3  「全书报告」：覆盖率、题材、主要/辅助/背景叙事、主角、人物功能、规则、因果链、语言、方法
导出 「YTX 拆书资产」：style-analysis.json/md、style-assets.json、method-assets.json、
    method-report.md、拆书说明.txt、progress.json、manifest.json + ZIP
```

## 三、Token 预算（不假设宣传上下文）

`app/services/longform/tokens.py`：

1. `GET /props` 读 `n_ctx`、`total_slots`、`model_path`、`build_info`、chat template 能力；
2. `GET /slots` 读单槽 `n_ctx`；
3. `POST /tokenize` 是唯一计数口径（缓存按 sha1 文本）；
4. 预算公式：`safe_total = n_ctx × (1 − margin)`；`max_prompt = min(用户上限, safe_total − 输出预留 − 220 模板开销)`；正文预算再乘 0.95。

接口不返回的东西明确标记 unavailable：GPU 卸载层数、KV Cache 类型、显存峰值（需外部 `nvidia-smi` 采样）。

## 四、切分

`splitter.py`：章节完整性优先。先把「章 → 行号区间 + 正文」建表，再按真实 Token 贪心装批；
单章超预算才按空行切段落；单段仍超预算才按句末标点硬切（标记 `paragraph_hard_cut`）。
每批落库：`batch_index / chapter_start / chapter_end / start_line / end_line / token_count /
char_count / input_hash / cache_key / split_reason`。

`cache_key = sha256(sourceHash | batchIndex | promptVersion | modelFingerprint | inputHash)`。
输入文本、提示词版本、模型（含量化与 ctx）任一变化，键就变，只重算受影响批次及其上级汇总。

## 五、调度与恢复

| 能力 | 实现 |
|:--|:--|
| 自动跑完所有待处理批次 | `_map_stage` 里取 `status='pending'` 的最小 batch_index |
| 串行 | 单线程；模型客户端本身有全局锁，不并发打单卡 |
| 暂停 / 继续 | 每批前后读 `longform_runs.status`；`paused` 时等待（2s 轮询），`cancelled` 退出 |
| 中途退出恢复 | 重启后 `recover_running()`：`running` → `pending`，run → `paused` |
| 已完成跳过 | `completed` 批次不再调用；跨 run 用 `cache_key` 复用结果 |
| 单批失败重试 | `LONGAN_MAX_ATTEMPTS`（默认 2）；失败写 `error` 与 `attempts` |
| 超时 | 单次调用 `LLM_TIMEOUT_SECONDS`（现 600s） |
| 输出完整性 | 客户端解析 JSON 失败即抛错，进入重试/缩小逻辑 |
| JSON schema 校验 | `schema.py` 归一化 + `schemaIssues` 记录缺字段 |
| 上下文溢出 | 调用前按真实 Token 判定；调用后报错含 context/too long 也判定为溢出 |
| 缩小失败批次 | `_shrink_batch` 按空行拆成两半，追加新批次（`shrink_level` 递增），原批次记 `skipped` |
| 时长与 Token 统计 | `longform_batches.prompt_tokens/completion_tokens/tokens_per_sec/elapsed_ms`，run 级汇总 |

未完成绝不标成功：只有拿到完整 JSON 并归一化后才写 `status='completed'`。

## 六、索引与证据复核

第一版不引入向量库：`GET /api/v1/longform/runs/{id}/search?q=` 走 PostgreSQL `LIKE` 在 `chapters.raw_text` 上检索，
只用于**复核证据**，不参与分析（绝不用检索召回少量文本代替全文分析）。
证据里的 `verified` 字段是逐条比对批次正文得出的（子串命中为 true），对不上不删、只标 false。

BGE-M3 向量检索作为后续可选升级：向量入库需要额外显存与索引服务，第一版不部署。

## 七、YTX（WriterX Hermes）兼容

导出沿用现有拆书资产字段，不新增原有必需字段、不改 35 个推演格子、不碰正式小说项目：

| 文件 | 内容 |
|:--|:--|
| `style-analysis.json` | `schemaVersion/analysisId/status/createdAt/source/scope/channel/samples/features/conclusions/evidence/reportFile` |
| `style-analysis.md` | 同一份数据的 Markdown 报告 |
| `style-assets.json` | `[{name,category,analysisId,features,prompt,forbidden,note}]` |
| `method-assets.json` | 12 条，维度固定：故事结构／开篇钩子／人物动机／人物成长弧线／人物关系／冲突递进／爽点设计／情绪循环／悬念与伏笔／场景推进／章节留存／世界观构建 |
| `method-report.md` | 12 维度详细报告 |
| `拆书说明.txt` | 来源、SHA-256、覆盖率、统计口径 |
| `progress.json` | 批次级进度（本项目附加，不属于原格式） |
| `manifest.json` | 文件清单 + sha256 + 字节数（ZIP 内） |

ZIP 内文件名即为导入接口期望的名字；manifest 只描述本包，不改原 manifest 结构。

## 八、接口

| 方法 | 路径 | 说明 |
|:--|:--|:--|
| GET | `/api/v1/longform/model` | 模型能力、预算、Token 口径 |
| POST | `/api/v1/books/{id}/longform/start?max_input_tokens=&max_output_tokens=` | 建 run + 后台线程 |
| GET | `/api/v1/books/{id}/longform` | 最近一次 run + 批次 + 汇总 |
| GET | `/api/v1/longform/runs/{run_id}` | run 详情（含 `running` 标记） |
| POST | `…/pause` `…/resume` `…/cancel` `…/retry-failed` | 控制 |
| GET | `…/report.md` | 全书报告 |
| GET | `…/progress.json` | 详细进度 |
| POST | `…/export` | 生成 YTX 资产（后台） |
| GET | `…/export.zip` | 下载 ZIP |
| GET | `…/search?q=` | 章节全文检索（证据复核） |

## 九、参数

`.env`（都有默认值，不配也能跑）：

```ini
LONGAN_MAX_INPUT_TOKENS=4096     # 单批正文上限
LONGAN_MAX_OUTPUT_TOKENS=2000    # 输出预留
LONGAN_SAFETY_MARGIN=0.15        # 上下文安全余量，不得低于 0.15
LONGAN_TEMPERATURE=0.25
LONGAN_MAX_ATTEMPTS=2
LONGAN_LLM_BASE_URL=             # 空 = 复用 LLM_BASE_URL
LONGAN_LLM_MODEL=
LONGAN_LLM_API_KEY=
```

## 十、回滚

```bash
cd /home/dev/novel-rag
# 1) 代码回滚到本次改动之前
git stash                      # 或 git checkout -- app dashboard scripts compose.yaml
# 2) 镜像回滚
docker compose build app migrate && docker compose up -d app
# 3) 数据表可留可删（原功能不读这三张表）
docker compose exec postgres psql -U rag -d novel_rag \
  -c "drop table if exists longform_summaries, longform_batches, longform_runs;"
```

`.env` 里新增的 `LONGAN_*` 键不删除也不影响原有功能（未知键由 `extra="ignore"` 忽略）。

## 十一、已知限制

- 单模型单机：一次只跑一个 run；两个 run 同时启动会排队在全局模型锁上。
- 提示词版本变化会整体重算（cache_key 含 promptVersion），这是有意为之。
- 章级证据行号依赖源文件仍在 `BOOK_SOURCE_DIR`；源文件缺失时退回章节文本，行号为按章文本估算。
- 总结层严格按照 token 预算分组；超长书的 L3 会对阶段报告做等距取样，并在报告里标注 `stageSampled`。
