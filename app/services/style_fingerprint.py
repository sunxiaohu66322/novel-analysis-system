from __future__ import annotations

import re
from collections import Counter
from typing import Any, Iterable

"""Deterministic, zero-cost style metrics for a book.

Every number here is computed from the raw chapter text, never from the LLM.
That keeps the "style fingerprint" reproducible and lets the LLM part stay
focused on judgement instead of counting.
"""

_SENTENCE_SPLIT = re.compile(r"[^。！？!?…]+[。！？!?…]+|[^。！？!?…]+$")
_CJK = re.compile(r"[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF]")
_DIALOGUE = re.compile(r"[「『“\"]([^」』”\"]{0,400})[」』”\"]")
_PARAGRAPH_SPLIT = re.compile(r"\n\s*\n|\n")
_SIMILE = re.compile(r"像|如同|仿佛|似的|宛如|犹如|好比")
_SENSORY = re.compile(
    r"看|望|瞧|听|闻|嗅|摸|触|尝|咬|冷|热|烫|凉|疼|痛|酸|麻|"
    r"光|影|亮|暗|声|响|味|香|腥|臭"
)
_FOUR_CHAR = re.compile(r"(?<![\u4E00-\u9FFF])[\u4E00-\u9FFF]{4}(?![\u4E00-\u9FFF])")

_PUNCT_GROUPS = {
    "comma": "，、；：",
    "period": "。．.",
    "exclaim": "！!",
    "question": "？?",
    "dash": "——",
    "ellipsis": "…",
}


def _per_k(total: int, chars: int) -> float:
    if chars <= 0:
        return 0.0
    return round(total * 1000 / chars, 2)


def _histogram(values: list[int], buckets: tuple[tuple[int, int], ...]) -> dict[str, int]:
    out: dict[str, int] = {}
    for low, high in buckets:
        label = f"{low}-{high}" if high < 10**6 else f"{low}+"
        out[label] = sum(1 for value in values if low <= value < high)
    return out


def length_transition(lens: list[int]) -> float:
    """长短句交替指数：相邻句长差的均值 / 平均句长。

    高值 = 忽长忽短、有呼吸；低值 = 句长均匀。只描述节奏形态，
    不代表好坏，也不构成写作配额。
    """

    if len(lens) < 2:
        return 0.0
    diffs = [abs(lens[i + 1] - lens[i]) for i in range(len(lens) - 1)]
    avg = sum(lens) / len(lens)
    return round((sum(diffs) / len(diffs)) / avg, 3) if avg else 0.0


def narration_dialogue_switches(text: str) -> int:
    """叙述与对白的切换次数（句级）。"""

    switches = 0
    previous: bool | None = None
    for match in _SENTENCE_SPLIT.finditer(text):
        sentence = match.group(0)
        is_dialogue = bool(re.search(r"[「『“\"]", sentence))
        if previous is not None and is_dialogue != previous:
            switches += 1
        previous = is_dialogue
    return switches


def bigram_repetition(text: str, top: int = 8) -> dict[str, Any]:
    """相邻汉字双字组重复率，作为"用词复用"的粗糙代理指标。"""

    chars = _CJK.findall(text)
    counts: Counter[str] = Counter()
    for index in range(len(chars) - 1):
        counts[chars[index] + chars[index + 1]] += 1
    total = sum(counts.values())
    if not total:
        return {"top": [], "repeat_ratio": 0.0}
    repeated = sum(count for count in counts.values() if count >= 3)
    return {
        "top": [{"gram": gram, "count": count} for gram, count in counts.most_common(top)],
        "repeat_ratio": round(repeated / total, 3),
    }


def _share(part: int, total: int) -> float:
    return round(part / total, 4) if total else 0.0


def sentence_lengths(text: str) -> list[int]:
    return [len(m.group(0).strip()) for m in _SENTENCE_SPLIT.finditer(text) if m.group(0).strip()]


def paragraph_blocks(text: str) -> list[str]:
    """Split into paragraphs.

    Chinese web novels are often hard-wrapped at a fixed column, so a single
    newline is usually a wrap, not a paragraph break. Only fall back to
    single-newline splitting when the text has no blank-line breaks at all.
    """

    blocks = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    if len(blocks) <= 1:
        blocks = [p for p in re.split(r"\n", text) if p.strip()]
    return blocks


def chapter_metrics(text: str) -> dict[str, Any]:
    """Metrics for a single chapter (used for the pacing curve)."""

    total = len(text)
    if not total:
        return {
            "chars": 0, "sentences": 0, "avg_sentence_len": 0.0,
            "dialogue_ratio": 0.0, "paragraphs": 0, "avg_paragraph_len": 0.0,
        }
    dialogue_chars = sum(len(m.group(1)) for m in _DIALOGUE.finditer(text))
    paragraphs = paragraph_blocks(text)
    lens = sentence_lengths(text)
    return {
        "chars": total,
        "sentences": len(lens),
        "avg_sentence_len": round(sum(lens) / len(lens), 2) if lens else 0.0,
        "dialogue_ratio": _share(dialogue_chars, total),
        "paragraphs": len(paragraphs),
        "avg_paragraph_len": round(total / len(paragraphs), 1) if paragraphs else 0.0,
    }


