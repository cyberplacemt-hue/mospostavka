"""Unit-тесты для AI-контракта (ai_contract.py)."""
from __future__ import annotations

import pytest

from app.services import ai_contract


class TestValidateAIResponse:
    def test_full_valid_response(self):
        data = {
            "verdict": "green",
            "verdict_reason": "Всё ок",
            "summary": "Закупка 50 аптечек",
            "checks": {
                "needs_license": False,
                "license_type": "",
                "needs_registry_rf": True,
                "registry_details": "РУ на аптечку",
                "needs_experience": False,
                "experience_details": "",
                "needs_smp": False,
            },
            "deadlines": [{"event": "Подписание", "deadline": "01.06.2026"}],
            "penalties": {"delivery_penalty": "1%", "quality_penalty": "", "other_penalties": ""},
            "risks": [
                {
                    "level": "low",
                    "title": "Небольшая НМЦК",
                    "description": "Маржа невысокая",
                    "recommendation": "Проверить точку безубытка",
                }
            ],
            "tz_traps": [
                {"type": "Сроки", "description": "10 дней", "severity": "medium"}
            ],
        }
        is_valid, errors, normalized = ai_contract.validate_ai_response(data)
        assert is_valid is True
        assert errors == []
        assert normalized["verdict"] == "green"
        assert normalized["risks"][0]["level"] == "low"

    def test_missing_required_field(self):
        data = {"verdict": "green", "verdict_reason": "", "summary": ""}
        is_valid, errors, normalized = ai_contract.validate_ai_response(data)
        assert is_valid is False
        assert any("checks" in e for e in errors)
        assert any("deadlines" in e for e in errors)

    def test_invalid_verdict_enum(self):
        data = {
            "verdict": "blue",
            "verdict_reason": "",
            "summary": "",
            "checks": {"needs_license": False, "needs_registry_rf": False, "needs_experience": False, "needs_smp": False},
            "deadlines": [],
            "penalties": {"delivery_penalty": "", "quality_penalty": "", "other_penalties": ""},
            "risks": [],
            "tz_traps": [],
        }
        is_valid, errors, normalized = ai_contract.validate_ai_response(data)
        assert is_valid is False
        assert any("verdict" in e and "blue" in e for e in errors)

    def test_risk_level_invalid_enum(self):
        data = {
            "verdict": "green",
            "verdict_reason": "",
            "summary": "",
            "checks": {"needs_license": False, "needs_registry_rf": False, "needs_experience": False, "needs_smp": False},
            "deadlines": [],
            "penalties": {"delivery_penalty": "", "quality_penalty": "", "other_penalties": ""},
            "risks": [{"level": "critical", "title": "X", "description": "D", "recommendation": "R"}],
            "tz_traps": [],
        }
        is_valid, errors, normalized = ai_contract.validate_ai_response(data)
        assert is_valid is False
        assert any("critical" in e for e in errors)

    def test_normalization_adds_defaults(self):
        data = {"verdict": "yellow", "verdict_reason": "", "summary": ""}
        is_valid, errors, normalized = ai_contract.validate_ai_response(data)
        assert normalized["checks"]["needs_license"] is False
        assert normalized["deadlines"] == []
        assert normalized["penalties"]["delivery_penalty"] == ""
        assert normalized["risks"] == []
        assert normalized["tz_traps"] == []

    def test_extra_fields_ignored(self):
        data = {
            "verdict": "green",
            "verdict_reason": "",
            "summary": "",
            "checks": {"needs_license": False, "needs_registry_rf": False, "needs_experience": False, "needs_smp": False},
            "deadlines": [],
            "penalties": {"delivery_penalty": "", "quality_penalty": "", "other_penalties": ""},
            "risks": [],
            "tz_traps": [],
            "extra_field": "should be ignored",
        }
        is_valid, errors, normalized = ai_contract.validate_ai_response(data)
        assert is_valid is True
        assert "extra_field" not in normalized

    def test_boolean_as_string_invalid(self):
        data = {
            "verdict": "green",
            "verdict_reason": "",
            "summary": "",
            "checks": {"needs_license": "false", "needs_registry_rf": False, "needs_experience": False, "needs_smp": False},
            "deadlines": [],
            "penalties": {"delivery_penalty": "", "quality_penalty": "", "other_penalties": ""},
            "risks": [],
            "tz_traps": [],
        }
        is_valid, errors, normalized = ai_contract.validate_ai_response(data)
        assert is_valid is False
        assert any("needs_license" in e and "boolean" in e for e in errors)

    def test_non_dict_root(self):
        is_valid, errors, normalized = ai_contract.validate_ai_response("not a dict")
        assert is_valid is False
        assert any("object" in e.lower() or "корень" in e.lower() for e in errors)


class TestNormalizeRisks:
    def test_filters_invalid_items(self):
        items = [
            {"level": "high", "title": "A", "description": "D", "recommendation": "R"},
            "not a dict",
            {"level": "invalid", "title": "B", "description": "D", "recommendation": "R"},
        ]
        out = ai_contract._normalize_risks(items)
        assert len(out) == 2
        assert out[0]["level"] == "high"
        assert out[1]["level"] == "low"  # invalid → defaulted to low

    def test_truncate_long_fields(self):
        items = [{"level": "medium", "title": "x" * 300, "description": "d", "recommendation": "r"}]
        out = ai_contract._normalize_risks(items)
        assert len(out[0]["title"]) == 200


class TestBuildSystemPrompt:
    def test_contains_schema(self):
        prompt = ai_contract.build_system_prompt()
        assert "JSON Schema" in prompt
        assert "verdict" in prompt
        assert "tz_traps" in prompt

    def test_includes_additions(self):
        prompt = ai_contract.build_system_prompt(industry_add="IT expert", depth_add="Deep analysis")
        assert "IT expert" in prompt
        assert "Deep analysis" in prompt


class TestBuildRepairPrompt:
    def test_includes_errors(self):
        errors = [".verdict: invalid", ".checks.needs_license: missing"]
        prompt = ai_contract.build_repair_prompt("sample text", errors)
        assert "invalid" in prompt
        assert "missing" in prompt
        assert "sample text" in prompt
        assert "verdict" in prompt
