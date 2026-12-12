"""Text extraction from .txt (UTF-8), .docx (python-docx), and .pdf (PyMuPDF)."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pymupdf as fitz
from docx import Document as DocxDocument

SUPPORTED_EXTENSIONS = {".txt", ".docx", ".pdf"}


class FileExtractionError(ValueError):
    """Base error raised when uploaded or corpus file text extraction fails."""


class UnsupportedFileFormatError(FileExtractionError):
    """Raised for unsupported file extensions."""


class FileTooLargeError(FileExtractionError):
    """Raised when a file exceeds the configured maximum size."""


class PdfNoTextLayerError(FileExtractionError):
    """Raised when a PDF contains pages but no extractable text layer."""


class CorruptedFileError(FileExtractionError):
    """Raised when a file is malformed, encrypted, or unreadable UTF-8."""


def extract_text_from_bytes(
    data: bytes,
    filename: str,
    max_size_bytes: int = 52_428_800,
) -> str:
    """Validate file extension/size and extract plain UTF-8 text from .txt/.docx/.pdf."""
    ext = Path(filename or "").suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise UnsupportedFileFormatError(
            "Непідтримуваний формат файлу. Дозволені формати: .txt, .docx, .pdf."
        )

    if len(data) == 0:
        raise CorruptedFileError("Файл порожній або не містить тексту.")

    if len(data) > max_size_bytes:
        max_mb = max_size_bytes // (1024 * 1024)
        raise FileTooLargeError(
            f"Розмір файлу перевищує максимально допустимий ліміт ({max_mb} МБ)."
        )

    if ext == ".txt":
        return _extract_txt(data)
    if ext == ".docx":
        return _extract_docx(data)
    return _extract_pdf(data)


def _extract_txt(data: bytes) -> str:
    """Decode UTF-8 text file (with optional UTF-8 BOM)."""
    if b"\x00" in data[:4096]:
        raise CorruptedFileError("Файл .txt містить бінарні дані замість тексту в кодуванні UTF-8.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CorruptedFileError(
            "Не вдалося прочитати файл .txt у кодуванні UTF-8. Перевірте кодування файлу."
        ) from exc

    if not text.strip():
        raise CorruptedFileError("Текстовий файл не містить жодних символів.")
    return text


def _extract_docx(data: bytes) -> str:
    """Extract paragraph and table text from a .docx document, discarding non-text media."""
    try:
        doc = DocxDocument(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError, KeyError, OSError) as exc:
        raise CorruptedFileError(
            "Не вдалося прочитати файл .docx: документ пошкоджений або має невірну структуру."
        ) from exc
    except Exception as exc:  # noqa: BLE001
        raise CorruptedFileError("Помилка обробки файлу .docx.") from exc

    parts: list[str] = []
    for paragraph in doc.paragraphs:
        if paragraph.text and paragraph.text.strip():
            parts.append(paragraph.text.strip())

    for table in doc.tables:
        for row in table.rows:
            row_cells = [cell.text.strip() for cell in row.cells if cell.text and cell.text.strip()]
            if row_cells:
                parts.append(" ".join(row_cells))

    extracted = "\n".join(parts).strip()
    if not extracted:
        raise CorruptedFileError("Документ .docx не містить текстового вмісту.")
    return extracted


def _extract_pdf(data: bytes) -> str:
    """Extract text layer from PDF via PyMuPDF and reject image-only/scanned PDFs."""
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:  # noqa: BLE001
        raise CorruptedFileError(
            "Не вдалося відкрити PDF-файл: документ пошкоджений або має недійсний формат."
        ) from exc

    try:
        if doc.is_encrypted:
            raise CorruptedFileError("PDF-файл захищений паролем і не може бути прочитаний.")
        page_count = len(doc)
        if page_count == 0:
            raise CorruptedFileError("PDF-файл не містить жодної сторінки.")

        pages_text: list[str] = []
        for page in doc:
            page_txt = page.get_text("text") or ""
            if page_txt.strip():
                pages_text.append(page_txt.strip())

        extracted = "\n".join(pages_text).strip()
        non_ws_count = sum(1 for ch in extracted if not ch.isspace())
        if non_ws_count < 10:
            raise PdfNoTextLayerError(
                "PDF-файл не містить текстового шару (ймовірно, це відскановане зображення). "
                "Завантажте PDF із текстовим шаром, .docx або .txt."
            )
        return extracted
    finally:
        doc.close()
