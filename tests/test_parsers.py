import pytest

from src import parsers
from src.parsers import ParseError, extract_text, validate_file
from tests.helpers import make_docx, make_encrypted_pdf, make_pdf


class TestValidateFile:
    @pytest.mark.parametrize("name", ["a.pdf", "B.DOCX", "notes.md", "x.txt", "dotted.name.TXT"])
    def test_supported(self, name):
        validate_file(name)

    @pytest.mark.parametrize("name", ["virus.exe", "archive.zip", "noextension", "photo.png"])
    def test_unsupported(self, name):
        with pytest.raises(ValueError, match="Unsupported file type"):
            validate_file(name)


class TestPlainText:
    def test_utf8(self):
        assert extract_text("café — ação".encode(), "a.txt") == "café — ação"

    def test_bom_is_stripped(self):
        assert extract_text(b"\xef\xbb\xbf# Title", "a.md") == "# Title"

    def test_latin1_is_a_parse_error_not_a_crash(self):
        with pytest.raises(ParseError, match="UTF-8"):
            extract_text("ação".encode("latin-1"), "a.txt")


class TestPdf:
    def test_text_is_extracted(self):
        assert "Hello vector search" in extract_text(make_pdf("Hello vector search"), "a.pdf")

    def test_corrupt_file(self):
        with pytest.raises(ParseError, match="Could not read the PDF"):
            extract_text(b"%PDF-1.4 definitely not a pdf", "a.pdf")

    def test_password_protected(self):
        with pytest.raises(ParseError, match="password"):
            extract_text(make_encrypted_pdf("secret"), "a.pdf")

    def test_pdf_without_text_yields_empty_string(self):
        import io

        from pypdf import PdfWriter

        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        buffer = io.BytesIO()
        writer.write(buffer)
        assert extract_text(buffer.getvalue(), "scan.pdf") == ""


class TestDocx:
    def test_paragraphs(self):
        text = extract_text(make_docx(["First paragraph.", "Second paragraph."]), "a.docx")
        assert text == "First paragraph.\n\nSecond paragraph."

    def test_tables_are_included(self):
        data = make_docx(["Intro text."], table=[["Name", "Role"], ["Ada", "Engineer"]])
        text = extract_text(data, "a.docx")
        assert "Intro text." in text
        assert "Name | Role" in text
        assert "Ada | Engineer" in text

    def test_not_a_docx(self):
        with pytest.raises(ParseError, match="valid .docx"):
            extract_text(b"this is not a zip file", "a.docx")

    def test_zip_bomb_guard(self, monkeypatch):
        monkeypatch.setattr(parsers, "MAX_UNCOMPRESSED_BYTES", 1000)
        with pytest.raises(ParseError, match="unreasonable size"):
            extract_text(make_docx(["hello"] * 50), "bomb.docx")