def build_fingerprint(
    chapters: Iterable[dict[str, Any]],
    *,
    selected_scenes: int = 0,
) -> dict[str, Any]:
    """Aggregate a whole-book style fingerprint from chapter rows."""

    rows = [row for row in chapters if str(row.get("raw_text") or "").strip()]
    texts = [str(row["raw_text"]) for row in rows]
    full = "\n\n".join(texts)
    total_chars = len(full)
    cjk_chars = len(_CJK.findall(full))

    lens = sentence_lengths(full)
    paragraphs = paragraph_blocks(full)
    dialogue_chars = sum(len(m.group(1)) for m in _DIALOGUE.finditer(full))
    dialogue_turns = len(_DIALOGUE.findall(full))

    punctuation = {
        name: _per_k(sum(full.count(ch) for ch in chars), total_chars)
        for name, chars in _PUNCT_GROUPS.items()
    }

    unique_chars = len(set(_CJK.findall(full)))
    char_counter = Counter(_CJK.findall(full))

    four_char = _FOUR_CHAR.findall(full)
    four_char_counter = Counter(four_char)
    repeated_four_char = sum(
        1 for word, count in four_char_counter.items() if count >= 3
    )

    per_chapter = [
        {
            "chapter_index": int(row.get("chapter_index") or 0),
            "title": str(row.get("title") or ""),
            **chapter_metrics(str(row["raw_text"])),
        }
        for row in rows
    ]

    fingerprints = {
        "book": {
            "chapters": len(rows),
            "chars": total_chars,
            "cjk_chars": cjk_chars,
            "avg_chapter_chars": round(total_chars / len(rows), 1) if rows else 0.0,
            "selected_scenes": selected_scenes,
        },
        "sentence": {
            "count": len(lens),
            "avg_len": round(sum(lens) / len(lens), 2) if lens else 0.0,
            "median_len": sorted(lens)[len(lens) // 2] if lens else 0,
            "max_len": max(lens) if lens else 0,
            "distribution": _histogram(lens, ((0, 10), (10, 20), (20, 30), (30, 50), (50, 10**6))),
            "opening_variety": _share(
                len({t[0] for t in [s for s in _SENTENCE_SPLIT.findall(full)] if t}),
                max(len(lens), 1),
            ),
            "length_transition": length_transition(lens),
        },
        "paragraph": {
            "count": len(paragraphs),
            "avg_len": round(total_chars / len(paragraphs), 1) if paragraphs else 0.0,
            "max_len": max((len(p) for p in paragraphs), default=0),
            "distribution": _histogram(
                [len(p) for p in paragraphs],
                ((0, 60), (60, 120), (120, 240), (240, 400), (400, 10**6)),
            ),
        },
        "dialogue": {
            "ratio": _share(dialogue_chars, total_chars),
            "turns": dialogue_turns,
            "avg_turn_chars": round(dialogue_chars / dialogue_turns, 1) if dialogue_turns else 0.0,
            "narration_switch_per_1000": _per_k(narration_dialogue_switches(full), total_chars),
        },
        "punctuation_per_1000": punctuation,
        "lexical": {
            "unique_cjk": unique_chars,
            "richness": _share(unique_chars, max(cjk_chars, 1)),
            "top_chars": [{"char": ch, "count": n} for ch, n in char_counter.most_common(12)],
            "four_char_density_per_1000": _per_k(len(four_char), total_chars),
            "repeated_four_char": repeated_four_char,
            "bigram": bigram_repetition(full),
        },
        "rhetoric": {
            "simile_per_1000": _per_k(len(_SIMILE.findall(full)), total_chars),
            "sensory_per_1000": _per_k(len(_SENSORY.findall(full)), total_chars),
        },
        "pacing": per_chapter,
    }
    return fingerprints


def fingerprint_notes(fingerprint: dict[str, Any]) -> list[str]:
    """Turn the numbers into short human-readable judgements."""

    notes: list[str] = []
    sentence = fingerprint.get("sentence", {})
    dialogue = fingerprint.get("dialogue", {})
    paragraph = fingerprint.get("paragraph", {})
    rhetoric = fingerprint.get("rhetoric", {})

    avg = float(sentence.get("avg_len") or 0)
    if avg <= 14:
        notes.append(f"平均句长 {avg} 字，短句为主，节奏快、冲击强。")
    elif avg <= 24:
        notes.append(f"平均句长 {avg} 字，中短句为主，叙事稳、易读。")
    else:
        notes.append(f"平均句长 {avg} 字，长句为主，信息密度高、阅读阻力大。")

    ratio = float(dialogue.get("ratio") or 0)
    if ratio >= 0.35:
        notes.append(f"对话占 {ratio:.0%}，推进主要靠对话，人物感强。")
    elif ratio >= 0.18:
        notes.append(f"对话占 {ratio:.0%}，对话与叙述均衡。")
    else:
        notes.append(f"对话仅占 {ratio:.0%}，以叙述和描写推进，视角更内向。")

    avg_para = float(paragraph.get("avg_len") or 0)
    if avg_para >= 260:
        notes.append(f"平均段长 {avg_para} 字，长段落推进，适合沉浸式细读。")
    elif avg_para >= 120:
        notes.append(f"平均段长 {avg_para} 字，段落适中。")
    else:
        notes.append(f"平均段长 {avg_para} 字，碎段多，移动端阅读友好。")

    simile = float(rhetoric.get("simile_per_1000") or 0)
    sensory = float(rhetoric.get("sensory_per_1000") or 0)
    notes.append(f"比喻标记每千字 {simile} 次，感官词每千字 {sensory} 次。")

    pacing = fingerprint.get("pacing") or []
    if pacing:
        chars = [int(p.get("chars") or 0) for p in pacing]
        avg_chars = sum(chars) / len(chars) if chars else 0
        longest = max(pacing, key=lambda p: int(p.get("chars") or 0))
        shortest = min(pacing, key=lambda p: int(p.get("chars") or 0))
        notes.append(
            f"章节字数均值 {avg_chars:.0f}，最长第 {longest.get('chapter_index')} 章"
            f"（{longest.get('chars')} 字），最短第 {shortest.get('chapter_index')} 章"
            f"（{shortest.get('chars')} 字）。"
        )
    return notes
