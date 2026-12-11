"""Token estimation and text statistics.

We deliberately do not assume one word == one token. Without a provider
tokenizer available offline, we take the larger of two well-known heuristics
(characters / 3.6 and words * 1.35), which over-estimates English slightly and
keeps us on the safe side of provider limits. Actual usage reported by the
provider is recorded separately.
"""
from __future__ import annotations

import math
import re

WORD_RE = re.compile(r"\S+")
_CJK_RE = re.compile(r"[぀-ヿ㐀-䶿一-鿿가-힯]")


def count_words(text: str) -> int:
    return len(WORD_RE.findall(text or ""))


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    chars = len(text)
    words = count_words(text)
    cjk = len(_CJK_RE.findall(text))
    # CJK scripts tokenise at roughly one token per character.
    estimate = max(chars / 3.6, words * 1.35) + cjk * 0.8
    return int(math.ceil(estimate))


def reading_time_minutes(words: int, wpm: int = 230) -> float:
    return round(words / wpm, 1) if words else 0.0


def size_class(words: int) -> dict:
    """Engineering processing tiers (targets, not guaranteed model limits)."""
    if words <= 5_000:
        key, label = "standard", "Standard processing"
    elif words <= 10_000:
        key, label = "large", "Large document processing"
    elif words <= 25_000:
        key, label = "extended", "Extended document processing"
    else:
        key, label = "advanced", "Advanced chunk-based processing"
    return {"key": key, "label": label}


def text_stats(text: str) -> dict:
    words = count_words(text)
    return {
        "words": words,
        "characters": len(text or ""),
        "estimated_tokens": estimate_tokens(text),
        "reading_time_minutes": reading_time_minutes(words),
        "paragraphs": len([p for p in re.split(r"\n\s*\n", text or "") if p.strip()]),
        "size_class": size_class(words),
    }
