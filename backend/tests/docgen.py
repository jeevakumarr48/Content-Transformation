"""Deterministic generators for large test documents (5k-50k words)."""
import io
import random

TOPICS = ["solar storage", "grid stability", "battery chemistry", "demand response", "transmission planning",
          "market design", "hydrogen pilots", "wind forecasting", "carbon accounting", "consumer adoption"]


def make_text(words: int, seed: int = 7) -> str:
    """Markdown text with headings, unique numbered sentences and figures."""
    rng = random.Random(seed)
    out, count, section, sentence_no = ["# Energy Transition Research Report"], 5, 0, 0
    while count < words:
        section += 1
        topic = TOPICS[section % len(TOPICS)]
        heading = f"## Section {section}: {topic.title()}"
        out.append(heading)
        count += len(heading.split()) - 1
        for _ in range(rng.randint(3, 6)):
            sentences = []
            for _ in range(rng.randint(3, 6)):
                sentence_no += 1
                value = rng.randint(2, 98)
                s = (f"Finding {sentence_no} shows that {topic} improved by {value}% in region {rng.randint(1, 40)} "
                     f"during {2010 + rng.randint(0, 15)} according to the survey team.")
                sentences.append(s)
                count += len(s.split())
            out.append(" ".join(sentences))
            if count >= words:
                break
    return "\n\n".join(out)


def make_docx(text: str) -> bytes:
    from docx import Document
    doc = Document()
    for block in text.split("\n\n"):
        if block.startswith("# "):
            doc.add_heading(block[2:], level=1)
        elif block.startswith("## "):
            doc.add_heading(block[3:], level=2)
        else:
            doc.add_paragraph(block)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def make_pdf(text: str, encrypt: str | None = None) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate
    styles = getSampleStyleSheet()
    story = []
    for block in text.split("\n\n"):
        if block.startswith("# "):
            story.append(Paragraph(block[2:], styles["Heading1"]))
        elif block.startswith("## "):
            story.append(Paragraph(block[3:], styles["Heading2"]))
        else:
            story.append(Paragraph(block, styles["BodyText"]))
    buf = io.BytesIO()
    kwargs = {}
    if encrypt:
        from reportlab.lib import pdfencrypt
        kwargs["encrypt"] = pdfencrypt.StandardEncryption(encrypt, canPrint=0)
    SimpleDocTemplate(buf, pagesize=A4, **kwargs).build(story)
    return buf.getvalue()
