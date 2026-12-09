# 原有项目审计与复用清单（longform V1.0 前置）

> 审计对象：`/home/dev/novel-rag`（= 笔阵 · 范本观察台，端口 8000，Docker 容器 `novel-rag-app-1`）
> 审计时间：2026-12-05
> 结论：长篇文学分析**没有重写任何既有模块**，十个审计点里 7 项直接复用、3 项只读复用其数据

## 一、逐项确认

### 1. TXT 导入与编码处理 —— 复用，未改

- 入口：`POST /api/v1/books/upload`（`app/api/routes/books.py:120`），支持 `.epub/.txt/.md`
- 编码：`app/utils/text_encoding.py` 的 `transcode_text_file()`：BOM 优先 → UTF-8 → GB18030/Big5/UTF-16/CP1252 打分，落盘统一为 UTF-8
- SHA-256：`app/utils/epub.py:sha256_file`，注册时写 `books.source_sha256`（唯一键）
- 长篇分析直接读 `books.source_path` + `source_sha256`，不重复实现导入、不重复算哈希

### 2. 文本切分机制 —— 复用章节层，新增长篇批次层

- 章节：`app/utils/text.py:split_chapters()`（正则识别「第X章/Chapter N/序章」+ Markdown 标题），落 `chapters` 表（book_id, chapter_index, title, raw_text, char_count, 段落区间）
- 场景：`app/services/splitter.py:split_chapters_into_scenes()`（规则：分隔线 / 时间地点副词边界）
- **长篇分析用的是章节层**：`chapters.raw_text` 作为 L0 文本；原场景切分不动

### 3. llama.cpp 模型请求方式 —— 复用客户端

- `app/clients/llm_client.py`：`OpenAICompatibleClient`（`/v1/chat/completions`）、`FallbackJsonClient`、`CodexExecClient`
- 关键行为：进程内**全局单飞锁**（`_GLOBAL_LLM_LOCK`）、`chat_template_kwargs.enable_thinking=false`（避免思考烧光 max_tokens 导致 content 为空）、JSON 抽取 `extract_json_object`、409 显存崩溃给可读原因、`_wait_ready` 冷启动等待
- 长篇分析通过 `build_llm_client(settings)` 复用，另加 `LONGAN_LLM_*` 可选独立端点

### 4. 原有观察提示词 —— 只读参考，不改

- `app/prompts/annotation/v1.py`、`style_signature/v1.py`、`scene_quality/v1.py`、`scene_splitting/v1.py`、`intimacy/v1.py`、`assembly/v1.py`、`reference_evaluation/v1.py`、`query_parsing/v1.py`、`rerank/v1.py`
- 长篇分析的提示词独立成 `app/prompts/longform/v1.py`（`PROMPT_VERSION=longform-v1`），不 import、不改动以上任何文件

### 5. 结构化结果解析 —— 复用 JSON 抽取，新增严格 schema

- 复用：`extract_json_object()`（代码围栏 / 裸 JSON / 正则兜底）
- 新增：`app/services/longform/schema.py` 归一化 8 个必需字段，缺字段写 `schemaIssues`，长度上限逐字段截断；
  证据逐条与批次正文比对，写 `verified: true/false`

### 6. 分批调用机制 —— 复用「逐单元串行 + 落库」的模式，新增 Token 预算

- 原有：`BookDistiller` 一章一次（`distiller.py:_profile_chapter`），`sample_profiles()` 等距取样控制 reduce 体量
- 新增：`longform/splitter.py` 按真实 Token 装批（章节优先、超预算按段落切），`pipeline.py` 逐批串行
- 两者互不调用：长篇分析失败不会写 `book_distillations`

### 7. 结果保存方式 —— 复用 PostgreSQL，新增三张独立表

- 原有：`books / chapters / scenes / book_distillations / technique_cards / run_logs …`（`migrations/001–012`）
- 新增：`longform_runs / longform_batches / longform_summaries`（`migrations/013`），只新增不改表结构
- 写入用 SQLAlchemy `text()` 原生 SQL，JSONB 字段 `cast(:x as jsonb)`

