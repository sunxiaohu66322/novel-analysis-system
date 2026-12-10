# 模型加载失败 + 批次截断：根因与修复（2026-12-11 凌晨）

## 一、"3.6 模型一直不加载"是谁的问题

两个独立故障叠在一起，都不是模型质量或网络问题。

### 故障 1：上下文 65536 装不进 8GB 卡（引擎自己退出）

Strata 引擎日志原文（`Strata\launch\ud-q4_k_xl-64k-int8.engine.log`）：

```
strata-q36: context 65536 cells, ... K / V cache --kv fp8 (int8) (1.02 KiB per token)
strata-q36: a context of 65536 tokens does not fit on this graphics card:
            its conversation memory needs 0.88 GiB and only 0.27 GiB is free after the model.
            Start it again with a shorter context (16384...)
```

- 模型本体：权重 1.65 GiB + 路由专家 2.19 GiB ≈ 3.84 GiB 显存
- 65536 上下文的 KV：0.88 GiB
- 剩余只有 0.27 GiB → **引擎拒绝启动并退出**
- 之前能跑，是因为更早用的是 8192（llama.cpp 8081）或运行配置被改成了 65536

### 故障 2：管理器"启动"按钮打不通（7990 控制台没在跑）

`模型对话台.py` 的启停**一律转发** `http://127.0.0.1:7990`（唯一控制出口）。
状态接口原文：

```
{"ok": false, "ctl": "127.0.0.1:7990", "err": "控制台 7990 连不上：URLError ... 10061"}
```

所以从管理器点"启动"必然失败——**它不是模型的问题，是控制台进程没起来**。

## 二、修了什么

| # | 改动 | 位置 |
|--:|:--|:--|
| 1 | `--max-context` 65536 → **16384**（args / args_written / args_derived 三处同步） | `Strata\launch\ud-q4_k_xl-64k-int8.json`（已备份 `.bak-<时间戳>`） |
| 2 | 卸载 Ollama 的 nomic-embed-text，释放 335 MB 显存给主模型 | `POST /api/generate {keep_alive:0}` |
| 3 | 用 `strata serve --profile ... --host 0.0.0.0 --port 8080` 拉起推理服务 | 日志 `launch\serve-16k.out.log` |
| 4 | 重新拉起 7990 控制台（管理器的启停按钮恢复） | `Novel-RAG\scripts\model-agent.ps1` |

启动后实测：

```
/v1/models → status.value=loaded, max_context_length=16384
/props     → n_ctx 16384, total_slots 1
/slots     → n_ctx 16384
chat       → finish_reason=stop, 正常返回
管理器     → strata running=true, n_ctx=16384
7990       → {"llama_ready":true,"ollama_ready":true}
显存       → 7715 / 8192 MiB
```

> 说明：16384 比 65536 小，但**聊书/拆书用不到 64k**（单批正文 3000–6000 token）。
> 想回到更大上下文，必须换卡或把专家全部放 CPU（会慢 3–5 倍）。

## 三、"JSON 不合法"的真因：输出额度只有 2000

用 run 23 真实失败批次（正文 2923 token、提示 7447 字）复现，只改 `max_tokens`：

| max_tokens | 结果 | 输出 token | 结尾 |
|--:|:--|--:|:--|
| **2000**（原值） | `finish_reason=length`，JSON 不闭合 | 2000（撞满） | 截在 `"雏田在紧缚状态下因过度` |
| **4000** | `finish_reason=stop`，完整闭合 | 2287 | `…会成后续情节的伏笔"}]}` |
| 2000 + json_object | 网关 502 structured_output_failed | — | — |

即：**模型要写 2287 token，只给了 2000**。v3 加了逐章档案（章节/节拍/刀口），输出量翻倍，而预算还是 2000。

### 修复

1. **动态输出预算** `_output_need()`：按正文 token 估（0.8×2.2+800），下限 4000、上限 8000。
2. **截断识别**：客户端把 `finish_reason=length` 抛成 `TruncatedOutputError`；不再当成"模型乱答"。
3. **先放大再拆小**：截断重试时先把输出额度翻倍（+2500，封顶 8000），第二次仍截断才拆批——避免把批次越拆越多、总时长反而更长。
4. **预算按真实上下文封顶**：run 里记的 `ctx_size` 可能是旧的 131072，现在取 `min(run.ctx, 端点 ctx)`。

### 修复后实测（run 23 继续跑）

```
batch 23  prompt 4743  max_out 7088  →  输出 2112 tok  135s  ✓
batch 25  prompt 3794  max_out 5418  →  输出 1677 tok   99s  ✓
batch 27  prompt 4654  max_out ...   →  输出 1669 tok  118s  ✓
模型日志：error = 0
run 23：14/46 批完成，失败 0，速度 14–17 t/s（比之前 7–9 快，因为 16k 上下文不再挤压显存）
```

## 四、回滚

```powershell
# 上下文回 64k（会再次装不下，仅作记录）
Copy-Item "F:\...\Strata\launch\ud-q4_k_xl-64k-int8.json.bak-<时间戳>" "F:\...\ud-q4_k_xl-64k-int8.json"
# 代码回滚
cd /home/dev/novel-rag && git checkout -- app/clients/llm_client.py app/services/longform/pipeline.py
```

## 五、仍需要的操作（未自动化）

- Strata 服务与 7990 控制台是**手工拉起的**，没有开机自启项。要长期稳定，需要把它们加进启动项/计划任务（我可以做，需你确认）。
- 16384 上下文下，单批正文建议 ≤ 4000 token；超过会有 `pre_call_budget` 拆批，属正常保护。
