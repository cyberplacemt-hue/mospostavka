"""Тесты для генератора отчётов (app/services/report_generator.py)."""
import json
from pathlib import Path

import pytest

from app.services import report_generator


class TestGenerateReport:
    def test_basic_report(self, tmp_path):
        # Patch REPORT_DIR for test
        original_dir = report_generator.REPORT_DIR
        report_generator.REPORT_DIR = tmp_path
        try:
            tender = {
                "reg_number": "0149300004226000017",
                "law": "44-ФЗ",
                "customer_name": "ООО МедТех",
                "customer_inn": "7701234567",
                "nmck": 45000,
                "deadline": "06.05.2026 09:00",
                "bid_price": 0,
                "cost": 30000,
                "logistics": 2000,
                "other_expenses": 500,
                "regime": "ausn_income",
                "entity": "ip",
                "has_employees": 0,
                "status": "Найдена",
                "ai_analysis": "",
                "risk_score": 0,
                "next_action": "Проверить РУ",
                "notes": "Тестовая заметка",
            }
            ai_data = {
                "verdict": "yellow",
                "verdict_reason": "Требуется РУ",
                "summary": "Закупка аптечек",
                "object": "50 аптечек",
                "risks": [{"level": "medium", "title": "Нет РУ", "description": "Нужно получить"}],
                "checks": {"needs_registry_rf": True, "needs_license": False},
            }
            path = report_generator.generate_report(tender, ai_data)
            assert path.exists()
            assert path.suffix == ".html"
            text = path.read_text(encoding="utf-8")
            assert "0149300004226000017" in text
            assert "Закупка аптечек" in text
            assert "Требуется РУ" in text
            assert "РУ" in text
            assert "Тестовая заметка" in text
            assert "Нет РУ" in text
        finally:
            report_generator.REPORT_DIR = original_dir

    def test_report_without_ai(self, tmp_path):
        original_dir = report_generator.REPORT_DIR
        report_generator.REPORT_DIR = tmp_path
        try:
            tender = {
                "reg_number": "99999999999",
                "law": "223-ФЗ",
                "customer_name": "",
                "customer_inn": "",
                "nmck": 0,
                "deadline": "",
                "bid_price": 0,
                "cost": 0,
                "logistics": 0,
                "other_expenses": 0,
                "regime": "ausn_income",
                "entity": "ip",
                "has_employees": 0,
                "status": "Найдена",
                "ai_analysis": "",
                "risk_score": 0,
                "next_action": "",
                "notes": "",
            }
            path = report_generator.generate_report(tender)
            assert path.exists()
            text = path.read_text(encoding="utf-8")
            assert "99999999999" in text
            assert "Анализ отсутствует" in text
        finally:
            report_generator.REPORT_DIR = original_dir
