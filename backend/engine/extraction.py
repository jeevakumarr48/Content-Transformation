"""Document text extraction for TXT, PDF and DOCX.

Everything happens in memory: uploaded bytes are never written to disk, so
there are no temporary files to clean up. Output is Markdown-flavoured plain
text: headings become `#` lines and paragraphs are separated by blank lines,
which is what the chunker and the AI prompts expect.
"""
from __future__ import annotations

import io
import os
import re
import zipfile
from statistics import median

ALLOWED_EXTENSIONS = {".txt": "text/plain", ".pdf": "application/pdf",
                      ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
# Browsers send a range of MIME types; accept these and verify the bytes ourselves.
ACCEPTED_MIME = {
    ".txt": {"text/plain", "application/octet-stream", "text/markdown", ""},
    ".pdf": {"application/pdf", "application/x-pdf", "application/octet-stream", ""},
    ".docx": {ALLOWED_EXTENSIONS[".docx"], "application/octet-stream", "application/zip", ""},
}


class ExtractionError(ValueError):
    """User-facing extraction problem (bad type, corrupted, encrypted, empty)."""

    def __init__(self, message: str, code: str = "extraction_failed"):
        super().__init__(message)
        self.code = code


def validate_upload(filename: str, content_type: str | None, data: bytes, max_bytes: int) -> str:
    ext = os.path.splitext(filename or "")[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ExtractionError(f"Unsupported file type '{ext or 'none'}'. Upload a .txt, .pdf or .docx file.", "unsupported_type")
    mime = (content_type or "").split(";")[0].strip().lower()
    if mime not in ACCEPTED_MIME[ext]:
        raise ExtractionError(f"The file's MIME type ({mime}) does not match a {ext} file.", "mime_mismatch")
    if not data:
        raise ExtractionError("The file is empty.", "empty_file")
    if len(data) > max_bytes:
        raise ExtractionError(f"The file is larger than the {max_bytes // (1024 * 1024)} MB limit.", "too_large")
    if ext == ".pdf" and not data.lstrip()[:5].startswith(b"%PDF"):
        raise ExtractionError("This file does not look like a valid PDF.", "corrupted")
    if ext == ".docx":
        if not data.startswith(b"PK"):
            if data.startswith(b"\xd0\xcf\x11\xe0"):
                raise ExtractionError("This looks like an encrypted or legacy Word (.doc) file. Save it as an unprotected .docx and try again.", "encrypted")
            raise ExtractionError("This file does not look like a valid DOCX document.", "corrupted")
    if ext == ".txt" and b"\x00" in data[:4096] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise ExtractionError("This file contains binary data, not plain text.", "corrupted")
    return ext


# ------------------------------------------------------------------ TXT
def extract_txt(data: bytes) -> tuple[str, dict]:
    for encoding in ("utf-8-sig", "utf-16") if data.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover - latin-1 always decodes
        raise ExtractionError("Could not decode the text file.")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip(), {"pages": 1}


# ------------------------------------------------------------------ PDF
_LIST_RE = re.compile(r"^\s*(?:[-*•▪‣◦]|\(?\d{1,3}[.)]|[a-z][.)])\s+")


def _pdf_page_paragraphs(page) -> list[str]:
    """Rebuild paragraphs from positioned lines using vertical gaps."""
    try:
        lines = page.extract_text_lines(layout=False, strip=True, return_chars=False)
    except Exception:
        lines = None
    if not lines:
        raw = page.extract_text() or ""
        return [p.strip() for p in re.split(r"\n\s*\n", raw) if p.strip()]

    heights = [max(1.0, l["bottom"] - l["top"]) for l in lines]
    typical_height = median(heights)
    gaps = [lines[i]["top"] - lines[i - 1]["bottom"] for i in range(1, len(lines))]
    positive = [g for g in gaps if g > 0]
    typical_gap = median(positive) if positive else typical_height * 0.3

    paragraphs: list[str] = []
    current: list[str] = []
    for i, line in enumerate(lines):
        text = line["text"].strip()
        if not text or re.fullmatch(r"(?:page\s*)?\d{1,4}(?:\s*(?:of|/)\s*\d{1,4})?", text, re.I):
            continue
        height = heights[i]
        new_para = False
        if current:
            gap = line["top"] - lines[i - 1]["bottom"]
            if gap > max(typical_gap * 1.8, typical_height * 0.6):
                new_para = True
            elif _LIST_RE.match(text):
                new_para = True
            elif height > typical_height * 1.25 or heights[i - 1] > typical_height * 1.25:
                new_para = True  # font size change -> heading boundary
        if new_para:
            paragraphs.append(_join_lines(current))
            current = []
        current.append(text)
        is_heading_line = height > typical_height * 1.25 and len(text) < 120
        if is_heading_line:
            paragraphs.append("## " + text if not text.startswith("#") else text)
            current = []
    if current:
        paragraphs.append(_join_lines(current))
    return [p for p in paragraphs if p.strip()]


def _join_lines(lines: list[str]) -> str:
    out = ""
    for line in lines:
        if not out:
            out = line
        elif out.endswith("-") and line[:1].islower():
            out = out[:-1] + line  # de-hyphenate words broken across lines
        else:
            out += " " + line
    return out


def _is_password_error(exc: BaseException) -> bool:
    seen = 0
    while exc is not None and seen < 5:
        label = f"{type(exc).__name__} {exc} {' '.join(repr(a) for a in getattr(exc, 'args', ()))}"
        if re.search(r"password|encrypt", label, re.I):
            return True
        exc = exc.__cause__ or exc.__context__
        seen += 1
    return False


def extract_pdf(data: bytes) -> tuple[str, dict]:
    import pdfplumber
    from pdfminer.pdfdocument import PDFPasswordIncorrect, PDFEncryptionError
    try:
        pdf = pdfplumber.open(io.BytesIO(data))
    except (PDFPasswordIncorrect, PDFEncryptionError) as exc:
        raise ExtractionError("This PDF is password-protected. Remove the password and upload it again.", "encrypted") from exc
    except Exception as exc:
        if _is_password_error(exc):
            raise ExtractionError("This PDF is password-protected. Remove the password and upload it again.", "encrypted") from exc
        raise ExtractionError("This PDF could not be read. It may be corrupted.", "corrupted") from exc
    try:
        with pdf:
            page_count = len(pdf.pages)
            pages_text = []
            empty_pages = 0
            for page in pdf.pages:
                paras = _pdf_page_paragraphs(page)
                if not paras:
                    empty_pages += 1
                pages_text.append(paras)
    except ExtractionError:
        raise
    except Exception as exc:
        if _is_password_error(exc):
            raise ExtractionError("This PDF is password-protected. Remove the password and upload it again.", "encrypted") from exc
        raise ExtractionError("This PDF could not be read. It may be corrupted.", "corrupted") from exc

    # Join a paragraph that continues across a page break.
    merged: list[str] = []
    for paras in pages_text:
        for j, para in enumerate(paras):
            if (j == 0 and merged and not merged[-1].startswith("#") and not para.startswith("#")
                    and not re.search(r"[.!?:;\"”)]$", merged[-1]) and para[:1].islower()):
                merged[-1] = _join_lines([merged[-1], para])
            else:
                merged.append(para)
    text = "\n\n".join(merged).strip()
    meta = {"pages": page_count}
    if empty_pages:
        meta["warning"] = (f"{empty_pages} of {page_count} pages had no extractable text (they may be scanned images). "
                           "Text on those pages was not included.")
    return text, meta


# ------------------------------------------------------------------ DOCX
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def extract_docx(data: bytes) -> tuple[str, dict]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = set(zf.namelist())
            if "EncryptionInfo" in names or "EncryptedPackage" in names:
                raise ExtractionError("This Word document is password-protected.", "encrypted")
            if "word/document.xml" not in names:
                raise ExtractionError("This file is not a valid DOCX document.", "corrupted")
    except zipfile.BadZipFile as exc:
        raise ExtractionError("This DOCX file is corrupted.", "corrupted") from exc

    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    try:
        doc = Document(io.BytesIO(data))
    except Exception as exc:
        raise ExtractionError("This DOCX file could not be opened. It may be corrupted.", "corrupted") from exc

    out: list[str] = []
    for child in doc.element.body.iterchildren():
        if child.tag == f"{_W}p":
            para = Paragraph(child, doc)
            text = para.text.strip()
            if not text:
                continue
            style = (para.style.name if para.style is not None else "").lower()
            if style.startswith("title"):
                out.append(f"# {text}")
            elif style.startswith("heading"):
                digits = re.findall(r"\d+", style)
                level = min(6, int(digits[0])) if digits else 2
                out.append(f"{'#' * max(1, level)} {text}")
            elif "list" in style or (child.pPr is not None and child.pPr.numPr is not None):
                out.append(f"- {text}")
            else:
                out.append(text)
        elif child.tag == f"{_W}tbl":
            table = Table(child, doc)
            rows = []
            for row in table.rows:
                cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                if any(cells):
                    rows.append("| " + " | ".join(cells) + " |")
            if rows:
                header_sep = "| " + " | ".join("---" for _ in rows[0].split(" | ")) + " |"
                out.append("\n".join([rows[0], header_sep] + rows[1:]))
    # Group consecutive list items into one block so the chunker keeps them together.
    blocks: list[str] = []
    for item in out:
        if item.startswith("- ") and blocks and blocks[-1].split("\n")[-1].startswith("- "):
            blocks[-1] += "\n" + item
        else:
            blocks.append(item)
    return "\n\n".join(blocks).strip(), {"pages": None}


def extract(filename: str, data: bytes, content_type: str | None, max_bytes: int) -> dict:
    ext = validate_upload(filename, content_type, data, max_bytes)
    if ext == ".pdf":
        text, meta = extract_pdf(data)
    elif ext == ".docx":
        text, meta = extract_docx(data)
    else:
        text, meta = extract_txt(data)
    if not text.strip():
        hint = " It may be a scanned image without a text layer." if ext == ".pdf" else ""
        raise ExtractionError(f"No readable text was found in this file.{hint}", "no_text")
    return {"text": text, "extension": ext.lstrip("."), "pages": meta.get("pages"), "warning": meta.get("warning")}
