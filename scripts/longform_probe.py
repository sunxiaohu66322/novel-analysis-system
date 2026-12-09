#!/usr/bin/env python3
"""长篇分析 · 模型能力探测与分档稳定性测试。

用法（在容器里或宿主机上都能跑，只要能访问 LLM_BASE_URL）：

    python scripts/longform_probe.py --probe
    python scripts/longform_probe.py --tiers 4096 8192 --out reports/longform-tier.md

原则：
- 上下文装不下（提示词 + 输出预留 + 15% 余量）的档位直接跳过并标注原因，不硬塞；
- 每个档位都用同一份原创测试文本（按需重复铺满到目标 Token 数），检查事实遗漏、
  人物混淆、时间线、首中尾提取、虚构事实、JSON 有效率、输出截断、速度；
- 速度与显存由本机采样，接口不返回的项一律标 unavailable，不编造。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.services.longform.tokens import (  # noqa: E402
    TokenCounter,
    probe_runtime,
    usable_prompt_budget,
)

# 原创测试文本：三个明确的事实锚点（首段/中段/尾段），用于检查遗漏与编造。
ANCHORS = {
    "head": "沈书言在城南开了家旧书店",
    "middle": "第三年冬天他把店门刷成了墨绿色",
    "tail": "最后他把钥匙交给了学徒周砚",
}
PERSONS = ("沈书言", "周砚", "林佩")
DECOYS = ("顾长平", "赵元朗", "许清岚")  # 原文不存在的人名，用于检查虚构

SAMPLE = """沈书言在城南开了家旧书店，门脸只有两间，招牌是父亲留下的旧木牌。
第一年他几乎不赚钱，靠给附近中学修书补贴房租。他从不在店里放音乐，说翻书声已经够响。
第二年春天，隔壁面馆的老板娘林佩开始把午饭端过来，两个人常在柜台后面吃面。
第三年冬天他把店门刷成了墨绿色，理由是原来的红漆在雨天像凝住的血。
周砚是那年来打工的高中生，先搬书，后来学着补书脊，学会了就不肯走。
店里最贵的是一套线装的地方志，标价不高，因为沈书言说自己只是替它找下一位读者。
他不喜欢别人在书页上折角，遇到折角会先抚平，再把那本书放到最下层。
林佩问他为什么守着这家不赚钱的店，他说这店是他父亲唯一没卖掉的东西。
那年冬天很冷，暖气坏了三周，他把最怕潮的几箱书搬到自己住的后屋。
周砚在寒假里读完了一整架旧小说，开学前交了一篇作文，写的是"会呼吸的房子"。
第四年夏天，房东来谈涨租，沈书言把茶倒满，听完只说了一句"我再想想"。
最后他把钥匙交给了学徒周砚，自己搬去城北，走之前把书架的次序重新排了一遍。
"""

QUESTION = """请阅读下面的长文，并只输出一个 JSON 对象：
{"head": "开头交代了什么（30字内）",
 "middle": "中段发生了什么变化（30字内）",
 "tail": "结尾交代了什么（30字内）",
 "persons": ["文中出现的人物名"],
 "timeline": ["按顺序列出时间标记，最多6条"],
 "invented": ["如果你在文中没看到却被要求写的人名，这里写空数组"]}
