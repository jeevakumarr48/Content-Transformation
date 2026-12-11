"""Export generated content to TXT, DOCX and PDF.

Understands the light Markdown the models produce (#-headings, -/* bullets,
1. numbered items, **bold**), wraps long lines instead of truncating them, and
handles documents of any length (PDF and DOCX paginate automatically).
"""
from __future__ import annotations

import io
import os
import re
from xml.sax.saxutils import escape

MIME = {
    "txt": "text/plain; charset=utf-8",
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_BULLET = re.compile(r"^\s*[-*•]\s+(.*)$")
_NUMBER = re.compile(r"^\s*(\d+)[.)]\s+(.*)$")
_BOLD = re.compile(r"\*\*(.+?)\*\*")


def safe_filename(name: str, ext: str) -> str:
    base = re.sub(r"[^A-Za-z0-9_\- ]+", "", name or "").strip().replace(" ", "_")[:80] or "transformation"
    return f"{base}.{ext}"


def _blocks(text: str):
    """Yield (kind, payload) blocks: heading(level,text) | bullet | number | para | table."""
    paragraph: list[str] = []

    def flush():
        if paragraph:
            yield_items.append(("para", " ".join(s.strip() for s in paragraph)))
            paragraph.clear()

    yield_items: list[tuple] = []
    for raw in (text or "").replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        if not line.strip():
            flush()
            continue
        if m := _HEADING.match(line.strip()):
            flush()
            yield_items.append(("heading", (len(m.group(1)), m.group(2).strip())))
        elif m := _BULLET.match(line):
            flush()
            yield_items.append(("bullet", m.group(1)))
        elif m := _NUMBER.match(line):
            flush()
            yield_items.append(("number", (m.group(1), m.group(2))))
        elif line.strip().startswith("|") and line.strip().endswith("|"):
            flush()
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                continue
            yield_items.append(("table_row", cells))
        else:
            paragraph.append(line)
    flush()
    return yield_items


def to_txt(text: str) -> bytes:
    return (text or "").replace("\r\n", "\n").encode("utf-8")


def to_docx(text: str, title: str | None = None) -> bytes:
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)
    if title:
        doc.core_properties.title = title[:200]

    def add_runs(paragraph, content: str):
        pos = 0
        for m in _BOLD.finditer(content):
            if m.start() > pos:
                paragraph.add_run(content[pos:m.start()])
            paragraph.add_run(m.group(1)).bold = True
            pos = m.end()
        if pos < len(content):
            paragraph.add_run(content[pos:])

    table_rows: list[list[str]] = []

    def flush_table():
        if not table_rows:
            return
        cols = max(len(r) for r in table_rows)
        table = doc.add_table(rows=len(table_rows), cols=cols)
        table.style = "Table Grid"
        for i, row in enumerate(table_rows):
            for j in range(cols):
                table.cell(i, j).text = row[j] if j < len(row) else ""
        table_rows.clear()

    for kind, payload in _blocks(text):
        if kind != "table_row":
            flush_table()
        if kind == "heading":
            level, content = payload
            doc.add_heading(content.replace("**", ""), level=min(level, 4))
        elif kind == "bullet":
            add_runs(doc.add_paragraph(style="List Bullet"), payload)
        elif kind == "number":
            add_runs(doc.add_paragraph(style="List Number"), payload[1])
        elif kind == "table_row":
            table_rows.append(payload)
        else:
            add_runs(doc.add_paragraph(), payload)
    flush_table()
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


_FONT_CACHE: dict[str, tuple[str, str]] = {}


