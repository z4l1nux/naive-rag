"""Turn an uploaded file into plain text."""

from __future__ import annotations

import io
import logging
import zipfile

log = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = {"pdf", "docx", "md", "txt"}

# A .docx is a zip.  A few KB can expand to gigabytes ("zip bomb"), so refuse files
# whose declared uncompressed size is unreasonable before handing them to a parser.
MAX_UNCOMPRESSED_BYTES = 200 * 1024 * 1024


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
        return _extract_pdf(data)
    if ext == "docx":
        return _extract_docx(data)
    if ext in ("md", "txt"):
        return _extract_plain(data)

    raise ValueError(f"Unsupported file type: .{ext}")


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


def _extract_docx(data: bytes) -> str:
    from docx import Document
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            declared = sum(info.file_size for info in archive.infolist())
    except zipfile.BadZipFile as exc:
        raise ParseError("The file is not a valid .docx document.") from exc
    if declared > MAX_UNCOMPRESSED_BYTES:
        raise ParseError("The document expands to an unreasonable size and was rejected.")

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
