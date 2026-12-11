"""Context-aware document segmentation.

Splits Markdown-flavoured text into token-budgeted chunks:
  * paragraph boundaries first, then sentence boundaries, never mid-sentence
    (a single sentence longer than the budget is the only thing split by words)
  * prefers starting a new chunk at a heading, and never ends a chunk on a heading
  * every chunk records its heading path, so section relationships survive
  * adjacent chunks share a sentence-aligned overlap passed as read-only context
  * the concatenation of all chunk texts reproduces the input (minus whitespace
    normalisation) — nothing is truncated
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

from .tokens import count_words, estimate_tokens

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
SENTENCE_RE = re.compile(r"(?<=[.!?…])[\"”’)\]]*\s+(?=[\"“‘(\[]*[A-Z0-9])")


@dataclass
class Block:
    kind: str  # heading | text
    text: str
    level: int = 0
    parent_path: list = field(default_factory=list)

    @property
    def tokens(self) -> int:
        return estimate_tokens(self.text)


@dataclass
class Chunk:
    index: int
    uid: str
    text: str
    heading_path: list[str] = field(default_factory=list)
    previous_text: str = ""
    words: int = 0
    est_tokens: int = 0
    starts_section: bool = False

    def as_dict(self) -> dict:
        return {"index": self.index, "uid": self.uid, "text": self.text, "heading_path": self.heading_path,
                "previous_text": self.previous_text, "words": self.words, "est_tokens": self.est_tokens,
                "starts_section": self.starts_section}


def parse_blocks(text: str) -> list[Block]:
    blocks: list[Block] = []
    for raw in re.split(r"\n\s*\n", (text or "").replace("\r\n", "\n")):
        raw = raw.strip("\n")
        if not raw.strip():
            continue
        lines = raw.split("\n")
        buffer: list[str] = []
        for line in lines:
            match = HEADING_RE.match(line.strip())
            if match:
                if buffer:
                    blocks.append(Block("text", "\n".join(buffer).strip()))
                    buffer = []
                blocks.append(Block("heading", line.strip(), len(match.group(1))))
            else:
                buffer.append(line)
        if buffer and "\n".join(buffer).strip():
            blocks.append(Block("text", "\n".join(buffer).strip()))
    return blocks


def split_sentences(text: str) -> list[str]:
    parts = SENTENCE_RE.split(text.strip())
    return [p for p in (s.strip() for s in parts) if p]


def _split_oversized(block: Block, budget: int) -> list[Block]:
    if block.kind == "heading" or block.tokens <= budget:
        return [block]
    # Multi-line blocks (lists, tables) split on line boundaries first.
    units = block.text.split("\n") if "\n" in block.text else split_sentences(block.text)
    joiner = "\n" if "\n" in block.text else " "
    pieces: list[str] = []
    current: list[str] = []
    current_tokens = 0
    for unit in units:
        unit_tokens = estimate_tokens(unit)
        if unit_tokens > budget:
            if current:
                pieces.append(joiner.join(current))
                current, current_tokens = [], 0
            if joiner == "\n" and len(split_sentences(unit)) > 1:
                pieces.extend(b.text for b in _split_oversized(Block("text", unit), budget))
                continue
            words = unit.split()
            step = max(1, int(budget / 1.4))
            pieces.extend(" ".join(words[i:i + step]) for i in range(0, len(words), step))
            continue
        if current and current_tokens + unit_tokens > budget:
            pieces.append(joiner.join(current))
            current, current_tokens = [], 0
        current.append(unit)
        current_tokens += unit_tokens + 1
    if current:
        pieces.append(joiner.join(current))
    return [Block("text", p) for p in pieces if p.strip()]


def _tail(text: str, max_tokens: int) -> str:
    if max_tokens <= 0 or not text:
        return ""
    sentences = split_sentences(text.replace("\n", " \n "))
    out: list[str] = []
    total = 0
    for sentence in reversed(sentences):
        t = estimate_tokens(sentence)
        if out and total + t > max_tokens:
            break
        if not out and t > max_tokens:
            words = sentence.split()
            return " ".join(words[-int(max_tokens / 1.4):])
        out.insert(0, sentence.strip())
        total += t
    return " ".join(s for s in out if s)


def chunk_text(text: str, target_tokens: int, overlap_tokens: int = 150) -> list[Chunk]:
    target_tokens = max(100, int(target_tokens))
    blocks: list[Block] = []
    for block in parse_blocks(text):
        blocks.extend(_split_oversized(block, target_tokens))

    # Annotate every block with the heading path in effect *before* it.
    path: list[tuple[int, str]] = []
    for block in blocks:
        block.parent_path = [h for _, h in path]
        if block.kind == "heading":
            title = HEADING_RE.match(block.text).group(2)
            path = [(lvl, h) for lvl, h in path if lvl < block.level] + [(block.level, title)]

    chunks: list[Chunk] = []
    current: list[Block] = []
    current_tokens = 0

    def emit(body_blocks: list[Block]):
        body = "\n\n".join(b.text for b in body_blocks)
        index = len(chunks)
        digest = hashlib.sha1(body.encode("utf-8")).hexdigest()[:8]
        chunks.append(Chunk(index=index, uid=f"c{index:04d}-{digest}", text=body,
                            heading_path=list(body_blocks[0].parent_path), words=count_words(body),
                            est_tokens=estimate_tokens(body), starts_section=body_blocks[0].kind == "heading"))

    def flush():
        nonlocal current, current_tokens
        carry: list[Block] = []
        while current and current[-1].kind == "heading":  # never end a chunk on a heading
            carry.insert(0, current.pop())
        if current:
            emit(current)
        current = carry
        current_tokens = sum(b.tokens for b in carry)

    for block in blocks:
        if current and block.kind == "heading" and current[-1].kind != "heading" \
                and current_tokens >= target_tokens * 0.5:
            flush()  # prefer section boundaries
        elif current and block.kind != "heading" and current_tokens + block.tokens > target_tokens \
                and any(b.kind != "heading" for b in current):
            flush()
        current.append(block)
        current_tokens += block.tokens

    if current:
        if any(b.kind != "heading" for b in current) or not chunks:
            emit(current)
        else:
            # Trailing headings with no body: keep them, attached to the last chunk.
            last = chunks[-1]
            last.text += "\n\n" + "\n\n".join(b.text for b in current)
            last.words = count_words(last.text)
            last.est_tokens = estimate_tokens(last.text)

    for i in range(1, len(chunks)):
        chunks[i].previous_text = _tail(chunks[i - 1].text, overlap_tokens)
    return chunks


def normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def verify_coverage(chunks: list[Chunk], original: str) -> bool:
    """True when the chunks, in order, contain exactly the original words."""
    joined = " ".join(c.text for c in chunks)
    return normalise(joined).split(" ") == normalise("\n\n".join(b.text for b in parse_blocks(original))).split(" ")