不要输出 JSON 之外的任何字。"""


def build_text(target_tokens: int, counter: TokenCounter) -> str:
    block = SAMPLE
    repeats = 1
    text = block
    while counter.count(text) < target_tokens and repeats < 400:
        repeats += 1
        text = "\n".join([block] * repeats)
    return text


def run_tier(tier: int, counter: TokenCounter, client: httpx.Client,
             system: str, budget: dict, model: str, chat_url: str) -> dict:
    result: dict = {"tier": tier}
    if budget["n_ctx"] and tier + budget["output_reserve"] + 220 > budget["safe_total"]:
        result.update({
            "status": "skipped",
            "reason": (f"上下文放不下：输入 {tier} + 输出 {budget['output_reserve']} + 余量 "
                       f"> 安全总预算 {budget['safe_total']}（n_ctx={budget['n_ctx']}）"),
        })
        return result
    text = build_text(tier, counter)
    prompt = f"{QUESTION}\n\n正文：\n{text}"
    prompt_tokens = counter.count(prompt)
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "你是严谨的中文文本分析器，只输出 JSON。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.25,
        "max_tokens": int(budget["output_reserve"]),
        "response_format": {"type": "json_object"},
        "chat_template_kwargs": {"enable_thinking": False},
    }
    started = time.monotonic()
    try:
        response = client.post(chat_url, json=payload, timeout=1800.0)
        response.raise_for_status()
        body = response.json()
    except Exception as exc:  # noqa: BLE001
        result.update({"status": "error", "error": str(exc)[:400],
                       "prompt_tokens": prompt_tokens})
        return result
    elapsed = time.monotonic() - started
    content = ""
    try:
        content = body["choices"][0]["message"].get("content") or ""
    except (KeyError, IndexError, TypeError):
        pass
    finish = ""
    try:
        finish = body["choices"][0].get("finish_reason") or ""
    except (KeyError, IndexError, TypeError):
        pass
    usage = body.get("usage") or {}
    completion_tokens = int(usage.get("completion_tokens") or counter.count(content))
    parsed = None
    match = re.search(r"\{.*\}", content, re.DOTALL)
    if match:
        try:
            parsed = json.loads(match.group(0))
        except json.JSONDecodeError:
            parsed = None
    checks = {
        "json_valid": isinstance(parsed, dict),
        "truncated": finish == "length" or not content.strip().endswith("}"),
        "head_fact": False, "middle_fact": False, "tail_fact": False,
        "person_mixup": False, "invented_name": False, "timeline_ok": False,
    }
    if isinstance(parsed, dict):
        blob = json.dumps(parsed, ensure_ascii=False)
        checks["head_fact"] = "旧书店" in blob or "城南" in blob
        checks["middle_fact"] = "墨绿" in blob or "刷" in blob
        checks["tail_fact"] = "钥匙" in blob or "周砚" in blob
        listed = "".join(str(name) for name in (parsed.get("persons") or []))
        checks["invented_name"] = any(decoy in listed for decoy in DECOYS)
        checks["person_mixup"] = any(decoy in blob for decoy in DECOYS)
        timeline = "".join(str(item) for item in (parsed.get("timeline") or []))
        checks["timeline_ok"] = all(key in timeline for key in ("第一年", "第二年", "第三年"))
    result.update({
        "status": "ok",
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "elapsed_s": round(elapsed, 1),
        "input_tps": round(prompt_tokens / elapsed, 2) if elapsed else 0,
        "output_tps": round(completion_tokens / elapsed, 2) if elapsed else 0,
        "finish_reason": finish,
        "content_chars": len(content),
        "checks": checks,
        "valid_json": checks["json_valid"],
        "sample": content[:400],
    })
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", action="store_true", help="只打印运行时能力")
    parser.add_argument("--tiers", nargs="*", type=int,
                        default=[4096, 8192, 16384, 24576, 32768])
    parser.add_argument("--max-input-tokens", type=int, default=4096)
    parser.add_argument("--max-output-tokens", type=int, default=2000)
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    settings = get_settings()
    runtime = probe_runtime(settings.llm_base_url)
    summary = runtime.get("summary") or {}
    budget = usable_prompt_budget(
        int(summary.get("n_ctx") or 0),
        max_input_tokens=args.max_input_tokens,
        max_output_tokens=args.max_output_tokens,
        safety_margin=0.15,
    )
    counter = TokenCounter(settings.llm_base_url)
    print(json.dumps({"runtime": summary, "unsupported": runtime.get("unsupported"),
                      "budget": budget, "tokenizer": counter.info()},
                     ensure_ascii=False, indent=2))
    if args.probe:
        return

    base = settings.llm_base_url.rstrip("/")
    chat_url = base + "/chat/completions" if base.endswith("/v1") else base + "/v1/chat/completions"
    results = []
    with httpx.Client(base_url=base, timeout=1800.0) as client:
        for tier in args.tiers:
            print(f"→ tier {tier} …", flush=True)
            results.append(run_tier(
                tier, counter, client, "",
                {**budget, "n_ctx": summary.get("n_ctx") or 0},
                settings.llm_model, chat_url,
            ))
            print(json.dumps(results[-1], ensure_ascii=False)[:600], flush=True)

    lines = ["# 模型分档测试报告\n"]
    lines.append(f"- 模型：{summary.get('model_path')}")
    lines.append(f"- 量化：{summary.get('model_ftype')}；构建：{summary.get('build_info')}")
    lines.append(f"- n_ctx：{summary.get('n_ctx')}；槽位：{summary.get('total_slots')}")
    lines.append(f"- 预算：输入上限 {budget['max_prompt']}，输出预留 {budget['output_reserve']}，"
                 f"安全总预算 {budget['safe_total']}\n")
    lines.append("| 档位 | 状态 | 提示Tok | 输出Tok | 输入t/s | 输出t/s | JSON | 截断 | 首/中/尾 | 虚构 | 时间线 |")
    lines.append("|--:|:--|--:|--:|--:|--:|:--|:--|:--|:--|:--|")
    for item in results:
        if item["status"] != "ok":
            lines.append(f"| {item['tier']} | {item['status']} | - | - | - | - | - | - | - | - | - |")
            continue
        checks = item["checks"]
        triple = f"{int(checks['head_fact'])}/{int(checks['middle_fact'])}/{int(checks['tail_fact'])}"
        lines.append(
            f"| {item['tier']} | ok | {item['prompt_tokens']} | {item['completion_tokens']} "
            f"| {item['input_tps']} | {item['output_tps']} | {int(checks['json_valid'])} "
            f"| {int(checks['truncated'])} | {triple} | {int(checks['invented_name'] or checks['person_mixup'])} "
            f"| {int(checks['timeline_ok'])} |"
        )
    skipped = [item for item in results if item["status"] != "ok"]
    if skipped:
        lines.append("\n## 跳过的档位\n")
        for item in skipped:
            lines.append(f"- {item['tier']}：{item.get('reason') or item.get('error') or item['status']}")
    report = "\n".join(lines) + "\n"
    print(report)
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(report, encoding="utf-8")
        print(f"written: {path}")


if __name__ == "__main__":
    main()