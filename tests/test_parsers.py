import io
import zipfile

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
    def test_nul_characters_are_removed(self):
        """PostgreSQL text columns cannot store them; PDF extractors emit them regularly."""
        assert extract_text(b"he\x00llo wor\x00ld", "a.txt") == "hello world"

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

    def test_a_real_document_is_far_inside_the_limits(self):
        paragraphs = [f"Paragraph number {i} with a few words in it." for i in range(5000)]
        assert extract_text(make_docx(paragraphs), "long.docx").count("Paragraph number") == 5000

    def test_an_xml_bomb_is_refused_before_it_is_parsed(self):
        """~5 MB of empty paragraphs: a few KB on disk, millions of nodes once parsed."""
        bomb = io.BytesIO()
        with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("word/document.xml", "<w:p/>" * (parsers.MAX_XML_TAGS + 10))
        assert len(bomb.getvalue()) < 100_000  # the upload limit would never notice it

        with pytest.raises(ParseError, match="unreasonable size"):
            extract_text(bomb.getvalue(), "bomb.docx")

    def test_the_tag_budget_is_counted_across_all_the_xml_parts(self, monkeypatch):
        monkeypatch.setattr(parsers, "MAX_XML_TAGS", 40)
        with pytest.raises(ParseError, match="unreasonable size"):
            extract_text(make_docx(["hello"] * 30), "many.docx")

    def test_an_archive_with_thousands_of_entries_is_refused(self, monkeypatch):
        monkeypatch.setattr(parsers, "MAX_ZIP_ENTRIES", 3)
        with pytest.raises(ParseError, match="too many files"):
            extract_text(make_docx(["hello"]), "crowded.docx")

    def test_a_corrupt_member_is_a_parse_error_not_a_crash(self):
        good = make_docx(["hello"])
        # Flip bytes in the middle of the archive: the directory survives, the data does not.
        damaged = bytearray(good)
        middle = len(damaged) // 2
        damaged[middle : middle + 40] = bytes(40)
        with pytest.raises(ParseError):
            extract_text(bytes(damaged), "damaged.docx")
