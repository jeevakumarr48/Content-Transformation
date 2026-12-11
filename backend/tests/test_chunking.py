import re

from backend.engine.chunking import chunk_text, split_sentences, verify_coverage
from backend.engine.tokens import estimate_tokens

from .docgen import make_text


def test_chunks_cover_document_exactly_in_order():
    text = make_text(12_000)
    chunks = chunk_text(text, 1_500, 120)
    assert len(chunks) > 5
    assert verify_coverage(chunks, text)
    assert [c.index for c in chunks] == list(range(len(chunks)))
    assert len({c.uid for c in chunks}) == len(chunks)


def test_chunks_respect_budget_and_sentence_boundaries():
    text = make_text(8_000)
    chunks = chunk_text(text, 800, 80)
    sentences = set(split_sentences(re.sub(r"#+ [^\n]*\n", "", text).replace("\n\n", " ")))
    for c in chunks:
        assert c.est_tokens <= 800 * 1.05
        body = re.sub(r"^#+ .*$", "", c.text, flags=re.M).strip()
        # first and last sentence of every chunk are complete source sentences
        parts = split_sentences(body.replace("\n\n", " "))
        assert parts[0] in sentences and parts[-1] in sentences


def test_headings_never_end_a_chunk_and_paths_are_tracked():
    text = make_text(6_000)
    chunks = chunk_text(text, 600, 50)
    for c in chunks:
        assert not c.text.rstrip().split("\n")[-1].startswith("#")
    later = [c for c in chunks if c.index > 0]
    assert all(c.heading_path and c.heading_path[0] == "Energy Transition Research Report" for c in later)
    assert any(len(c.heading_path) == 2 for c in later)


def test_overlap_is_tail_of_previous_chunk():
    text = make_text(5_000)
    chunks = chunk_text(text, 700, 100)
    for prev, cur in zip(chunks, chunks[1:]):
        assert cur.previous_text
        assert estimate_tokens(cur.previous_text) <= 140
        assert cur.previous_text.split()[-1] in prev.text


def test_oversized_paragraph_split_by_sentences_and_giant_sentence_by_words():
    para = " ".join(f"Sentence number {i} has several words in it." for i in range(400))
    chunks = chunk_text(para, 300, 0)
    assert len(chunks) > 3 and verify_coverage(chunks, para)
    giant = "word " * 3000
    chunks = chunk_text(giant, 300, 0)
    assert verify_coverage(chunks, giant) and all(c.est_tokens <= 330 for c in chunks)


def test_short_text_is_single_chunk():
    chunks = chunk_text("Just one short paragraph.", 2000)
    assert len(chunks) == 1 and chunks[0].previous_text == ""
