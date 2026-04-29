"""Анализ контрактов организации по ИНН.

Источник: реестр контрактов на zakupki.gov.ru (HTML EPZ).
Бесплатный публичный поиск, без ключа и регистрации.
"""
from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import urlencode

import httpx
from bs4 import BeautifulSoup

from app.services import cache

BASE_URL = "https://zakupki.gov.ru/epz/contract/search/results.html"
TIMEOUT = 25.0
CACHE_TTL = 300.0
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "ru,en;q=0.8",
}

log = logging.getLogger(__name__)

_VALID_ROLES = {"supplier", "customer"}

_PAGE_SIZE = 50


class ClearSpendingError(RuntimeError):
    pass


_client: httpx.AsyncClient | None = None


async def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(timeout=TIMEOUT, headers=HEADERS, follow_redirects=True)
    return _client


async def _fetch_results_page(params: dict[str, Any]) -> str:
    qs = urlencode(params, doseq=True)
    url = f"{BASE_URL}?{qs}"
    try:
        client = await _get_client()
        resp = await client.get(url)
        resp.raise_for_status()
        return resp.text
    except httpx.HTTPStatusError as exc:
        raise ClearSpendingError(
            f"zakupki.gov.ru вернул {exc.response.status_code}"
        ) from exc
    except httpx.HTTPError as exc:
        raise ClearSpendingError(f"Сеть: {exc}") from exc


_RE_NUMBER = re.compile(r"reestrNumber=(\d{19,20})")
_RE_PRICE = re.compile(r"([\d\s\u00a0]+(?:[.,]\d+)?)\s*(?:&nbsp;)?\s*(?:&#8381;|₽|руб)", re.IGNORECASE)
_RE_DATE = re.compile(r"(\d{2}\.\d{2}\.\d{4})")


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


