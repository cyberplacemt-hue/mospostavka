"""Поиск закупок по ключевым словам через ЕИС SOAP API (приоритет) и zakupki.gov.ru (фоллбэк).

Результаты по умолчанию:
- сортируются по дате публикации (новые первыми);
- просроченные / завершённые / отменённые скрываются;
- период — 14 дней.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

import httpx
from bs4 import BeautifulSoup, Tag

from app.services import cache
from app.services.text_utils import _clean, _parse_money

log = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
FAST_TIMEOUT = httpx.Timeout(12.0, connect=5.0)
PORTAL = "https://zakupki.gov.ru"
CACHE_TTL = 300.0

_MSK = timezone(timedelta(hours=3))

SEARCH_URL = f"{PORTAL}/epz/order/extendedsearch/results.html"

REGIONS = {
    "": "Все регионы",
    "77": "г. Москва",
    "50": "Московская обл.",
    "78": "г. Санкт-Петербург",
    "47": "Ленинградская обл.",
    "92": "г. Севастополь",
    "91": "Республика Крым",
    "01": "Республика Адыгея",
    "02": "Республика Башкортостан",
    "03": "Республика Бурятия",
    "04": "Республика Алтай",
    "05": "Республика Дагестан",
    "06": "Республика Ингушетия",
    "07": "Кабардино-Балкарская Республика",
    "08": "Республика Калмыкия",
    "09": "Карачаево-Черкесская Республика",
    "10": "Республика Карелия",
    "11": "Республика Коми",
    "12": "Республика Марий Эл",
    "13": "Республика Мордовия",
    "14": "Республика Саха (Якутия)",
    "15": "Республика Северная Осетия — Алания",
    "16": "Республика Татарстан",
    "17": "Республика Тыва",
    "18": "Удмуртская Республика",
    "19": "Республика Хакасия",
    "20": "Чеченская Республика",
    "21": "Чувашская Республика",
    "22": "Алтайский край",
    "23": "Краснодарский край",
    "24": "Красноярский край",
    "25": "Приморский край",
    "26": "Ставропольский край",
    "27": "Хабаровский край",
    "28": "Амурская обл.",
    "29": "Архангельская обл.",
    "30": "Астраханская обл.",
    "31": "Белгородская обл.",
    "32": "Брянская обл.",
    "33": "Владимирская обл.",
    "34": "Волгоградская обл.",
    "35": "Вологодская обл.",
    "36": "Воронежская обл.",
    "37": "Ивановская обл.",
    "38": "Иркутская обл.",
    "39": "Калининградская обл.",
    "40": "Калужская обл.",
    "41": "Камчатский край",
    "42": "Кемеровская обл.",
    "43": "Кировская обл.",
    "44": "Костромская обл.",
    "45": "Курганская обл.",
    "46": "Курская обл.",
    "48": "Липецкая обл.",
    "49": "Магаданская обл.",
    "51": "Мурманская обл.",
    "52": "Нижегородская обл.",
    "53": "Новгородская обл.",
    "54": "Новосибирская обл.",
    "55": "Омская обл.",
    "56": "Оренбургская обл.",
    "57": "Орловская обл.",
    "58": "Пензенская обл.",
    "59": "Пермский край",
    "60": "Псковская обл.",
    "61": "Ростовская обл.",
    "62": "Рязанская обл.",
    "63": "Самарская обл.",
    "64": "Саратовская обл.",
    "65": "Сахалинская обл.",
    "66": "Свердловская обл.",
    "67": "Смоленская обл.",
    "68": "Тамбовская обл.",
    "69": "Тверская обл.",
    "70": "Томская обл.",
    "71": "Тульская обл.",
    "72": "Тюменская обл.",
    "73": "Ульяновская обл.",
    "74": "Челябинская обл.",
    "75": "Забайкальский край",
    "76": "Ярославская обл.",
    "79": "Еврейская автономная обл.",
    "83": "Ненецкий АО",
    "86": "Ханты-Мансийский АО — Югра",
    "87": "Чукотский АО",
    "89": "Ямало-Ненецкий АО",
    "99": "г. Байконур",
}

_REGION_OKTMO = {
    "77": "45900000", "78": "40300000", "50": "46000000", "47": "41000000",
    "92": "67300000", "91": "35000000", "01": "79000000", "02": "80000000",
    "03": "81000000", "04": "84000000", "05": "82000000", "06": "26000000",
    "07": "83000000", "08": "85000000", "09": "91000000", "10": "86000000",
    "11": "87000000", "12": "88000000", "13": "89000000", "14": "98000000",
    "15": "90000000", "16": "92000000", "17": "93000000", "18": "94000000",
    "19": "95000000", "20": "96000000", "21": "97000000", "22": "01000000",
    "23": "03000000", "24": "04000000", "25": "05000000", "26": "07000000",
    "27": "08000000", "28": "10000000", "29": "11000000", "30": "12000000",
    "31": "14000000", "32": "15000000", "33": "17000000", "34": "18000000",
    "35": "19000000", "36": "20000000", "37": "24000000", "38": "25000000",
    "39": "27000000", "40": "29000000", "41": "30000000", "42": "32000000",
    "43": "33000000", "44": "34000000", "45": "37000000", "46": "38000000",
    "48": "42000000", "49": "44000000", "51": "47000000",
    "52": "22000000", "53": "49000000", "54": "50000000", "55": "52000000",
    "56": "53000000", "57": "54000000", "58": "56000000", "59": "57000000",
    "60": "58000000", "61": "60000000", "62": "61000000", "63": "36000000",
    "64": "63000000", "65": "64000000", "66": "65000000", "67": "66000000",
    "68": "68000000", "69": "28000000", "70": "69000000", "71": "71000000",
    "72": "73000000", "73": "75000000", "74": "76000000",
    "75": "78000000", "79": "99000000", "83": "11800000", "86": "77000000",
    "87": "67000000", "89": "71000000", "99": "55000000",
}

PERIOD_OPTIONS = {
    "1": "Сегодня",
    "3": "3 дня",
    "7": "7 дней",
    "14": "14 дней",
    "30": "30 дней",
    "0": "Все",
}

SORT_OPTIONS = {
    "newest": "Сначала новые",
    "deadline": "По дедлайну",
    "price_desc": "Сначала дорогие",
    "relevance": "По релевантности",
}

OKPD2_GROUPS = {
    "": "Все ОКПД2",
    "21": "21 — Лекарства",
    "32": "32 — Медизделия",
    "32.50": "32.50 — Мединструменты",
    "32.50.1": "32.50.1 — Инструменты хирургические",
    "32.50.2": "32.50.2 — Приборы медэлектронные",
    "32.50.5": "32.50.5 — Оборудование медико-техническое",
    "31": "31 — Электрооборудование",
    "26": "26 — Компьютеры/электроника",
    "36": "36 — Мебель",
    "44": "44 — Строительство",
    "45": "45 — Торговля/ремонт авто",
    "33": "33 — Медтехника (ремонт)",
    "35": "35 — Снабжение",
    "37": "37 — Водоснабжение",
    "38": "38 — Сбор отходов",
    "39": "39 — Услуги по очистке",
    "41": "41 — Водный транспорт",
    "42": "42 — Инженерные сети",
    "43": "43 — Проектные работы",
    "46": "46 — Оптовая торговля",
    "47": "47 — Розничная торговля",
    "49": "49 — Сухопутный транспорт",
    "50": "50 — Водный транспорт (услуги)",
    "51": "51 — Воздушный транспорт",
    "52": "52 — Складирование",
    "53": "53 — Почта/курьер",
    "55": "55 — Гостиницы",
    "56": "56 — Общепит",
    "58": "58 — Издательская деятельность",
    "59": "59 — Кино/видео",
    "60": "60 — Программирование/IT",
    "61": "61 — Телекоммуникации",
    "62": "62 — Консалтинг",
    "63": "63 — IT-услуги",
    "64": "64 — Финансы",
    "66": "66 — Страхование",
    "68": "68 — Недвижимость",
    "69": "69 — Юридические услуги",
    "70": "70 — Научные исследования",
    "71": "71 — Инжиниринг",
    "72": "72 — IT-консалтинг",
    "73": "73 — Реклама",
    "74": "74 — Прочие услуги бизнеса",
    "75": "75 — Госуслуги",
    "77": "77 — Аренда",
    "78": "78 — Туризм",
    "79": "79 — Путешествия",
    "80": "80 — Образование",
    "81": "81 — Культура",
    "82": "82 — Спорт",
    "84": "84 — Госслужба",
    "85": "85 — Здравоохранение",
    "86": "86 — Соцобеспечение",
    "87": "87 — Услуги по уходу",
    "88": "88 — Соцобслуживание без проживания",
    "90": "90 — Культура",
    "91": "91 — Деятельность общественных организаций",
    "92": "92 — Азартные игры",
    "93": "93 — Спорт/развлечения",
    "94": "94 — Деятельность организаций",
    "95": "95 — Ремонт компьютеров/бытовой техники",
    "96": "96 — Персональные услуги",
    "97": "97 — Домашний персонал",
    "98": "98 — Неклассифицированные услуги",
    "99": "99 — Экстерриториальные организации",
}

_DEFAULT_SETTINGS = {
    "period_days": "14",
    "sort_by": "newest",
    "hide_stale": True,
    "hide_expired": True,
    "region_code": "",
    "okpd2": "",
}


def _settings_path() -> Path:
    from app.services.paths import app_dir
    return app_dir() / "search_settings.json"


def load_search_settings() -> dict:
    p = _settings_path()
    if p.exists():
        try:
            with open(p, encoding="utf-8") as f:
                saved = json.load(f)
            merged = dict(_DEFAULT_SETTINGS)
            merged.update(saved)
            return merged
        except (json.JSONDecodeError, OSError):
            pass
    return dict(_DEFAULT_SETTINGS)


def save_search_settings(settings: dict) -> None:
    p = _settings_path()
    try:
        with open(p, "w", encoding="utf-8") as f:
            json.dump(settings, f, ensure_ascii=False, indent=2)
    except OSError as exc:
        log.warning("Cannot save search settings: %s", exc)


_STALE_STATUSES = {
    "определение поставщика завершено",
    "закупка завершена",
    "закупка отменена",
    "отменено",
    "не состоялась",
    "процедура отменена",
    "определение подрядчика завершено",
    "определение исполнителя завершено",
}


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
    for title_el in card.find_all("div", class_="data-block__title"):
        if title_text in title_el.get_text():
            value_el = title_el.find_next_sibling("div", class_="data-block__value")
            if value_el:
                return _clean(value_el.get_text())
    return ""


def _extract_total_count(soup: BeautifulSoup) -> int:
    csv_btn = soup.find("a", onclick=re.compile(r"downloadCsv"))
    if csv_btn:
        m = re.search(r"downloadCsv\([^,]*,\s*(\d+)", csv_btn.get("onclick", ""))
        if m:
            return int(m.group(1))
    pages_ul = soup.find("ul", class_="pages")
    if pages_ul:
        lis = pages_ul.find_all("li")
        if lis:
            try:
                return int(lis[-1].get_text(strip=True)) * 50
            except ValueError:
                pass
    return 0


def _parse_russian_date(s: str) -> datetime | None:
    if not s:
        return None
    for fmt in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y",
                "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%d"):
        try:
            raw = s[:26] if "T" in s[:10] else s.rstrip()
            return datetime.strptime(raw, fmt).replace(tzinfo=_MSK)
        except (ValueError, IndexError):
            continue
    return None


def _fz_status_label(status: str) -> str:
    s = status.lower().strip()
    if any(kw in s for kw in ("подача заявок", "приём заявок", "прием заявок")):
        return "active"
    if s in _STALE_STATUSES:
        return "stale"
    if any(kw in s for kw in ("рассмотрение", "аукцион", "итоги", "подведение")):
        return "in_progress"
    if s:
        return "other"
    return ""


def _apply_filters(
    items: list[dict],
    *,
    period_days: int = 14,
    hide_stale: bool = True,
    hide_expired: bool = True,
    sort_by: str = "newest",
    query: str = "",
) -> tuple[list[dict], list[dict]]:
    now = datetime.now(tz=_MSK)
    cutoff = now - timedelta(days=period_days) if period_days > 0 else None

    fresh: list[dict] = []
    archive: list[dict] = []

    for item in items:
        status_label = _fz_status_label(item.get("status", ""))
        item["_status_label"] = status_label

        pub_dt = _parse_russian_date(item.get("date", ""))
        deadline_dt = _parse_russian_date(item.get("deadline", ""))

        is_stale = status_label == "stale"
        is_expired = deadline_dt is not None and deadline_dt < now
        is_old = cutoff is not None and pub_dt is not None and pub_dt < cutoff

        if is_stale and hide_stale:
            archive.append(item)
            continue
        if is_expired and hide_expired:
            archive.append(item)
            continue
        if is_old:
            archive.append(item)
            continue

        fresh.append(item)

    def _sort_key(item: dict) -> tuple:
        pub_dt = _parse_russian_date(item.get("date", ""))
        deadline_dt = _parse_russian_date(item.get("deadline", ""))
        price = item.get("price", 0)
        q_lower = query.lower()
        title_match = q_lower in (item.get("title", "") or "").lower()
        cust_match = q_lower in (item.get("customer", "") or "").lower()

        if sort_by == "newest":
            return (-(pub_dt or datetime.min.replace(tzinfo=_MSK)).timestamp(),)
        elif sort_by == "deadline":
            dl = deadline_dt or datetime.max.replace(tzinfo=_MSK)
            return (dl.timestamp(),)
        elif sort_by == "price_desc":
            return (-price,)
        elif sort_by == "relevance":
            return (-int(title_match), -int(cust_match),
                    -(pub_dt or datetime.min.replace(tzinfo=_MSK)).timestamp())
        return (-(pub_dt or datetime.min.replace(tzinfo=_MSK)).timestamp(),)

    fresh.sort(key=_sort_key)
    archive.sort(key=_sort_key)
    return fresh, archive


async def _search_one_fz(
    client: httpx.AsyncClient,
    fz_key: str,
    fz_label: str,
    query: str,
    page: int = 1,
    price_from: float = 0,
    price_to: float = 0,
    region_code: str = "",
) -> tuple[list[dict], int, str]:
    params = {
        "searchString": query,
        "morphology": "on",
        fz_key: "on",
        "pageNumber": str(page),
        "sort": "false",
        "recordsPerPage": "_50",
    }
    if price_from > 0:
        params["priceFromGeneral"] = str(int(price_from))
    if price_to > 0:
        params["priceToGeneral"] = str(int(price_to))
    if region_code:
        oktmo = _REGION_OKTMO.get(region_code)
        if oktmo:
            params["oktmoIds"] = oktmo
            params["oktmoIdsWithNested"] = "on"

    try:
        resp = await client.get(SEARCH_URL, params=params)
        if resp.status_code != 200:
            log.warning("zakupki.gov.ru returned %d for %s search", resp.status_code, fz_label)
            return [], 0, "site_error"
        soup = BeautifulSoup(resp.text, "lxml")
        total = _extract_total_count(soup)

        top_cards = soup.find_all(
            "div", class_="search-registry-entry-block"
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
        return results, total, ""
    except httpx.ConnectError as exc:
        log.warning("zakupki.gov.ru connect error (%s): %s", fz_label, exc)
        return [], 0, "no_connection"
    except httpx.TimeoutException as exc:
        log.warning("zakupki.gov.ru timeout (%s): %s", fz_label, exc)
        return [], 0, "timeout"
    except Exception as exc:
        log.warning("zakupki.gov.ru %s error: %s", fz_label, exc)
        return [], 0, "unknown"


async def search_by_keyword(
    query: str,
    *,
    page: int = 1,
    price_from: float = 0,
    price_to: float = 0,
    region_code: str = "",
    period_days: int = 14,
    hide_stale: bool = True,
    hide_expired: bool = True,
    sort_by: str = "newest",
    okpd2: str = "",
) -> dict:
    query = query.strip()
    if not query or len(query) < 2:
        return {"query": query, "total": 0, "results": [], "page": page,
                "has_more": False, "error": "", "error_category": "",
                "fresh_count": 0, "archive_count": 0, "period_days": period_days}

    cache_key = (f"search:{query}:p{page}:pf{price_from}:pt{price_to}"
                 f":r{region_code}:pd{period_days}:hs{hide_stale}:he{hide_expired}:s{sort_by}:o{okpd2}")
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    eis_error = ""
    try:
        from app.services import eis_api, stunnel_manager
        eis_token = eis_api.get_eis_token()
        use_eis = eis_token and stunnel_manager.is_running()
    except Exception:
        use_eis = False
    if use_eis:
        try:
            eis_result = await eis_api.search_by_region(region_code or "77", search_date="", page=page)
        except Exception as exc:
            eis_result = {"results": [], "error": str(exc)}
            log.warning("EIS API exception: %s", exc)
        eis_error = eis_result.get("error", "")
        eis_items = eis_result.get("results", [])
        if eis_items:
            q_lower = query.lower()
            filtered = [r for r in eis_items
                        if q_lower in (r.get("title", "") or "").lower()
                        or q_lower in (r.get("customer", "") or "").lower()]
            if not filtered and eis_items:
                filtered = eis_items
            if price_from > 0:
                filtered = [r for r in filtered if r.get("price", 0) >= price_from]
            if price_to > 0:
                filtered = [r for r in filtered if r.get("price", 0) <= price_to]
            if okpd2:
                okpd2_lower = okpd2.lower()
                filtered = [r for r in filtered
                            if okpd2_lower in (r.get("okpd2", "") or "").lower()
                            or any(okpd2_lower in (c or "").lower() for c in (r.get("okpd2_codes", []) or []))]
            fresh, archive = _apply_filters(
                filtered, period_days=period_days, hide_stale=hide_stale,
                hide_expired=hide_expired, sort_by=sort_by, query=query,
            )
            total = eis_result.get("total", len(fresh))
            has_more = eis_result.get("has_more", False)
            result = {
                "query": query,
                "total": total,
                "results": fresh,
                "page": page,
                "has_more": has_more,
                "price_from": price_from,
                "price_to": price_to,
                "region_code": region_code,
                "error": "",
                "error_category": "",
                "source": "eis",
                "fresh_count": len(fresh),
                "archive_count": len(archive),
                "period_days": period_days,
                "okpd2": okpd2,
            }
            cache.set(cache_key, result, ttl=CACHE_TTL)
            return result
        if eis_error:
            log.warning("EIS API failed (%s), falling back to scraping", eis_error)

    _errors: list[str] = []
    _error_categories: set[str] = set()

    headers = {"User-Agent": USER_AGENT, "Accept": "text/html"}
    async with httpx.AsyncClient(
        timeout=FAST_TIMEOUT, headers=headers, follow_redirects=True
    ) as client:
        fz44_task = asyncio.create_task(
            _search_one_fz(client, "fz44", "44-ФЗ", query, page, price_from, price_to, region_code)
        )
        fz223_task = asyncio.create_task(
            _search_one_fz(client, "fz223", "223-ФЗ", query, page, price_from, price_to, region_code)
        )
        fz44_results, fz44_total, fz44_err = await fz44_task
        fz223_results, fz223_total, fz223_err = await fz223_task
        if fz44_err:
            _error_categories.add(fz44_err)
        if fz223_err:
            _error_categories.add(fz223_err)

    all_results: list[dict] = []
    for r in [fz44_results, fz223_results]:
        if isinstance(r, list):
            all_results.extend(r)

    seen = set()
    unique = []
    for r in all_results:
        if r["reg_number"] not in seen:
            seen.add(r["reg_number"])
            unique.append(r)

    fresh, archive = _apply_filters(
        unique, period_days=period_days, hide_stale=hide_stale,
        hide_expired=hide_expired, sort_by=sort_by, query=query,
    )

    if okpd2:
        okpd2_lower = okpd2.lower()
        raw_label = OKPD2_GROUPS.get(okpd2, okpd2)
        keyword = raw_label.split("—", 1)[-1].strip().lower() if "—" in raw_label else raw_label.lower()
        word_stems = []
        for w in keyword.replace("/", " ").split():
            w = w.strip(".,:;-")
            if len(w) > 4:
                word_stems.append(w[:-2])
            elif w:
                word_stems.append(w)
        fresh = [r for r in fresh
                 if okpd2_lower in (r.get("okpd2", "") or "").lower()
                 or any(okpd2_lower in (c or "").lower() for c in (r.get("okpd2_codes", []) or []))
                 or any(s in (r.get("title", "") or "").lower() for s in word_stems)]
        archive = [r for r in archive
                   if okpd2_lower in (r.get("okpd2", "") or "").lower()
                   or any(okpd2_lower in (c or "").lower() for c in (r.get("okpd2_codes", []) or []))
                   or any(s in (r.get("title", "") or "").lower() for s in word_stems)]

    raw_total = max(fz44_total, fz223_total)
    if raw_total == 0:
        raw_total = len(unique)
    total = len(fresh)
    pages_available = (raw_total + 49) // 50
    has_more = page < pages_available

    error_msg = ""
    error_category = ""
    has_any_error = bool(_error_categories) or bool(eis_error)
    if not unique and has_any_error:
        if _error_categories & {"no_connection"}:
            error_msg = "Нет подключения к zakupki.gov.ru. Проверьте интернет или попробуйте позже."
            error_category = "no_connection"
        elif _error_categories & {"timeout"}:
            error_msg = "Сервер zakupki.gov.ru не отвечает (превышено время ожидания). Попробуйте позже."
            error_category = "timeout"
        elif _error_categories & {"site_error"}:
            error_msg = "Сайт zakupki.gov.ru временно недоступен (ошибка сервера). Попробуйте позже."
            error_category = "site_error"
        elif eis_error and not _error_categories:
            if "токен" in eis_error.lower() or "отклонён" in eis_error.lower() or "401" in eis_error or "403" in eis_error:
                error_msg = "Токен ЕИС не принят — проверьте токен в Настройках."
                error_category = "eis_token"
            elif "stunnel" in eis_error.lower() or "ГОСТ" in eis_error or "прокси" in eis_error.lower():
                error_msg = "ГОСТ-TLS прокси не запущен. Откройте Настройки → раздел ЕИС."
                error_category = "eis_gost"
            elif "соединение" in eis_error.lower() or "недоступ" in eis_error.lower():
                error_msg = "ЕИС API недоступен. Проверьте КриптоПро CSP и stunnel-msspi в Настройках."
                error_category = "eis_unavailable"
            else:
                error_msg = eis_error
                error_category = "eis_other"
        else:
            error_msg = "Не удалось получить данные. Попробуйте позже или измените запрос."
            error_category = "unknown"

    result = {
        "query": query,
        "total": total,
        "results": fresh,
        "page": page,
        "has_more": has_more,
        "price_from": price_from,
        "price_to": price_to,
        "region_code": region_code,
        "error": error_msg,
        "error_category": error_category,
        "source": "scraping",
        "fresh_count": len(fresh),
        "archive_count": len(archive),
        "period_days": period_days,
        "okpd2": okpd2,
    }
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
        customer = _body_value_after_title(card, "Заказчик")
    if not customer:
        body_href = card.find("div", class_="registry-entry__body-href")
        if body_href:
            customer = _clean(body_href.get_text())

    region = _body_value_after_title(card, "Регион")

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
        "region": region,
        "date": date_published,
        "deadline": deadline,
        "status": status,
        "law": law_type or law,
        "url": url,
    }
