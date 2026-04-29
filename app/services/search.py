"""Поиск закупок по ключевым словам через zakupki.gov.ru."""
from __future__ import annotations

import asyncio
import html as html_module
import logging
import re
from typing import Any

import httpx
from bs4 import BeautifulSoup, Tag

from app.services import cache

log = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
FAST_TIMEOUT = httpx.Timeout(12.0, connect=5.0)
PORTAL = "https://zakupki.gov.ru"
CACHE_TTL = 300.0

SEARCH_URL = f"{PORTAL}/epz/order/extendedsearch/results.html"


def _clean(text: str) -> str:
    no_tags = re.sub(r"<[^>]+>", " ", text)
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


def _body_value_after_title(card: Tag, title_text: str) -> str:
    for block in card.find_all("div", class_="registry-entry__body-block"):
        title_el = block.find("div", class_="registry-entry__body-title")
        if title_el and title_text in title_el.get_text():
            value_el = block.find("div", class_="registry-entry__body-value")
            if value_el:
                return _clean(value_el.get_text())
            href_el = block.find("div", class_="registry-entry__body-href")
            if href_el:
                return _clean(href_el.get_text())
    return ""


def _data_value_after_title(card: Tag, title_text: str) -> str:
    for block in card.find_all("div", class_="data-block"):
        title_el = block.find("div", class_="data-block__title")
        if title_el and title_text in title_el.get_text():
            value_el = block.find("div", class_="data-block__value")
            if value_el:
                return _clean(value_el.get_text())
    return ""


async def _search_one_fz(client: httpx.AsyncClient, fz_key: str, fz_label: str, query: str) -> list[dict]:
    params = {
        "searchString": query,
        "morphology": "on",
        fz_key: "on",
        "pageNumber": "1",
        "sort": "false",
        "recordsPerPage": "_50",
    }
    try:
        resp = await client.get(SEARCH_URL, params=params)
        if resp.status_code != 200:
            return []
        soup = BeautifulSoup(resp.text, "lxml")
        top_cards = soup.find_all(
            "div",
            class_=lambda c: c is not None
            and "registry-entry" in c
            and "__" not in c,
        )
        results = []
        for card in top_cards:
            try:
                row = _parse_search_card(card, fz_label)
                if row:
                    results.append(row)
            except Exception as exc:
                log.debug("parse card error: %s", exc)
                continue
        return results
    except Exception as exc:
        log.debug("search zakupki %s: %s", fz_label, exc)
        return []


async def search_by_keyword(
    query: str, limit: int = 20
) -> dict:
    query = query.strip()
    if not query or len(query) < 2:
        return {"query": query, "total": 0, "results": []}

    cache_key = f"search:{query}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    headers = {"User-Agent": USER_AGENT, "Accept": "text/html"}

    async with httpx.AsyncClient(
        timeout=FAST_TIMEOUT, headers=headers, follow_redirects=True
    ) as client:
        fz_tasks = [
            asyncio.create_task(_search_one_fz(client, "fz44", "44-ФЗ", query)),
            asyncio.create_task(_search_one_fz(client, "fz223", "223-ФЗ", query)),
        ]
        fz_results = await asyncio.gather(*fz_tasks, return_exceptions=True)

    all_results: list[dict] = []
    for r in fz_results:
        if isinstance(r, list):
            all_results.extend(r)

    seen = set()
    unique = []
    for r in all_results:
        if r["reg_number"] not in seen:
            seen.add(r["reg_number"])
            unique.append(r)

    result = {"query": query, "total": len(unique), "results": unique[:limit]}
    cache.set(cache_key, result, ttl=CACHE_TTL)
    return result


def _parse_search_card(card: Tag, law: str) -> dict | None:
    link = card.find("a", href=re.compile(r"regNumber=(\d{9,25})"))
    if not link:
        return None
    m = re.search(r"regNumber=(\d{9,25})", link.get("href", ""))
    if not m:
        return None
    reg_number = m.group(1)

    notice_type = ""
    m2 = re.search(r"/notice/(\w+)/view/", link.get("href", ""))
    if m2:
        notice_type = m2.group(1)

    title = _body_value_after_title(card, "Объект закупки")
    if not title:
        body_val = card.find("div", class_="registry-entry__body-value")
        if body_val:
            title = _clean(body_val.get_text())

    customer = _body_value_after_title(card, "Организация")
    if not customer:
        body_href = card.find("div", class_="registry-entry__body-href")
        if body_href:
            customer = _clean(body_href.get_text())

    price = 0.0
    price_val = card.find("div", class_="price-block__value")
    if price_val:
        price = _parse_money(price_val.get_text())

    law_type = ""
    top_title = card.find("div", class_="registry-entry__header-top__title")
    if top_title:
        law_type = _clean(top_title.get_text())

    status = ""
    mid_title = card.find("div", class_="registry-entry__header-mid__title")
    if mid_title:
        status = _clean(mid_title.get_text())

    date_published = _data_value_after_title(card, "Размещено")
    deadline = _data_value_after_title(card, "Окончание подачи заявок")

    url = (
        f"{PORTAL}/epz/order/notice/{notice_type}/view/common-info.html?regNumber={reg_number}"
        if notice_type
        else ""
    )

    return {
        "reg_number": reg_number,
        "title": title or "—",
        "price": price,
        "customer": customer or "—",
        "date": date_published,
        "deadline": deadline,
        "status": status,
        "law": law_type or law,
        "url": url,
    }
