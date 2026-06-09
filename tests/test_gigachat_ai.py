"""Тесты для AI-утилит (app/services/gigachat_ai.py)."""
import json

import pytest

from app.services.gigachat_ai import _extract_json, AIError


class TestExtractJson:
    def test_clean_json(self):
        data = {"verdict": "green", "summary": "test"}
        result = _extract_json(json.dumps(data))
        assert result == data

    def test_markdown_wrapped(self):
        data = {"verdict": "green", "summary": "test"}
        wrapped = f"```json\n{json.dumps(data)}\n```"
        result = _extract_json(wrapped)
        assert result == data

    def test_trailing_comma(self):
        bad = '{"verdict": "green", "risks": [{"level": "high"},],}'
        result = _extract_json(bad)
        assert result["verdict"] == "green"
        assert len(result["risks"]) == 1

    def test_extra_text_before_and_after(self):
        data = {"verdict": "yellow", "summary": "hello world"}
        text = f"Here is the result:\n{json.dumps(data)}\nPlease let me know if you need more."
        result = _extract_json(text)
        assert result["verdict"] == "yellow"

    def test_invalid_json_raises(self):
        with pytest.raises(AIError):
            _extract_json("this is not json at all")

    def test_empty_raises(self):
        with pytest.raises(AIError):
            _extract_json("")
