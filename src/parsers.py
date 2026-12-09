"""Turn an uploaded file into plain text."""

from __future__ import annotations

import io
import logging
import zipfile

from .textutil import clean_text

log = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = {"pdf", "docx", "md", "txt"}

# A .docx is a zip of XML files.  A few KB can expand to gigabytes ("zip bomb"), and a modest
# amount of XML can still become gigabytes of memory once it is parsed into a tree ("XML bomb":
# millions of tiny elements).  Both are checked before the file reaches the parser.
MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024  # everything in the archive, images included
MAX_XML_TAGS = 1_000_000  # a 1,000-page Word document has roughly a quarter of that
MAX_ZIP_ENTRIES = 5_000  # a real document has a few dozen
_TOO_BIG = "The document expands to an unreasonable size and was rejected."


class ParseError(ValueError):
    """The file is of a supported type but its text could not be extracted."""


def _extension(filename: str) -> str:
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def validate_file(filename: str) -> None:
    ext = _extension(filename)
    if ext not in SUPPORTED_EXTENSIONS:
        supported = ", ".join(sorted(SUPPORTED_EXTENSIONS))
        raise ValueError(f"Unsupported file type: .{ext or '(none)'}. Use one of: {supported}")


def extract_text(data: bytes, filename: str) -> str:
    """
    Extract text from ``data``.  Synchronous and CPU-bound: call it through
    ``asyncio.to_thread`` from async code.  Raises ``ParseError`` on bad input.
    """
    ext = _extension(filename)

    if ext == "pdf":
        text = _extract_pdf(data)
    elif ext == "docx":
        text = _extract_docx(data)
    elif ext in ("md", "txt"):
        text = _extract_plain(data)
    else:
        raise ValueError(f"Unsupported file type: .{ext}")

    # PDF extractors in particular emit NUL characters, which PostgreSQL refuses to store.
    return clean_text(text)


def _extract_plain(data: bytes) -> str:
    try:
        # utf-8-sig also strips the BOM that Windows editors like to add.
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ParseError(
            "The file is not valid UTF-8 text. Re-save it as UTF-8 and try again."
        ) from exc


def _extract_pdf(data: bytes) -> str:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ParseError("The PDF is password-protected.")
        pages = [page.extract_text() or "" for page in reader.pages]
    except ParseError:
        raise
    except Exception as exc:
        log.warning("PDF parsing failed: %s", exc)
        raise ParseError("Could not read the PDF (it may be corrupted or unsupported).") from exc

    return "\n\n".join(p for p in pages if p.strip())


def _check_docx_budget(data: bytes) -> None:
    """Refuse a .docx that would be too big once unpacked and parsed.  Raises ``ParseError``."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = archive.infolist()
            if len(members) > MAX_ZIP_ENTRIES:
                raise ParseError("The .docx archive contains too many files.")
            # The sizes in the zip directory are what the reader will honour: it stops at them.
            if sum(m.file_size for m in members) > MAX_UNCOMPRESSED_BYTES:
                raise ParseError(_TOO_BIG)

            tags = 0
            for member in members:
                if not member.filename.lower().endswith((".xml", ".rels")):
                    continue
                with archive.open(member) as stream:
                    while block := stream.read(1024 * 1024):
                        tags += block.count(b"<")
                        if tags > MAX_XML_TAGS:
                            raise ParseError(_TOO_BIG)
    except ParseError:
        raise
    except Exception as exc:  # BadZipFile, an encrypted member, a corrupt stream...
        raise ParseError("The file is not a valid .docx document.") from exc


def _extract_docx(data: bytes) -> str:
    from docx import Document
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    _check_docx_budget(data)

    try:
        doc = Document(io.BytesIO(data))
        blocks: list[str] = []
        # Walk the body in document order so tables stay next to the text around them.
        for child in doc.element.body.iterchildren():
            if child.tag == qn("w:p"):
                text = Paragraph(child, doc).text
                if text.strip():
                    blocks.append(text)
            elif child.tag == qn("w:tbl"):
                for row in Table(child, doc).rows:
                    cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                    if cells:
                        blocks.append(" | ".join(cells))
    except Exception as exc:
        log.warning("DOCX parsing failed: %s", exc)
        raise ParseError("Could not read the .docx document (it may be corrupted).") from exc

    return "\n\n".join(blocks)
