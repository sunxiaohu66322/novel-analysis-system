# 长篇分析 v3：从"拆书"到"装车"的完整链路

> 2026-12-10 · 提示词版本 `longform-v3` · 端口 8000 · 页面 `/longform`
> 目标：拆书资产 → 大纲 → 细纲 →（人物卡 / 刀口 / 流水线）→ 复写（外部 API）→ 成书，一条链跑通，
> 原书不当模板复制，只当"这台车"的装配图；改哪些地方由你在页面上调整。

## 一、链路总览

```
原文 TXT（原有导入，未改）
  └─ L1 批次研究（v3 每批多两类点）
       逐章档案 + 接口槽位 slots（刀口）+ 成人档位 S/A/E
  └─ L2 分维度阶段汇总（themes / characters / world / style / methods / events）
       每次只喂一种材料 → 不再"阶段材料超预算就等距取样丢章"
  └─ L3 全书报告
       题材 / 结构 / 复写判断 forming / 结构角色 castRoles / 通用修法 commonFixes
  ├─ 大纲 outline.json/.md      幕/卷 + 节奏钩子 + 情节线 + 伏笔 + 逐章计划 + 接口位
  ├─ 细纲 beats/第NNNN章.*      每章节拍表，含【展开】段与字数
  ├─ 人物卡 cards/名字.md       WriterX 人物库格式（一~十节），缺项写[待作者确认]
  ├─ 刀口 slots.json/.md        原文一笔带过的位置与建议写法
  ├─ 流水线 pipeline.json/.md   上述一切打包成一份，任何外部 API 拿同一个文件都能产同一本书
  └─ 复写 rewrite/ + book.md/txt
       逐章生成 → 装配成书
```

## 二、这次修掉的问题（都是今天实测出来的）

| 问题 | 现象 | 修法 |
|:--|:--|:--|
| 页面一加载就报 `renderChapterEvents is not defined` | 整个页面按钮全挂，点"生成大纲"也报错 | 把调用改成已定义的 `loadChapterEvents()`；去掉会自动刷新覆盖正文的 20 秒定时器；`node --check` 自检 |
| L2 阶段材料超预算 → 等距取样 | 长书阶段汇总只读一部分章节，报告谎称"全书" | 改成**按维度分次汇总**，每次只喂一个维度 |
| Strata 在 8080 但不支持 `/props` | 上下文读成 0，预算失真 | 端点发现：`/props` → `/v1/models`（读 `max_context_length`）→ 真调一次短请求 |
| 端点写死在 `.env` | 节点重启后端口变了，表现为"模型挂了" | `discover_endpoints()` 多候选探测 + 失败自动切换 + 模型日志留痕 |
| json_object 模式截断 | 网关回 502/503 structured_output_failed | `llm_client` 遇 400/422/5xx 自动退回普通文本模式，JSON 从正文里抽 |
| 估算口径 | 没有 `/tokenize` 时估算失真，误判超限把每批拆碎 | 校准为 0.63 token/汉字；估算模式不再当拆批判据 |
| 超时 | 6k 输入 + 1.7k 输出实测 222 秒 | `LLM_TIMEOUT_SECONDS=1800`，`LONGAN_TEMPERATURE=0.2` |

## 三、模型诊断（页头 + `/api/v1/longform/model-log`）

每次真实调用记一行：`phase(start/done/error/switch)`、端点、模型、prompt/completion tokens、耗时、t/s、错误原文。
页头一句话状态由 `summarize()` 给出：`ok / busy / error / idle`。

实测（Strata 8080，Qwen3.6-35B-A3B 自定义，131072 上下文）：

| 批次 | 提示 tok | 输出 tok | 耗时 | 输出 t/s |
|:--|--:|--:|--:|--:|
| L1 v2 版（3.6k 输入） | 3609 | 1719 | 222s | 7.75 |
| L1 v3 版（6.4k 输入，含逐章档案） | 6373 | 1675 | 228s | 7.35 |

结论：这台机器**输出侧约 7–9 t/s**，瓶颈在生成不在读入；一本 39 章的书 ≈ 60–80 批 ≈ 4–6 小时。
"模型坏了"多数情况是端点/排队/截断，模型日志能直接分清。

