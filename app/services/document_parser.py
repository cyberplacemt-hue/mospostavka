"""Извлечение текста из загруженных файлов ТЗ."""
from __future__ import annotations

import io
import logging
import os
import re
import subprocess
import tempfile
from pathlib import Path

from docx import Document
from pypdf import PdfReader

log = logging.getLogger(__name__)


def extract_text(filename: str, blob: bytes) -> str:
    name = filename.lower()
    if name.endswith(".pdf"):
        return _from_pdf(blob)
    if name.endswith(".docx"):
        return _from_docx(blob)
    if name.endswith(".doc"):
        return _from_doc(blob, filename)
    if name.endswith(".txt"):
        return blob.decode("utf-8", errors="ignore")
    raise ValueError(f"Неподдерживаемый формат: {filename}. Загрузите PDF, DOC, DOCX или TXT.")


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


def _from_rtf(blob: bytes) -> str | None:
    """Если blob — RTF, извлекает текст через striprtf."""
    # Проверяем первые 500 байт на признаки RTF, игнорируя BOM и пробелы
    sample = blob[:500]
    try:
        text = sample.decode("ascii", errors="ignore")
    except Exception:
        return None
    cleaned = text.lstrip(" \t\r\n\x00\ufeff")
    if not cleaned.startswith("{"):
        return None
    if "\\rtf" not in text.lower():
        return None
    try:
        from striprtf.striprtf import rtf_to_text
        return rtf_to_text(blob.decode("utf-8", errors="ignore")).strip()
    except Exception as exc:
        log.debug("RTF parse failed: %s", exc)
        return None


def _from_libreoffice(path: Path) -> str | None:
    """Fallback: конвертация через LibreOffice headless в TXT."""
    candidates = [
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    ]
    soffice = None
    for c in candidates:
        if os.path.exists(c):
            soffice = c
            break
    if not soffice:
        return None
    out_dir = tempfile.mkdtemp()
    try:
        subprocess.run(
            [soffice, "--headless", "--convert-to", "txt", "--outdir", out_dir, str(path)],
            capture_output=True,
            timeout=30,
            check=True,
        )
        out_file = Path(out_dir) / (path.stem + ".txt")
        if out_file.exists():
            return out_file.read_text(encoding="utf-8", errors="ignore").strip()
    except Exception as exc:
        log.debug("LibreOffice fallback failed: %s", exc)
    finally:
        try:
            import shutil
            shutil.rmtree(out_dir, ignore_errors=True)
        except Exception:
            pass
    return None


def _from_antiword(path: Path) -> str | None:
    """Fallback через antiword/catdoc (если установлены в PATH)."""
    for cmd in ("antiword", "catdoc"):
        try:
            result = subprocess.run(
                [cmd, str(path)],
                capture_output=True,
                timeout=15,
                check=True,
                text=False,
            )
            return result.stdout.decode("utf-8", errors="ignore").strip()
        except Exception:
            continue
    return None


def _from_textract(path: Path) -> str | None:
    """Fallback через textract (использует antiword/catdoc)."""
    try:
        import textract
        raw = textract.process(str(path))
        return raw.decode("utf-8", errors="ignore").strip()
    except Exception as exc:
        log.debug("textract fallback failed: %s", exc)
        return None


def _from_olefile(path: Path) -> str | None:
    """Извлекает текст из OLE2 .doc через olefile (pure Python)."""
    try:
        import olefile
    except ImportError:
        return None
    try:
        ole = olefile.OleFileIO(str(path))
        # В .doc текст обычно лежит в потоке "WordDocument"
        if ole.exists("WordDocument"):
            data = ole.openstream("WordDocument").read()
            # Текст в старых .doc начинается после FIB заголовка (примерно offset 512)
            # Пробуем извлечь UTF-16LE или cp1251
            candidates = []
            try:
                candidates.append(data[512:].decode("utf-16le", errors="ignore"))
            except Exception:
                pass
            try:
                candidates.append(data.decode("utf-16le", errors="ignore"))
            except Exception:
                pass
            try:
                candidates.append(data.decode("cp1251", errors="ignore"))
            except Exception:
                pass
            # Выбираем кандидата с наибольшим количеством читаемых слов
            best = ""
            best_score = 0
            for cand in candidates:
                # Подсчитываем русские и латинские слова
                words = re.findall(r"[A-Za-zА-Яа-я0-9]{3,}", cand)
                score = len(words)
                if score > best_score:
                    best_score = score
                    best = cand
            if best_score > 5:
                # Очистка: оставляем только читаемые строки
                lines = [line.strip() for line in best.splitlines() if len(line.strip()) > 2]
                return "\n".join(lines).strip()
        ole.close()
    except Exception as exc:
        log.debug("olefile fallback failed: %s", exc)
    return None


