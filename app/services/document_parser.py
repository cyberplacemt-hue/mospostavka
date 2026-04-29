"""Извлечение текста из загруженных файлов ТЗ."""
from __future__ import annotations

import io
import logging

from docx import Document
from pypdf import PdfReader

log = logging.getLogger(__name__)


def extract_text(filename: str, blob: bytes) -> str:
    name = filename.lower()
    if name.endswith(".pdf"):
        return _from_pdf(blob)
    if name.endswith(".docx"):
        return _from_docx(blob)
    if name.endswith(".txt"):
        return blob.decode("utf-8", errors="ignore")
    raise ValueError(f"Неподдерживаемый формат: {filename}. Загрузите PDF, DOCX или TXT.")


def _from_pdf(blob: bytes) -> str:
    reader = PdfReader(io.BytesIO(blob))
    parts = []
    for page in reader.pages:
        try:
            parts.append(page.extract_text() or "")
        except Exception as exc:
            log.debug("pypdf: пропуск страницы: %s", exc)
            continue
    return "\n".join(parts).strip()


def _from_docx(blob: bytes) -> str:
    doc = Document(io.BytesIO(blob))
    parts = [p.text for p in doc.paragraphs if p.text]
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts).strip()
