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
from app.services.text_utils import _parse_money



BASE_URL = "https://zakupki.gov.ru/epz/order/extendedsearch/results.html"

TIMEOUT = 15.0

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



_PAGE_SIZE = 20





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





_RE_NUMBER = re.compile(r"regNumber=(\d{9,25})")

_RE_PRICE = re.compile(r"([\d\s\u00a0]+(?:[.,]\d+)?)\s*(?:&nbsp;)?\s*(?:&#8381;|₽|руб)", re.IGNORECASE)
_RE_DATE = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})")



def _clean_text(chunk: str) -> str:

    s = re.sub(r"<[^>]+>", " ", chunk)

    s = s.replace("&nbsp;", " ").replace("&#8381;", "₽")

    s = re.sub(r"&[a-z]+;", " ", s)

    s = re.sub(r"\s+", " ", s)

    return s.strip()





def _parse_card_bs(entry: BeautifulSoup) -> dict | None:

    link = entry.find("a", href=re.compile(r"regNumber=(\d{9,25})"))
    if not link:
        return None
    m = re.search(r"regNumber=(\d{9,25})", link.get("href", ""))
    if not m:
        return None
    reg_number = m.group(1)

    from app.services.text_utils import _clean, _parse_money

    title = ""
    for block in entry.find_all("div", class_="registry-entry__body-block"):
        t = block.find("div", class_="registry-entry__body-title")
        if t and "Объект закупки" in t.get_text():
            v = block.find("div", class_="registry-entry__body-value")
            if v:
                title = _clean(v.get_text())
    if not title:
        body_val = entry.find("div", class_="registry-entry__body-value")
        if body_val:
            title = _clean(body_val.get_text())

    customer = ""
    for block in entry.find_all("div", class_="registry-entry__body-block"):
        t = block.find("div", class_="registry-entry__body-title")
        if t and ("Организация" in t.get_text() or "Заказчик" in t.get_text()):
            href_el = block.find("div", class_="registry-entry__body-href")
            if href_el:
                customer = _clean(href_el.get_text())
            else:
                v = block.find("div", class_="registry-entry__body-value")
                if v:
                    customer = _clean(v.get_text())
    if not customer:
        body_href = entry.find("div", class_="registry-entry__body-href")
        if body_href:
            customer = _clean(body_href.get_text())

    status = ""
    mid_title = entry.find("div", class_="registry-entry__header-mid__title")
    if mid_title:
        status = _clean(mid_title.get_text())

    price = 0.0
    price_val = entry.find("div", class_="price-block__value")
    if price_val:
        price = _parse_money(price_val.get_text())

    date_published = ""
    deadline = ""
    for title_el in entry.find_all("div", class_="data-block__title"):
        txt = title_el.get_text(strip=True)
        value_el = title_el.find_next_sibling("div", class_="data-block__value")
        val = _clean(value_el.get_text()) if value_el else ""
        if "Размещено" in txt and not date_published:
            date_published = val
        elif "Окончание" in txt and not deadline:
            deadline = val

    notice_type = ""
    m2 = re.search(r"/notice/(\w+)/view/", link.get("href", ""))
    if m2:
        notice_type = m2.group(1)

    url = (
        f"https://zakupki.gov.ru/epz/order/notice/{notice_type}/view/common-info.html?regNumber={reg_number}"
        if notice_type else ""
    )

    law = ""
    top_title = entry.find("div", class_="registry-entry__header-top__title")
    if top_title:
        law = _clean(top_title.get_text())

    return {
        "reg_number": reg_number,
        "customer": customer or "—",
        "subject": title or "—",
        "price": price,
        "sign_date": date_published,
        "status": status,
        "deadline": deadline,
        "law": law,
        "url": url or f"https://zakupki.gov.ru/epz/order/notice/view/common-info.html?regNumber={reg_number}",
    }





def _parse_total(html: str) -> int:

    csv_m = re.search(r"downloadCsv\([^,]*,\s*'(\d+)'", html)
    if not csv_m:
        csv_m = re.search(r'downloadCsv\([^,]*,\s*"(\d+)"', html)
    if not csv_m:
        csv_m = re.search(r"downloadCsv\([^,]*,\s*(\d+)", html)
    if csv_m:
        try:
            return int(csv_m.group(1))
        except (ValueError, TypeError):
            pass

    soup = BeautifulSoup(html, "lxml")
    el = soup.find(attrs={"data-count": True})
    if el:
        try:
            return int(el["data-count"])
        except (ValueError, TypeError):
            pass

    pages_ul = soup.find("ul", class_="pages")
    if pages_ul:
        lis = pages_ul.find_all("li")
        if lis:
            try:
                return int(lis[-1].get_text(strip=True)) * 50
            except ValueError:
                pass

    m = re.search(r"Найдено\s*[:\-]?\s*<[^>]+>\s*([\d\s\u00a0]+)", html)
    if m:
        return int(re.sub(r"\D", "", m.group(1)) or "0")

    return 0





def _parse_cards(html: str) -> list[dict]:

    soup = BeautifulSoup(html, "lxml")

    entries = soup.find_all("div", class_="search-registry-entry-block")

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

    inn: str, role: str = "supplier", limit: int = 20, max_pages: int = 1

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

        "sortBy": "PUBLISH_DATE",

        "sortDirection": "false",

        "recordsPerPage": f"_{_PAGE_SIZE}",

        "searchString": inn,

    }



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

        if not cards and page == 1:
            cards = _parse_cards(html)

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

