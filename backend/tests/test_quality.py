from backend.engine.quality import assess, flesch_reading_ease

SRC = ("# Report\n\nRevenue grew 18% to $4.2 million in 2025. Customer retention improved across every region. "
       "Engineering shipped 3 releases and reduced latency by 40%.")


def statuses(result):
    return {c["id"]: c["status"] for c in result["checks"]}


def test_faithful_paraphrase_passes():
    out = ("# Report\n\nIn 2025, revenue rose 18% to $4.2 million. Customer retention got better in every region. "
           "Engineering delivered 3 releases and cut latency by 40%.")
    result = assess(SRC, out, {"mode": "paraphrase"})
    s = statuses(result)
    assert s["completeness"] == "pass" and s["facts"] == "pass" and s["meaning"] == "pass"
    assert result["method"] == "heuristic" and "not a scientific" in result["disclaimer"]


def test_dropped_and_invented_figures_are_flagged():
    out = "# Report\n\nRevenue grew 25% last year. Customers stayed. Engineering shipped releases."
    s = statuses(assess(SRC, out, {"mode": "paraphrase"}))
    assert s["facts"] in ("warn", "fail")
    detail = [c for c in assess(SRC, out, {"mode": "paraphrase"})["checks"] if c["id"] == "facts"][0]["detail"]
    assert "25%" in detail and "Missing" in detail


def test_incomplete_jobs_fail_completeness():
    s = statuses(assess(SRC, "partial", {"mode": "paraphrase"}, total_chunks=4, completed_chunks=3, failed_chunks=1))
    assert s["completeness"] == "fail"


def test_format_and_repetition_checks():
    s = statuses(assess(SRC, "Revenue grew a lot.", {"mode": "bullets", "output_format": "bullets"}))
    assert s["structure"] == "warn"
    s = statuses(assess(SRC, "Subject: Update\n\nHi team, revenue grew 18%.", {"mode": "email"}))
    assert s["structure"] == "pass"
    repeated = "The the system works well today. The system works well today and always."
    s = statuses(assess(SRC, repeated + " " + repeated, {"mode": "paraphrase"}))
    assert s["grammar"] == "warn"


def test_readability_score_is_computed_for_real_text():
    assert flesch_reading_ease("short") is None
    score = flesch_reading_ease("The cat sat on the mat. " * 10)
    assert score > 80


def test_thousands_separators_do_not_count_as_changed_figures():
    from backend.engine.quality import assess
    report = assess("Units rose to 1259 and then 100000 in 2025.", "Units climbed to 1,259 and later 1,00,000 in 2025.",
                    {"mode": "paraphrase", "preserve_facts": True})
    facts = next(c for c in report["checks"] if c["id"] == "facts")
    assert facts["status"] == "pass", facts
