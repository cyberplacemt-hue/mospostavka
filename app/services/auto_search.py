"""Автопоиск тендеров на zakupki.gov.ru по сохранённым ключевым словам."""
from __future__ import annotations

import logging
from datetime import datetime

import httpx

from app.services import db

log = logging.getLogger(__name__)
ZAKUPKI_URL = "https://zakupki.gov.ru/epz/order/extendedsearch/results.html"


def _search_zakupki_html(query: str, per_page: int = 10) -> list[dict]:
    """Поиск тендеров через HTML zakupki.gov.ru."""
    results = []
    try:
        from bs4 import BeautifulSoup
        params = {
            "searchString": query,
            "morphology": "on",
            "pageNumber": 1,
            "sortDirection": "false",
            "recordsPerPage": f"_{per_page}",
            "showLotsInfoHidden": "false",
        }
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "ru-RU,ru;q=0.9",
        }
        r = httpx.get(ZAKUPKI_URL, params=params, headers=headers, timeout=30, follow_redirects=True)
        if r.status_code != 200:
            log.debug("zakupki returned %s", r.status_code)
            return results

        soup = BeautifulSoup(r.text, "lxml")

        # Новый layout zakupki (2024+)
        cards = soup.select(".search-registry-entry-block") or soup.select(".registry-entry__header")
        if not cards:
            # Fallback: ищем любые блоки с номерами извещений
            cards = soup.select("[class*='registry-entry']")

        for card in cards[:per_page]:
            try:
                # Номер извещения
                num_el = card.select_one(".registry-entry__header-mid__number") \
                         or card.select_one("a[href*='/epz/order/notice/']") \
                         or card.find("a", href=lambda x: x and "notice" in x)
                reg_num = ""
                if num_el:
                    href = num_el.get("href", "")
                    if href:
                        parts = href.split("/")
                        reg_num = parts[-1] if parts[-1] else parts[-2] if len(parts) > 1 else ""
                    else:
                        reg_num = num_el.get_text(strip=True)

                if not reg_num or not reg_num.isdigit():
                    continue

                # Название
                title_el = card.select_one(".registry-entry__header-mid__title") \
                           or card.select_one(".registry-entry__body-title") \
                           or card.select_one("[class*='title']")
                title = title_el.get_text(strip=True) if title_el else "Без названия"

                # Заказчик
                customer_el = card.select_one(".registry-entry__body-href") \
                            or card.select_one("[class*='customer']")
                customer = customer_el.get_text(strip=True) if customer_el else ""

                # НМЦК
                price_el = card.select_one(".price-block__value") \
                           or card.select_one("[class*='price']")
                price_text = price_el.get_text(strip=True) if price_el else ""
                nmck = 0.0
                if price_text:
                    import re
                    price_clean = re.sub(r"[^\d,]", "", price_text.replace(" ", "").replace("\xa0", ""))
                    price_clean = price_clean.replace(",", ".")
                    try:
                        nmck = float(price_clean)
                    except ValueError:
                        pass

                # Дедлайн (если есть)
                deadline_el = card.select_one(".registry-entry__body-date") \
                              or card.select_one("[class*='deadline']") \
                              or card.select_one("[class*='date']")
                deadline = deadline_el.get_text(strip=True) if deadline_el else ""

                results.append({
                    "reg_number": reg_num,
                    "title": title,
                    "customer_name": customer,
                    "nmck": nmck,
                    "deadline_date": deadline,
                })
            except Exception as inner:
                log.debug("Parse card failed: %s", inner)
                continue
    except Exception as exc:
        log.warning("HTML search failed for '%s': %s", query, exc)
    return results


def auto_search() -> list[dict]:
    """Запускает авто-поиск по всем активным ключевым словам из БД."""
    queries = db.list_search_queries(active_only=True)
    if not queries:
        log.info("Auto-search: no active queries")
        return []

    all_new: list[dict] = []
    existing_regs = {t["reg_number"] for t in db.list_tenders()}

    for q in queries:
        query_text = q["query"].strip()
        if not query_text:
            continue

        log.info("Auto-search: query '%s'", query_text)
        found = _search_zakupki_html(query_text)
        new_for_query = 0

        for item in found:
            if item["reg_number"] not in existing_regs:
                db.save_tender(item)
                all_new.append(item)
                existing_regs.add(item["reg_number"])
                new_for_query += 1

        db.update_search_query_stats(q["id"], new_for_query)
        log.info("Auto-search: query '%s' found %d new", query_text, new_for_query)

    if all_new:
        log.info("Auto-search total new tenders: %d", len(all_new))
    return all_new