## 四、参数（生产建议）

```ini
LLM_BASE_URL=http://host.docker.internal:8080/v1   # Strata 主模型；8081 是 joyfox 备用
LLM_TIMEOUT_SECONDS=1800
LONGAN_MAX_INPUT_TOKENS=6000      # 实测单批正文 ≈ 5200 token 时输出稳定
LONGAN_MAX_OUTPUT_TOKENS=4000     # L1 要写逐章档案 + 槽位，低于 3000 会截断
LONGAN_TEMPERATURE=0.2
LONGAN_MAX_ATTEMPTS=3
```

## 五、接口（新增部分）

| 方法 | 路径 | 说明 |
|:--|:--|:--|
| GET | `/longform/model` | 端点列表（ok/answers/ctx）+ 预算 + tokenizer 口径（5 分钟缓存） |
| GET | `/longform/model-log` | 调用日志：state、slowest、entries |
| POST/GET | `/runs/{id}/cards` | 生成/查看人物卡（`?limit=8&names=甲,乙`） |
| GET | `/runs/{id}/cards.json` `.md` `/{name}.md` | 下载 |
| POST | `/runs/{id}/cards/export` | 写入 WriterX：`{book_dir, mode: files\|api}` |
| GET | `/runs/{id}/slots` `.json` `.md` | 接口槽位（刀口） |
| GET | `/runs/{id}/pipeline.json` `.md` | 复写流水线包 |
| POST | `/runs/{id}/rewrite?chapters=1,2` | 逐章复写（散文模式，不套 JSON） |
| GET | `/runs/{id}/rewrite`、`/rewrite/{chapter}.md` | 进度 / 单章 |
| POST | `/runs/{id}/assemble` | 装配 `book.md` / `book.txt` |
| GET | `/runs/{id}/book.md` `.txt` | 下载成书 |

## 六、人物卡对接 WriterX（真契约，不是猜的）

从 `@writerx/dsh-client-ui-character-cards` 源码核对：

- 卡目录：`<作品目录>/设定/人物库/<名字>.md`，索引 `设定/人物库.md` 由插件汇总，**不手改**。
- 插件 HTTP：`/writerx-character-cards/api/{books,list,read,save,scan,prompts}`；
  `save` 需要 `{dir, name, text, mode: create|patch}`，卡内必须有 `# 名字`；patch 按 `## 标题` 整节替换。
- 插件挂在 WriterX 自己的 webServer（进程内），**没有独立端口**；要 API 写入需 WriterX 运行。
- 没有 API 时用 `mode: files`：只写进你指定的作品目录 `设定/人物库/`，已有同名卡写成 `名字.new.md`，**绝不覆盖**。
- 卡结构照作者的 `03_完整人物卡生成.md`（V3.2）十节；补全项标 `[创作建议]`，不确定写 `[待作者确认]`。

## 七、刀口与成人段落

- L1 每章可产 `slots`：`{type: 成人段落|加戏位|过渡位|刀口, where, original, writeHere, length}`，
  `adultNote` 标档位 S（点到为止）/ A（有过程有氛围）/ E（正面明写）。
- `slots.json` 汇总所有槽位，页面与 MD 都能看。
- 复写包对带【展开】的节拍写明"本段务必写足 N 字"，并在 system 里声明：成年角色之间、双方自愿的场景按成人方式写清楚；
  未标【展开】的仍按原文含蓄度处理。

## 八、已知未完成（如实）

1. **全书完整跑一遍没有做**：39 章 × 60–80 批 × 约 3.5 分钟 ≈ 4–6 小时，且模型输出侧只有 7–9 t/s。
2. `outline_service` 生成细纲仍是逐章调模型，一章约 2–3 分钟；长书的建议先跑前 3 章验收。
3. 人物卡的质量取决于 L3 的 `characters` 与逐章档案；档案太薄时会大量出现 `[待作者确认]`（这是设计，不编）。
4. 成书装配只做拼装（不改情节），跨章衔接的润色留给你在 WriterX 里改。
5. 8080（Strata）与 8081（joyfox）同时在跑会一起吃显存，跑长任务前建议只留一个。
