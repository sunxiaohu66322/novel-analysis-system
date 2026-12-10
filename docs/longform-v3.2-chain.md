# 长篇分析 v3.2：一键整条链 + 模型稳定性

> 2026-12-10 · 页面 `/chain`（总控）· 接口 `/api/v1/books/{id}/chain`

## 一、功能整合

原来是 7–8 个分散页面，现在收敛成三层，**第一层一次跑到底**：

| 层 | 页面 | 干什么 | 出问题怎么办 |
|:--|:--|:--|:--|
| **总控（新增）** | `/chain` | 选书 → 「一键跑通」→ 索引 → 长篇分析 → 大纲 → 细纲 → 人物卡，一条线程跑完 | 每步都能在页面上**单独重跑**（`POST /books/{id}/chain/step/{analysis\|outline\|beats\|cards}`） |
| 观察台（原有） | `/dashboard` | 导入、索引观察、检索、写作参考 | 上传后「自动开始索引」现在会**接着触发一键链** |
| 专项（原有 + 新增） | `/longform` | 长篇分析详情：批次、阶段汇总、大纲/细纲/复写包/人物卡四个标签、复写与成书 | 单章细纲、单批重试、复写单章、装配 |

`dashboard` 导航最前面加了「⓪ 总控」，导入页的「开始索引」不再是终点。

## 二、模型稳定性：这次的失败到底是谁的问题

你贴的那段日志：

```
[18:27:15] 模型调用失败 · qwen3.6-35b-a3b-custom-joyfo
  {"error":"LLM response does not contain a valid JSON object","attempt":2,
   "endpoint":"http://host.docker.internal:8080/v1/chat/completions"}
[18:27:35] 模型返回成功 · ... {"prompt_chars":3025,"content_chars":34}
```

**这是 split（切场景）阶段**，不是 T模型挂了：

| 观察 | 说明 |
|:--|:--|
| `prompt_chars=3025, content_chars=34` | 模型只回了 34 个字，不是超时也不是断连 |
| 30 秒后同一端点重新成功 | 连接是好的、模型是活的 |
| 任务是"给段落编号判断场景边界" | 这是**最容易踩坑的小任务**：模型很容易回一句"好的，我来分析如下……"而不是纯 JSON |

根因是三件事叠加：

1. **小任务 + 长系统提示**：系统提示长，模型倾向于"先解释再给结果"，JSON 抽取失败；
2. **失败即等于"整窗一个场景"**：原代码一旦解析失败就把整个窗口当一个场景，**不重试、不降级**；
3. **v1 提示词不喂 schema**：只有文字描述，没有"只许回 {\"boundaries\":[...]}"的强制示例。

修法（已上线）：

| 改动 | 文件 | 效果 |
|:--|:--|:--|
| 短系统提示重试 | `app/clients/llm_client.py` `SHORT_SYSTEM` | 第一次失败后换极短指令再问一次 |
| 二次失败用规则切分 | `app/services/llm_splitter.py` | 按分隔线/时间地点副词切，**不再"整窗一个场景"**，索引不会因模型一次抽风而失真 |
| 结构化输出失败自动降级 | `llm_client` | 网关 400/422/5xx 自动去掉 json_object 再试 |
| 端点自动发现 | `longform/pipeline.py` | `/props` → `/v1/models` → 真调一次；8080/8081 都试 |
| 调用日志 | `model-log` + 页头 | 每次调用记 endpoint/耗时/错误，"是模型慢"还是"连接断"一眼分清 |

实测：run 22 走一键链，索引 → 分析 → 大纲 → 细纲 → 人物卡全部 `done`，**没有再出现 JSON 解析失败**。

## 三、一键链实测（《电话那一边的母女》）

```
[0–12] running analysis  index=done
[13]   analysis=done
[14]   completed           index/analysis/outline/beats/cards = done
outline: parts=1, degraded=False
beats:   1 章
```

耗时：索引秒级（已有章节）+ 分析约 10 分钟（含 L2 六个维度、L3、大纲、前 3 章细纲）+ 人物卡队列。

## 四、每一步单独重跑

```bash
curl -X POST http://127.0.0.1:8000/api/v1/books/3/chain            # 一键
curl -X POST http://127.0.0.1:8000/api/v1/books/3/chain/step/outline
curl -X POST http://127.0.0.1:8000/api/v1/books/3/chain/step/beats
curl -X POST http://127.0.0.1:8000/api/v1/books/3/chain/step/cards
curl http://127.0.0.1:8000/api/v1/longform/chain/1                  # 看流程状态
```

`longform_pipelines.steps` 记每一步 `pending/running/done/failed`，页面按步显示；失败不会让整本书卡住。

## 五、还没做

- 一键链里的 `rewrite` / `assemble` 默认不跑（模型输出 7–9 t/s，整本复写要几小时），需要时在 `/longform` 的「复写与成书」里按章触发；
- 索引阶段的共享 LLM 客户端在模型长时间抽风时仍会重试到上限，建议页头看到 `error` 就先看一眼模型日志再动手。
