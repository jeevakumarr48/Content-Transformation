"""Transparent heuristic quality checks.

These are rule-based signals, not a scientific measure of accuracy. Every check
reports what it measured so the user can judge for themselves.
"""
from __future__ import annotations

import re
from collections import Counter

from .modes import MODES, REDUCE_TARGET_WORDS
from .tokens import count_words

STOPWORDS = set("""a about above after again against all am an and any are as at be because been before being below between
both but by can could did do does doing down during each few for from further had has have having he her here hers herself
him himself his how i if in into is it its itself just me more most my myself no nor not now of off on once only or other our
ours ourselves out over own same she should so some such than that the their theirs them themselves then there these they
this those through to too under until up very was we were what when where which while who whom why will with would you your
yours yourself yourselves also may might must shall within without however therefore thus one two new use used using""".split())

NUMBER_RE = re.compile(r"(?<![\w.])(?:\$|€|£)?\d[\d,]*(?:\.\d+)?%?")
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
HEADING_RE = re.compile(r"^#{1,6}\s+\S", re.M)
CONDENSING = {"summarize", "social", "email", "bullets", "notes"}


def _num_key(number: str) -> str:
    return number.replace(",", "")


def _terms(text: str) -> Counter:
    words = re.findall(r"[A-Za-z][A-Za-z\-]{3,}", text.lower())
    return Counter(w for w in words if w not in STOPWORDS)


def _syllables(word: str) -> int:
    word = word.lower()
    groups = re.findall(r"[aeiouy]+", word)
    count = len(groups) - (1 if word.endswith("e") and len(groups) > 1 else 0)
    return max(1, count)


def flesch_reading_ease(text: str) -> float | None:
    sentences = [s for s in SENTENCE_SPLIT.split(re.sub(r"\s+", " ", text)) if re.search(r"[A-Za-z]", s)]
    words = re.findall(r"[A-Za-z]+", text)
    if len(words) < 30 or not sentences:
        return None
    syllables = sum(_syllables(w) for w in words)
    return round(206.835 - 1.015 * (len(words) / len(sentences)) - 84.6 * (syllables / len(words)), 1)


def _check(id_: str, label: str, status: str, detail: str, **data) -> dict:
    return {"id": id_, "label": label, "status": status, "detail": detail, **({"data": data} if data else {})}