def _from_binary_brute_force(blob: bytes) -> str | None:
    """Brute-force: извлекает читаемые строки из бинарного .doc."""
    candidates = []
    # UTF-16LE — очень распространен в .doc
    try:
        candidates.append(blob.decode("utf-16le", errors="ignore"))
    except Exception:
        pass
    # cp1251 — русские .doc
    try:
        candidates.append(blob.decode("cp1251", errors="ignore"))
    except Exception:
        pass
    # latin-1 — fallback для западных документов
    try:
        candidates.append(blob.decode("latin-1", errors="ignore"))
    except Exception:
        pass

    best = ""
    best_score = 0
    for cand in candidates:
        # Ищем слова (русские, латинские, цифры) длиной 3+
        words = re.findall(r"[A-Za-zА-Яа-яЁё0-9\-/]{3,}", cand)
        # Также считаем осмысленные строки
        lines = [line.strip() for line in cand.splitlines() if 10 <= len(line.strip()) <= 200]
        score = len(words) + len(lines) * 2
        if score > best_score:
            best_score = score
            best = cand

    if best_score < 10:
        return None

    # Фильтруем: оставляем строки с буквами
    result_lines = []
    for line in best.splitlines():
        line = line.strip()
        if len(line) < 3:
            continue
        # Убираем строки из одних цифр/спецсимволов
        if not re.search(r"[A-Za-zА-Яа-яЁё]", line):
            continue
        # Убираем слишком длинные строки без пробелов (вероятно бинарный мусор)
        if len(line) > 150 and " " not in line:
            continue
        result_lines.append(line)

    return "\n".join(result_lines).strip()


def _from_word_com(path: Path) -> str | None:
    """Извлекает текст из бинарного .doc через Microsoft Word COM (DispatchEx)."""
    try:
        import win32com.client
    except ImportError:
        return None
    word = None
    doc = None
    try:
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        word.ScreenUpdating = False

        # Пробуем сначала Auto (0), потом Document (1)
        for fmt in (0, 1):
            try:
                doc = word.Documents.Open(
                    path.resolve(),
                    ReadOnly=True,
                    Format=fmt,
                    ConfirmConversions=False,
                    AddToRecentFiles=False,
                )
                text = doc.Range().Text
                doc.Close(SaveChanges=False)
                doc = None
                word.Quit()
                word = None
                return text.strip()
            except Exception as inner:
                log.debug("Word COM fmt=%s failed: %s", fmt, inner)
                if doc:
                    try:
                        doc.Close(SaveChanges=False)
                    except Exception:
                        pass
                    doc = None
        return None
    except Exception as exc:
        log.warning("Word COM failed: %s", exc)
        return None
    finally:
        if doc:
            try:
                doc.Close(SaveChanges=False)
            except Exception:
                pass
        if word:
            try:
                word.Quit()
            except Exception:
                pass


def _from_doc(blob: bytes, filename: str) -> str:
    """Извлекает текст из .doc с множественными fallback."""
    # 1. Многие .doc на самом деле .docx (PK zip header)
    if blob[:2] == b"PK":
        try:
            text = _from_docx(blob)
            log.info("Parsed %s as ZIP/DOCX in disguise", filename)
            return text
        except Exception as exc:
            log.debug("DOCX-in-disguise failed: %s", exc)

    # 2. RTF
    rtf_text = _from_rtf(blob)
    if rtf_text is not None:
        log.info("Parsed %s as RTF", filename)
        return rtf_text

    # 3. Brute-force из бинарного содержимого (olefile / raw text)
    brute = _from_binary_brute_force(blob)
    if brute:
        log.info("Parsed %s via brute-force text extraction", filename)
        return brute

    # 4. Записываем на диск для нативных инструментов
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".doc", delete=False) as tmp:
            tmp.write(blob)
            tmp_path = tmp.name
        path = Path(tmp_path)

        # 4a. olefile (pure Python, не требует Word)
        ole_text = _from_olefile(path)
        if ole_text is not None:
            log.info("Parsed %s via olefile", filename)
            return ole_text

        # 4b. Word COM (DispatchEx — отдельный процесс, не мешает пользователю)
        com_text = _from_word_com(path)
        if com_text is not None:
            return com_text

        # 4c. LibreOffice
        lo_text = _from_libreoffice(path)
        if lo_text is not None:
            return lo_text

        # 4d. antiword / catdoc
        aw_text = _from_antiword(path)
        if aw_text is not None:
            return aw_text

        # 4e. textract
        tx_text = _from_textract(path)
        if tx_text is not None:
            return tx_text

        # Ничего не помогло
        raise ValueError(
            f"Не удалось прочитать {filename}: "
            "файл не является ни RTF, ни DOCX в disguise, "
            "а Microsoft Word / LibreOffice / antiword / olefile не смогли его открыть. "
            "Сохраните файл как .docx или .pdf и загрузите заново."
        )
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except Exception:
                pass
