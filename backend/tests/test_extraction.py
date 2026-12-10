import io
import zipfile

import pytest

from backend.engine.extraction import ExtractionError, extract
from backend.engine.tokens import count_words

from .docgen import make_docx, make_pdf, make_text

MB = 25 * 1024 * 1024


def words_of(text):
    import re
    return re.findall(r"[A-Za-z0-9%]+", text.replace("#", ""))


def test_txt_extraction_preserves_paragraphs_and_encodings():
    data = "Title line\r\n\r\nFirst paragraph.\r\nStill first.\r\n\r\n\r\n\r\nSecond — café.".encode("utf-8")
    result = extract("notes.txt", data, "text/plain", MB)
    assert result["text"] == "Title line\n\nFirst paragraph.\nStill first.\n\nSecond — café."
    cp = "Naïve résumé".encode("cp1252")
    assert extract("x.txt", cp, "text/plain", MB)["text"] == "Naïve résumé"


def test_pdf_multi_page_extraction_rebuilds_paragraphs():
    text = make_text(3_000)
    result = extract("report.pdf", make_pdf(text), "application/pdf", MB)
    assert result["pages"] > 3
    out = result["text"]
    # Every sentence survives, in order, and paragraphs are separated by blank lines.
    assert words_of(out) == words_of(text)
    assert out.count("\n\n") >= text.count("\n\n") * 0.8
    assert "## Section 1: Grid Stability" in out


def test_docx_extraction_keeps_headings_lists_and_tables():
    from docx import Document
    doc = Document()
    doc.add_heading("Battery Brief", level=1)
    doc.add_paragraph("Storage grew to 12 GWh in 2024.")
    doc.add_paragraph("Costs fell by 28%.", style="List Bullet")
    doc.add_paragraph("Installs doubled.", style="List Bullet")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Year", "GWh"
    table.cell(1, 0).text, table.cell(1, 1).text = "2024", "12"
    doc.add_heading("Outlook", level=2)
    doc.add_paragraph("Growth continues.")
    buf = io.BytesIO()
    doc.save(buf)
    out = extract("brief.docx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document", MB)["text"]
    assert out.startswith("# Battery Brief")
    assert "- Costs fell by 28%.\n- Installs doubled." in out
    assert "| Year | GWh |" in out and "| 2024 | 12 |" in out
    assert out.index("| 2024 | 12 |") < out.index("## Outlook")


def test_large_docx_and_txt_are_complete():
    text = make_text(50_000)
    docx_out = extract("big.docx", make_docx(text), "", MB)["text"]
    assert count_words(docx_out) == count_words(text)
    txt_out = extract("big.txt", text.encode(), "text/plain", MB)["text"]
    assert txt_out == text


def test_large_pdf_extraction_is_complete():
    text = make_text(25_000)
    out = extract("big.pdf", make_pdf(text), "application/pdf", MB)["text"]
    assert words_of(out) == words_of(text)


@pytest.mark.parametrize("name,data,mime,code", [
    ("x.exe", b"MZ...", "application/octet-stream", "unsupported_type"),
    ("x.pdf", b"not a pdf at all", "application/pdf", "corrupted"),
    ("x.pdf", b"%PDF-1.4\n garbage garbage", "application/pdf", "corrupted"),
    ("x.docx", b"plain text pretending", "", "corrupted"),
    ("x.docx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 100, "", "encrypted"),
    ("x.txt", b"", "text/plain", "empty_file"),
    ("x.txt", b"\x00\x01\x02binary", "text/plain", "corrupted"),
    ("x.pdf", b"%PDF-1.4", "image/png", "mime_mismatch"),
])
def test_invalid_files_are_rejected_with_clear_errors(name, data, mime, code):
    with pytest.raises(ExtractionError) as info:
        extract(name, data, mime, MB)
    assert info.value.code == code


def test_password_protected_pdf_is_reported():
    data = make_pdf("# Secret\n\nConfidential body text here.", encrypt="hunter2")
    with pytest.raises(ExtractionError) as info:
        extract("locked.pdf", data, "application/pdf", MB)
    assert info.value.code == "encrypted" and "password" in str(info.value).lower()


def test_zip_without_document_xml_is_rejected():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("hello.txt", "hi")
    with pytest.raises(ExtractionError) as info:
        extract("fake.docx", buf.getvalue(), "", MB)
    assert info.value.code == "corrupted"


def test_size_limit_enforced():
    with pytest.raises(ExtractionError) as info:
        extract("a.txt", b"a" * 2048, "text/plain", 1024)
    assert info.value.code == "too_large"