def assess(original: str, output: str, options: dict, *, total_chunks: int = 1, completed_chunks: int = 1,
           failed_chunks: int = 0, strategy: str = "direct") -> dict:
    mode = options.get("mode", "paraphrase")
    fmt = options.get("output_format", "auto")
    checks: list[dict] = []
    in_words, out_words = count_words(original), count_words(output)

    # 1. Completeness: every chunk produced output
    if failed_chunks:
        checks.append(_check("completeness", "Completeness", "fail",
                             f"{failed_chunks} of {total_chunks} chunks failed; the output is incomplete until they are retried."))
    elif completed_chunks < total_chunks:
        checks.append(_check("completeness", "Completeness", "fail",
                             f"Only {completed_chunks} of {total_chunks} chunks have output."))
    else:
        checks.append(_check("completeness", "Completeness", "pass",
                             f"All {total_chunks} chunk{'s' if total_chunks != 1 else ''} processed and reassembled in order."))

    # 2. Meaning preservation proxy: retention of the source's most frequent content terms
    counts = _terms(original)
    frequent = [t for t, n in counts.most_common(25) if n >= 2]
    src_terms = frequent if len(frequent) >= 10 else [t for t, _ in counts.most_common(25)]
    out_lower = output.lower()
    kept = [t for t in src_terms if t in out_lower]
    if src_terms:
        ratio = len(kept) / len(src_terms)
        if mode == "grammar":
            threshold = 0.85
        elif mode in CONDENSING or strategy == "map_reduce":
            threshold = 0.4
        else:
            threshold = 0.55  # rewording modes are expected to change vocabulary
        status = "pass" if ratio >= threshold else "warn"
        missing = [t for t in src_terms if t not in out_lower][:8]
        checks.append(_check("meaning", "Key-term retention (meaning proxy)", status,
                             f"{len(kept)} of {len(src_terms)} most frequent source terms appear in the output."
                             + (f" Not found: {', '.join(missing)}." if missing and status != "pass" else ""),
                             retained=len(kept), total=len(src_terms)))

    # 3. Facts and figures
    if options.get("preserve_facts", True):
        src_numbers = sorted({n.rstrip(",.") for n in NUMBER_RE.findall(original)}, key=original.find)
        if src_numbers:
            out_numbers = {n.rstrip(",.") for n in NUMBER_RE.findall(output)}
            # "1259" and "1,259" (or Indian "1,00,000") are the same figure: compare without separators.
            src_keys = {_num_key(n) for n in src_numbers}
            out_keys = {_num_key(n) for n in out_numbers}
            missing = [n for n in src_numbers if _num_key(n) not in out_keys]
            kept_n = len(src_numbers) - len(missing)
            if mode in CONDENSING or strategy == "map_reduce":
                status = "info" if missing else "pass"
            else:
                status = "pass" if not missing else ("warn" if kept_n / len(src_numbers) >= 0.8 else "fail")
            new_numbers = [n for n in out_numbers if _num_key(n) not in src_keys]
            detail = f"{kept_n} of {len(src_numbers)} figures from the source appear in the output."
            if missing:
                detail += f" Missing: {', '.join(missing[:10])}{'…' if len(missing) > 10 else ''}."
            if new_numbers:
                detail += f" Figures not in the source: {', '.join(sorted(new_numbers)[:8])} — check these."
                status = "warn" if status in ("pass", "info") else status
            checks.append(_check("facts", "Facts and figures", status, detail,
                                 kept=kept_n, total=len(src_numbers), introduced=len(new_numbers)))

    # 4. Length compliance
    ratio = out_words / in_words if in_words else 0
    length = options.get("length", "medium")
    if options.get("custom_length"):
        checks.append(_check("length", "Length", "info", f"{out_words:,} output words vs {in_words:,} input words (custom length instruction)."))
    elif strategy == "map_reduce" or MODES.get(mode) and MODES[mode].strategy == "map_reduce":
        lo, hi = REDUCE_TARGET_WORDS[length]
        status = "pass" if lo * 0.6 <= out_words <= hi * 1.5 else "warn"
        checks.append(_check("length", "Length", status, f"{out_words:,} words; target for '{length}' is about {lo}–{hi}."))
    else:
        expected = MODES[mode].ratio if mode in MODES else 1.0
        low, high = expected * 0.45, expected * 2.4
        status = "pass" if low <= ratio <= high else "warn"
        msg = f"Output is {ratio:.2f}× the input length ({out_words:,} vs {in_words:,} words)."
        if ratio < low:
            msg += " That is much shorter than this mode usually produces; content may have been dropped."
        checks.append(_check("length", "Length", status, msg, ratio=round(ratio, 2)))

    # 5. Structure / format compliance
    lines = [l.strip() for l in output.splitlines() if l.strip()]
    bullets = sum(1 for l in lines if re.match(r"^[-*•]\s", l))
    numbered = sum(1 for l in lines if re.match(r"^\d+[.)]\s", l))
    src_headings = len(HEADING_RE.findall(original))
    out_headings = len(HEADING_RE.findall(output))
    structure_status, structure_detail = "pass", []
    if fmt == "bullets" or mode == "bullets":
        if bullets < 2:
            structure_status = "warn"
        structure_detail.append(f"{bullets} bullet points")
    if fmt == "numbered":
        if numbered < 2:
            structure_status = "warn"
        structure_detail.append(f"{numbered} numbered items")
    if fmt == "email" or mode == "email":
        if not re.search(r"^subject:", output, re.I | re.M):
            structure_status = "warn"
            structure_detail.append("no 'Subject:' line")
        else:
            structure_detail.append("has a subject line")
    if src_headings and strategy in ("per_chunk", "direct") and mode not in CONDENSING and fmt in ("auto", "paragraph", "report", "technical_doc", "study_notes"):
        if out_headings < src_headings * 0.8:
            structure_status = "warn"
        structure_detail.append(f"{out_headings} of {src_headings} source headings kept")
    checks.append(_check("structure", "Output structure", structure_status,
                         ("; ".join(structure_detail) or f"{len(lines)} lines, {out_headings} headings") + "."))

    # 6. Readability
    fre = flesch_reading_ease(output)
    if fre is not None:
        sentences = [s for s in SENTENCE_SPLIT.split(re.sub(r"\s+", " ", output)) if s.strip()]
        avg = out_words / max(1, len(sentences))
        status = "pass" if fre >= 30 or mode in ("academic", "technical") else "warn"
        checks.append(_check("readability", "Readability", status,
                             f"Flesch reading ease {fre} (higher is easier; 60–70 is plain English). "
                             f"Average sentence length {avg:.0f} words.", flesch=fre))

    # 7. Grammar and repetition signals
    issues = []
    doubled = re.findall(r"\b(\w+)\s+\1\b", output, re.I)
    doubled = [d for d in doubled if d.lower() not in ("that", "had", "is")]
    if doubled:
        issues.append(f"repeated words ({', '.join(sorted(set(d.lower() for d in doubled))[:5])})")
    sentence_list = [s.strip().lower() for s in SENTENCE_SPLIT.split(output) if len(s.split()) >= 6]
    dupes = [s for s, n in Counter(sentence_list).items() if n > 1]
    if dupes:
        issues.append(f"{len(dupes)} sentence(s) appear more than once")
    lower_starts = len(re.findall(r"[.!?]\s+[a-z]", output))
    if lower_starts > 2:
        issues.append(f"{lower_starts} sentences start with a lowercase letter")
    if re.search(r"</?(?:text_to_transform|previous_text|context)", output):
        issues.append("prompt markup leaked into the output")
    checks.append(_check("grammar", "Grammar and repetition signals", "warn" if issues else "pass",
                         ("Found: " + "; ".join(issues) + ".") if issues else "No repeated words, duplicated sentences or casing problems detected."))

    summary = Counter(c["status"] for c in checks)
    return {
        "method": "heuristic",
        "disclaimer": "Rule-based checks that flag likely problems. They are not a scientific measure of accuracy; review the output yourself.",
        "checks": checks,
        "summary": {"pass": summary.get("pass", 0), "warn": summary.get("warn", 0),
                    "fail": summary.get("fail", 0), "info": summary.get("info", 0)},
    }