### 8. 暂停与断点恢复 —— 原有蒸馏无暂停，长篇分析新增

| 能力 | 原有共享 | 长篇分析 |
|:--|:--|:--|
| 断点续跑 | 每章落 `chapter_profiles`，`len(saved)==len(chapters)` 才复用 | `longform_batches.status` 逐批落库 + `cache_key` 跨 run 复用 |
| 暂停 | 无 | `longform_runs.status='paused'`，批次间轮询生效 |
| 异常退出 | 无显式回收 | `recover_running()`：running → pending，run → paused |

**不碰**：`books.status` 状态机、`book_distillations.status`。

### 9. 已有界面与功能入口 —— 只加一个页

- 原入口：`/dashboard`（导入、索引观察、检索实验、写作参考）、`/distill`（全书蒸馏）、`/cards`（技法卡）
- 新增：`/longform`（长篇文学分析），并在 `/dashboard` 导航追加「⑦ 长篇分析」
- 复用样式变量（`--paper/--red/--serif` 等）与 `distill.html` 的交互范式（选书 → 开始 → 轮询 → 下载）

### 10. 日志与错误处理 —— 复用 run_logs

- `app/services/run_log.py:log_event()` 写 `run_logs`（book_id/job_id/stage/level/message/detail）
- 长篇分析每个关键动作调用它：切分完成、批次完成（带 prompt/completion tokens、t/s）、缩小重跑、失败原因、导出完成
- 错误分类：`StorageError`（客户端）、上下文溢出（关键字识别）、模型空输出 / JSON 不可解析（客户端抛出）、单批失败重试 N 次后置 `failed`

## 二、复用 / 新增一览

| 模块 | 状态 | 说明 |
|:--|:--|:--|
| `app/api/routes/books.py` | 未改 | 导入、索引、日志接口 |
| `app/utils/text_encoding.py` | 未改 | 编码识别 |
| `app/utils/text.py` | 未改 | clean/章节/段落/取样 |
| `app/services/splitter.py` | 未改 | 场景规则切分 |
| `app/clients/llm_client.py` | 未改 | 模型调用 |
| `app/services/run_log.py` | 未改 | 运行日志 |
| `app/db/postgres.py` | 未改 | 原有仓储 |
| `app/services/distiller.py` 等 | 未改 | 全书蒸馏 |
| `dashboard/index.html` | **+1 行** | 导航入口 |
| `app/main.py` | **+2 处** | 挂载 router、`/longform` 页面 |
| `app/config.py` | **+8 行** | `LONGAN_*` 配置 |
| `compose.yaml` | **+1 行** | migrate 追加 013 |
| `app/prompts/longform/*` | 新增 | 提示词 v1 |
| `app/services/longform/*` | 新增 | tokens/splitter/schema/pipeline/export |
| `app/db/longform_repo.py` | 新增 | 三张表的读写 |
| `app/api/routes/longform.py` | 新增 | 14 个接口 |
| `dashboard/longform.html` | 新增 | 长篇分析页 |
| `migrations/013_longform_analysis.sql` | 新增 | 三张表 |
| `scripts/longform_probe.py` | 新增 | 能力探测 + 分档测试 |
| `docs/longform.md`、`docs/longform.md` 本文件 | 新增 | 设计与审计 |

## 三、刻意没做的事

- 没有把长期跑批塞进 `AutoPipeline`（它管的是「导入 → 索引 → 蒸馏」，长篇分析是独立研究任务）
- 没有改 `books.status` 的枚举（避免污染索引状态机）
- 没有引入向量库 / GraphRAG / LangChain / LlamaIndex 依赖：本机只有一张 3070（8GB）+ 35B MoE，
  再部署 BGE-M3 会挤掉模型显存；第一版证据复核用 PostgreSQL LIKE + 章节表
- 没有并发跑多个批次：单卡单实例，并发只会把上下文和内存同时压垮
