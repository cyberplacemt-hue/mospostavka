"""Тесты парсера документов (app/services/document_parser.py)."""
import io

import pytest

from app.services.document_parser import extract_text, _from_pdf, _from_docx, _from_rtf


class TestExtractText:
    def test_txt(self):
        text = extract_text("test.txt", "Привет мир".encode("utf-8"))
        assert "Привет мир" in text

    def test_pdf_unsupported(self):
        # Invalid PDF bytes should not crash
        with pytest.raises(Exception):
            extract_text("test.pdf", b"not a pdf")

    def test_docx_unsupported(self):
        with pytest.raises(Exception):
            extract_text("test.docx", b"not a docx")

    def test_unsupported_extension(self):
        with pytest.raises(ValueError, match="Неподдерживаемый формат"):
            extract_text("test.jpg", b"abc")

    def test_rtf_from_doc(self):
        # RTF file with .doc extension — very common
        rtf = b"{\\rtf1\\ansi\\ansicpg1251\\deff0\\nouicompat{\\fonttbl{\\f0\\fnil\\fcharset0 Calibri;}}{\\*\\generator Riched20 10.0.19041}\\viewkind4\\uc1 \\pard\\sa200\\sl276\\slmult1\\f0\\fs22\\lang9 Hello from RTF\\par}}"
        text = extract_text("test.doc", rtf)
        assert "Hello from RTF" in text

    def test_doc_with_win32com(self):
        # win32com is installed; Word will try to open the invalid doc
        # and raise an error — we verify the error message is helpful
        with pytest.raises(ValueError, match="Не удалось прочитать test.doc"):
            extract_text("test.doc", b"not a real doc file content here")

    def test_docx_in_disguise_fallback(self):
        # .docx saved with .doc extension — PK header should trigger _from_docx first,
        # but since it is not a valid ZIP, it falls back to Word COM / error.
        with pytest.raises(ValueError, match="Не удалось прочитать fake.doc"):
            extract_text("fake.doc", b"PK\x03\x04not a real zip content")