def _clean_text(chunk: str) -> str:
    s = re.sub(r"<[^>]+>", " ", chunk)
    s = s.replace("&nbsp;", " ").replace("&#8381;", "₽")
    s = re.sub(r"&[a-z]+;", " ", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def _parse_card_bs(entry: BeautifulSoup) -> dict | None:
    link = entry.find("a", href=_RE_NUMBER)
    if not link:
        return None
    m = _RE_NUMBER.search(link.get("href", ""))
    if not m:
        return None
    reg_number = m.group(1)

    status = ""
    status_el = entry.find(class_=re.compile(r"registry-entry__header-mid__title"))
    if status_el:
        status = status_el.get_text(strip=True)

    text = entry.get_text(separator=" ", strip=True)

    customer = ""
    cust_label = entry.find(string=re.compile(r"Заказчик"))
    if cust_label:
        a_tag = cust_label.find_next("a")
        if a_tag:
            customer = a_tag.get_text(strip=True)

    subject = ""
    subj_match = re.search(r"Объекты закупки\s+(.+?)(?:\s+Заключение|\s+Цена|\s+Срок|\s+Размещен|\s+Обновлен|\s+Вложения|\s+Сведения|\s+Дополнительная|\s+Реквизиты|\s+Уникальный|\s+Контракт|$)", text, re.DOTALL)
    if subj_match:
        subject = subj_match.group(1).strip()[:300]

    price = 0.0
    price_match = re.search(r"Цена контракта\s+([\d\s\u00a0]+(?:[.,]\d+)?)", text)
    if price_match:
        price = _parse_money(price_match.group(1))

    sign_date = ""
    sign_match = re.search(r"Заключение контракта\s+.*?(\d{2}\.\d{2}\.\d{4})", text)
    if sign_match:
        sign_date = sign_match.group(1)

    return {
        "reg_number": reg_number,
        "customer": customer or "—",
        "subject": subject or "—",
        "price": price,
        "sign_date": sign_date,
        "status": status,
        "url": f"https://zakupki.gov.ru/epz/contract/contractCard/common-info.html?reestrNumber={reg_number}",
    }


def _parse_total(html: str) -> int:
    soup = BeautifulSoup(html, "lxml")
    el = soup.find(attrs={"data-count": True})
    if el:
        try:
            return int(el["data-count"])
        except (ValueError, TypeError):
            pass
    m = re.search(r"Найдено\s*[:\-]?\s*<[^>]+>\s*([\d\s\u00a0]+)", html)
    if m:
        return int(re.sub(r"\D", "", m.group(1)) or "0")
    return 0


def _parse_cards(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "lxml")
    entries = soup.find_all(class_=re.compile(r"registry-entry"))
    cards: list[dict] = []
    for entry in entries:
        try:
            card = _parse_card_bs(entry)
            if card:
                cards.append(card)
        except Exception as exc:
            log.debug("parse card error: %s", exc)
            continue
    seen: set[str] = set()
    uniq: list[dict] = []
    for c in cards:
        if c["reg_number"] in seen:
            continue
        seen.add(c["reg_number"])
        uniq.append(c)
    return uniq


async def contracts_by_inn(
    inn: str, role: str = "supplier", limit: int = 50, max_pages: int = 3
) -> dict:
    inn = inn.strip()
    if not inn.isdigit() or len(inn) not in (10, 12):
        raise ClearSpendingError("ИНН должен содержать 10 или 12 цифр")
    if role not in _VALID_ROLES:
        raise ClearSpendingError(f"Роль должна быть одной из: {', '.join(sorted(_VALID_ROLES))}")

    cache_key = f"contracts:{inn}:{role}"
    cached = cache.get(cache_key)
    if cached is not None:
        log.debug("contracts_by_inn: кэш-попадание для %s", inn)
        return cached

    base_params: dict[str, Any] = {
        "morphology": "on",
        "fz44": "on",
        "fz223": "on",
        "fz94": "on",
        "sortBy": "UPDATE_DATE",
        "sortDirection": "false",
        "recordsPerPage": f"_{_PAGE_SIZE}",
        "showLotsInfoHidden": "false",
    }
    if role == "customer":
        base_params["contractInputNameCustomer"] = inn
    else:
        base_params["contractInputNameSupplier"] = inn

    all_cards: list[dict] = []
    total = 0
    for page in range(1, max_pages + 1):
        params = {**base_params, "pageNumber": str(page)}
        try:
            html = await _fetch_results_page(params)
        except ClearSpendingError:
            continue
        if page == 1:
            total = _parse_total(html)
        try:
            cards = _parse_cards(html)
        except Exception as exc:
            raise ClearSpendingError(f"Ошибка парсинга: {exc}") from exc
        if not cards:
            break
        all_cards.extend(cards)
        if len(all_cards) >= limit:
            break
        if len(cards) < _PAGE_SIZE:
            break

    all_cards = all_cards[:limit]
    result = {
        "inn": inn,
        "role": role,
        "total_in_registry": total or len(all_cards),
        "contracts": all_cards,
    }
    cache.set(cache_key, result, ttl=CACHE_TTL)
    return result


def aggregate_contracts(payload: dict) -> dict:
    contracts = payload.get("contracts", []) or []
    role = payload.get("role", "supplier")
    if not contracts:
        return {
            "total_count": 0,
            "total_in_registry": payload.get("total_in_registry", 0),
            "total_sum": 0.0,
            "avg_sum": 0.0,
            "by_year": {},
            "by_status": {},
            "top_customers": [],
            "recent": [],
        }

    total_sum = 0.0
    by_year: dict[str, dict] = {}
    by_status: dict[str, int] = {}
    customers: dict[str, dict] = {}

    for c in contracts:
        price = float(c.get("price") or 0)
        total_sum += price

        date = c.get("sign_date") or ""
        m_date = _RE_DATE.search(date)
        year = m_date.group(1)[-4:] if m_date else "—"
        ystat = by_year.setdefault(year, {"count": 0, "sum": 0.0})
        ystat["count"] += 1
        ystat["sum"] += price

        status = c.get("status") or "—"
        by_status[status] = by_status.get(status, 0) + 1

        if role == "supplier":
            cust = c.get("customer") or "—"
            row = customers.setdefault(cust, {"name": cust, "count": 0, "sum": 0.0})
            row["count"] += 1
            row["sum"] += price

    avg_sum = total_sum / len(contracts) if contracts else 0.0
    top_customers = sorted(
        customers.values(), key=lambda r: r["sum"], reverse=True
    )[:5]

    def _date_key(c: dict) -> tuple[int, int, int]:
        d = c.get("sign_date") or ""
        m = re.match(r"(\d{2})\.(\d{2})\.(\d{4})", d)
        if not m:
            return (0, 0, 0)
        return (int(m.group(3)), int(m.group(2)), int(m.group(1)))

    recent = sorted(contracts, key=_date_key, reverse=True)[:5]

    return {
        "total_count": len(contracts),
        "total_in_registry": payload.get("total_in_registry", len(contracts)),
        "total_sum": round(total_sum, 2),
        "avg_sum": round(avg_sum, 2),
        "by_year": dict(sorted(by_year.items())),
        "by_status": by_status,
        "top_customers": top_customers,
        "recent": recent,
    }
