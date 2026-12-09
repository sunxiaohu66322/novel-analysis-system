"""动态切分：真实 Token 预算 + 章节完整性优先。

规则：
1. 章节是首选边界；只有单章超过预算时才按自然段落继续切；
2. 预算来自 llama.cpp /tokenize 的真实 Token 数，不用固定中文字数或固定章数；
3. 每一批都记录 batchId / chapterRange / sourceHash / startLine / endLine / tokenCount，
   机械索引不等于语义分析，这些字段只描述"读了哪一段"。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

from app.services.longform.tokens import TokenCounter
from app.utils.text import clean_text


@dataclass
class ChapterSpan:
    chapter_index: int
    title: str
    start_line: int  # 1-based
    end_line: int    # 1-based，含
    text: str


@dataclass
class BatchDraft:
    batch_index: int
    chapter_start: int
    chapter_end: int
    start_line: int
    end_line: int
    text: str
    token_count: int
    char_count: int
    split_reason: str = "chapter_pack"
    meta: dict = field(default_factory=dict)


def _paragraph_spans(lines: list[str], base_line: int) -> list[tuple[int, int, str]]:
    """在章节行区间内按空行切段落，返回 (起行, 止行, 文本)，行号为 1-based。"""

    spans: list[tuple[int, int, str]] = []
    buffer: list[str] = []
    start = 0
    for offset, line in enumerate(lines):
        line_no = base_line + offset
        if line.strip():
            if not buffer:
                start = line_no
            buffer.append(line.rstrip())
        elif buffer:
            spans.append((start, line_no - 1, "\n".join(buffer)))
            buffer = []
    if buffer:
        spans.append((start, base_line + len(lines) - 1, "\n".join(buffer)))
    return spans


def _hard_cut(text: str, counter: TokenCounter, budget: int) -> list[str]:
    """单段落仍然超预算时的兜底：按句末标点切，最后按字符切。"""

    sentences: list[str] = []
    buffer = ""
    for char in text:
        buffer += char
        if char in "。！？…；\n":
            sentences.append(buffer)
            buffer = ""
    if buffer:
        sentences.append(buffer)

    pieces: list[str] = []
    current = ""
    for sentence in sentences:
        candidate = current + sentence
        if current and counter.count(candidate) > budget:
            pieces.append(current)
            current = sentence
        else:
            current = candidate
        while counter.count(current) > budget and len(current) > 1:
            # 极端长句：按预算比例硬切
            keep = max(1, int(len(current) * budget / max(1, counter.count(current))))
            pieces.append(current[:keep])
            current = current[keep:]
    if current:
        pieces.append(current)
    return [piece for piece in pieces if piece.strip()]


def split_chapter_to_batches(
    span: ChapterSpan,
    counter: TokenCounter,
    budget: int,
    *,
    start_index: int,
) -> list[BatchDraft]:
    """把单个超预算章节按段落装进多个批次。"""

    header = f"# 第{span.chapter_index}章 {span.title}（行 {span.start_line}-{span.end_line}）\n\n"
    budget = max(200, int(budget * 0.96))  # 段间分隔符也会消耗 Token
    lines = span.text.split("\n")
    paragraphs = _paragraph_spans(lines, span.start_line)

    batches: list[BatchDraft] = []
    pack: list[tuple[int, int, str]] = []
    pack_tokens = counter.count(header)

    def flush() -> None:
        nonlocal pack, pack_tokens
        if not pack:
            return
        body = "\n\n".join(text for _, _, text in pack)
        text = header + body
        index = start_index + len(batches)
        batches.append(
            BatchDraft(
                batch_index=index,
                chapter_start=span.chapter_index,
                chapter_end=span.chapter_index,
                start_line=pack[0][0],
                end_line=pack[-1][1],
                text=text,
                token_count=counter.count(text),
                char_count=sum(1 for char in text if not char.isspace()),
                split_reason="paragraph_overflow",
            )
        )
        pack = []
        pack_tokens = counter.count(header)

    for start, end, text in paragraphs:
        tokens = counter.count(text)
        if tokens > budget:
            flush()
            for piece in _hard_cut(text, counter, budget):
                index = start_index + len(batches)
                body = header + piece
                batches.append(
                    BatchDraft(
                        batch_index=index,
                        chapter_start=span.chapter_index,
                        chapter_end=span.chapter_index,
                        start_line=start,
                        end_line=end,
                        text=body,
                        token_count=counter.count(body),
                        char_count=sum(1 for char in body if not char.isspace()),
                        split_reason="paragraph_hard_cut",
                    )
                )
            continue
        if pack and pack_tokens + tokens > budget:
            flush()
        pack.append((start, end, text))
        pack_tokens += tokens
    flush()
    return batches


def build_batches(
    spans: list[ChapterSpan],
    counter: TokenCounter,
    body_budget: int,
    *,
    min_tokens: int = 200,
) -> list[BatchDraft]:
    """把章节序列装成批次。章节完整性优先，超预算的章节才继续切。"""

    if not spans:
        return []
    budget = body_budget
    body_budget = max(200, int(body_budget * 0.96))  # 段间分隔符也会消耗 Token
    batches: list[BatchDraft] = []
    pack: list[ChapterSpan] = []
    pack_tokens = 0

    def header_of(span: ChapterSpan) -> str:
        return f"# 第{span.chapter_index}章 {span.title}（行 {span.start_line}-{span.end_line}）\n\n"

    def flush() -> None:
        nonlocal pack, pack_tokens
        if not pack:
            return
        text = "\n\n".join(header_of(item) + item.text for item in pack)
        batches.append(
            BatchDraft(
                batch_index=len(batches),
                chapter_start=pack[0].chapter_index,
                chapter_end=pack[-1].chapter_index,
                start_line=pack[0].start_line,
                end_line=pack[-1].end_line,
                text=text,
                token_count=counter.count(text),
                char_count=sum(1 for char in text if not char.isspace()),
                split_reason="chapter_pack" if len(pack) > 1 else "single_chapter",
            )
        )
        pack = []
        pack_tokens = 0

    for span in spans:
        span_tokens = counter.count(header_of(span) + span.text)
        if span_tokens > body_budget:
            flush()
            batches.extend(
                split_chapter_to_batches(
                    span, counter, body_budget, start_index=len(batches)
                )
            )
            continue
        if pack and pack_tokens + span_tokens > body_budget:
            flush()
        pack.append(span)
        pack_tokens += span_tokens
    flush()

    # 尾部过小的批次与前一批合并，避免用一次模型调用读几百字。
    if len(batches) >= 2 and batches[-1].token_count < min_tokens:
        tail = batches[-1]
        previous = batches[-2]
        merged = previous.text + "\n\n" + tail.text
        if counter.count(merged) <= budget:
            batches.pop()
            previous.text = merged
            previous.chapter_end = tail.chapter_end
            previous.end_line = tail.end_line
            previous.token_count = counter.count(merged)
            previous.char_count = sum(1 for char in merged if not char.isspace())

    for index, batch in enumerate(batches):
        batch.batch_index = index
    return batches


def split_source(text: str, counter: TokenCounter, budget: int) -> list[BatchDraft]:
    """没有章节表时的兜底：按行块切分（仍然用真实 Token 预算）。"""

    lines = text.split("\n")
    span = ChapterSpan(chapter_index=1, title="正文", start_line=1, end_line=len(lines), text=text)
    return split_chapter_to_batches(span, counter, budget, start_index=0)


def text_sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalize_body(text: str) -> str:
    return clean_text(text)