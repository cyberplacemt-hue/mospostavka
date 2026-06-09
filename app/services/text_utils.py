"""Shared text-processing utilities."""

from __future__ import annotations

import html as html_module
import re


def _clean(text: str | None) -> str:
    if not text:
        return ""
    no_tags = re.sub(r"<[^>]+>", " ", str(text))
    decoded = html_module.unescape(no_tags)
    decoded = decoded.replace("\u00a0", " ").replace("\u2009", " ")
    return re.sub(r"\s+", " ", decoded).strip()


def _parse_money(raw: str) -> float:
    if not raw:
        return 0.0
    cleaned = re.sub(r"[^\d,.]", "", raw.replace("\u00a0", "").replace(" ", ""))
    if not cleaned:
        return 0.0
    cleaned = cleaned.replace(",", ".")
    if cleaned.count(".") > 1:
        head, _, tail = cleaned.rpartition(".")
        cleaned = head.replace(".", "") + "." + tail
    try:
        return float(cleaned)
    except ValueError:
        return 0.0
