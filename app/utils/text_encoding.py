from __future__ import annotations

import codecs
import os
from pathlib import Path


class TextEncodingError(ValueError):
    """The uploaded bytes do not look like a decodable plain-text document."""


_BOM_ENCODINGS = (
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF32_LE, "utf-32"),
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)

_CANDIDATE_ENCODINGS = (
    "gb18030",      # superset of GBK / GB2312, the common case for CN novels
    "big5",         # traditional Chinese
    "utf-16-le",
    "utf-16-be",
    "cp1252",
    "latin-1",
)


def _normalize(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text.lstrip("\ufeff")


def _score(text: str) -> float:
    """Rough text-likeness score; higher is more likely to be the right decode."""
    total = len(text)
    if total == 0:
        return -1.0
    cjk = 0
    printable = 0
    controls = 0
    for char in text:
        code = ord(char)
        if (
            0x4E00 <= code <= 0x9FFF
            or 0x3400 <= code <= 0x4DBF
            or 0xF900 <= code <= 0xFAFF
        ):
            cjk += 1
        if char in "\n\r\t" or char.isprintable():
            printable += 1
        if code < 32 and char not in "\n\r\t":
            controls += 1
    return (cjk / total) * 0.65 + (printable / total) * 0.35 - (controls / total) * 2.0


def decode_text_bytes(data: bytes) -> tuple[str, str]:
    """Decode a text file and return (text, detected_encoding).

    Tries BOM first, then strict UTF-8, then common Chinese encodings.  The
    caller can then write the returned text back as UTF-8, which is what the
    indexer expects.
    """
    if not data:
        raise TextEncodingError("文本文件为空")

    for bom, encoding in _BOM_ENCODINGS:
        if data.startswith(bom):
            try:
                return _normalize(data.decode(encoding)), encoding
            except UnicodeDecodeError:
                break

    # UTF-8 without a BOM.  NUL bytes are a strong sign of UTF-16/32 or binary.
    if b"\x00" not in data:
        try:
            text = _normalize(data.decode("utf-8"))
        except UnicodeDecodeError:
            text = ""
        if text and _score(text) >= 0.20:
            return text, "utf-8"

    best_text = ""
    best_encoding = ""
    best_score = -1.0
    for encoding in _CANDIDATE_ENCODINGS:
        try:
            text = _normalize(data.decode(encoding))
        except (UnicodeDecodeError, LookupError):
            continue
        score = _score(text)
        # Prefer GB18030 when two decodes score almost the same (CN novels).
        if encoding == "gb18030":
            score += 0.02
        if score > best_score:
            best_text, best_encoding, best_score = text, encoding, score

    if not best_text or best_score < 0.15 or "\x00" in best_text:
        raise TextEncodingError(
            "未能识别文本编码；请确认文件是纯文本 TXT/Markdown，"
            "或先另存为 UTF-8 / GBK 后再上传"
        )
    return best_text, best_encoding


def transcode_text_file(path: Path) -> str:
    """Rewrite a text file in place as UTF-8 and return the original encoding."""
    raw = path.read_bytes()
    text, encoding = decode_text_bytes(raw)
    temporary = path.with_name(path.name + ".utf8.tmp")
    try:
        temporary.write_text(text, encoding="utf-8", newline="\n")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return encoding


def read_text_file(path: Path) -> str:
    text, _ = decode_text_bytes(path.read_bytes())
    return text