def _fonts() -> tuple[str, str]:
    """Register a Unicode TTF font when one is available; fall back to Helvetica."""
    if "fonts" in _FONT_CACHE:
        return _FONT_CACHE["fonts"]
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    bundled = os.path.join(os.path.dirname(__file__), "fonts")
    candidates = [
        # shipped with the app so serverless hosts without system fonts still get Unicode PDFs
        (os.path.join(bundled, "DejaVuSans.ttf"), os.path.join(bundled, "DejaVuSans-Bold.ttf")),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ("/usr/share/fonts/dejavu/DejaVuSans.ttf", "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf"),
    ]
    result = ("Helvetica", "Helvetica-Bold")
    for regular, bold in candidates:
        if os.path.exists(regular) and os.path.exists(bold):
            try:
                pdfmetrics.registerFont(TTFont("CTSans", regular))
                pdfmetrics.registerFont(TTFont("CTSans-Bold", bold))
                from reportlab.pdfbase.pdfmetrics import registerFontFamily
                registerFontFamily("CTSans", normal="CTSans", bold="CTSans-Bold", italic="CTSans", boldItalic="CTSans-Bold")
                result = ("CTSans", "CTSans-Bold")
                break
            except Exception:  # pragma: no cover - font problems fall back
                continue
    _FONT_CACHE["fonts"] = result
    return result


def to_pdf(text: str, title: str | None = None) -> bytes:
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    regular, bold = _fonts()
    body = ParagraphStyle("body", fontName=regular, fontSize=10.5, leading=15, alignment=TA_LEFT, spaceAfter=6)
    heads = {lvl: ParagraphStyle(f"h{lvl}", fontName=bold, fontSize=size, leading=size * 1.3, spaceBefore=10, spaceAfter=6)
             for lvl, size in {1: 18, 2: 15, 3: 13, 4: 11.5, 5: 11, 6: 10.5}.items()}

    def markup(content: str) -> str:
        content = escape(content)
        return _BOLD.sub(lambda m: f"<b>{m.group(1)}</b>", content)

    story: list = []
    pending_list: list = []
    pending_kind: str | None = None
    table_rows: list[list[str]] = []

    def flush_list():
        nonlocal pending_kind
        if pending_list:
            story.append(ListFlowable([ListItem(Paragraph(markup(t), body), leftIndent=12) for t in pending_list],
                                      bulletType="bullet" if pending_kind == "bullet" else "1",
                                      bulletFontName=regular, leftIndent=14, bulletFontSize=9))
            pending_list.clear()
        pending_kind = None

    def flush_table():
        if table_rows:
            cols = max(len(r) for r in table_rows)
            data = [[Paragraph(markup(r[j] if j < len(r) else ""), body) for j in range(cols)] for r in table_rows]
            table = Table(data, repeatRows=1)
            table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, "#999999"), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            story.append(table)
            story.append(Spacer(1, 6))
            table_rows.clear()

    for kind, payload in _blocks(text):
        if kind not in ("bullet", "number"):
            flush_list()
        if kind != "table_row":
            flush_table()
        if kind == "heading":
            level, content = payload
            story.append(Paragraph(markup(content.replace("**", "")), heads[level]))
        elif kind in ("bullet", "number"):
            if pending_kind and pending_kind != kind:
                flush_list()
            pending_kind = kind
            pending_list.append(payload if kind == "bullet" else payload[1])
        elif kind == "table_row":
            table_rows.append(payload)
        else:
            story.append(Paragraph(markup(payload), body))
    flush_list()
    flush_table()
    if not story:
        story.append(Paragraph("", body))

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm,
                            bottomMargin=18 * mm, title=(title or "Transformation")[:200], author="Content Transformer")

    def footer(canvas, document):
        canvas.saveState()
        canvas.setFont(regular, 8)
        canvas.drawRightString(A4[0] - 20 * mm, 10 * mm, f"Page {document.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()


def export(text: str, fmt: str, title: str | None = None) -> bytes:
    fmt = (fmt or "").lower()
    if fmt == "txt":
        return to_txt(text)
    if fmt == "docx":
        return to_docx(text, title)
    if fmt == "pdf":
        return to_pdf(text, title)
    raise ValueError("Export format must be txt, pdf or docx.")


def plain_words(text: str) -> list[str]:
    """Words of the text with Markdown markers removed — used to validate exports."""
    cleaned = re.sub(r"^#{1,6}\s+", "", text or "", flags=re.M)
    cleaned = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", cleaned, flags=re.M)
    cleaned = cleaned.replace("**", "")
    cleaned = re.sub(r"^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*$", "", cleaned, flags=re.M)
    cleaned = cleaned.replace("|", " ")
    return re.findall(r"[^\W_]+(?:['’][^\W_]+)?", cleaned)
