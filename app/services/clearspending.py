"""Анализ контрактов организации по ИНН.

Источник: реестр контрактов на zakupki.gov.ru (HTML EPZ).
Это бесплатный публичный поиск, без ключа и регистрации, доступный
с российских IP. После закрытия openapi.clearspending.ru и api.spending.gov.ru
прямого JSON API больше нет, поэтому мы извлекаем данные из HTML страницы
поисковой выдачи реестра контрактов.

Что собираем по каждому контракту:
  • реестровый номер
  • заказчик
  • цена контракта (₽)
  • объект закупки (краткое описание)
  • дата заключения
  • статус (Исполнение / Исполнение завершено / …)

Затем агрегируем: суммарный оборот, среднюю цену, динамику по годам,
топ заказчиков, статусы.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlencode

import httpx

BASE_URL = "https://zakupki.gov.ru/epz/contract/search/results.html"
TIMEOUT = 25.0
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "ru,en;q=0.8",
}


class ClearSpendingError(RuntimeError):
    pass


# ---------- HTTP ----------

async def _fetch_results_page(params: dict[str, Any]) -> str:
    qs = urlencode(params, doseq=True)
    url = f"{BASE_URL}?{qs}"
    try:
        async with httpx.AsyncClient(
            timeout=TIMEOUT, headers=HEADERS, follow_redirects=True, verify=False
        ) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            return resp.text
    except httpx.HTTPStatusError as exc:
        raise ClearSpendingError(
            f"zakupki.gov.ru вернул {exc.response.status_code}"
        ) from exc
    except httpx.HTTPError as exc:
        raise ClearSpendingError(f"Сеть: {exc}") from exc


# ---------- Парсинг ----------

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
    # если несколько точек, последняя – десятичный разделитель
    if cleaned.count(".") > 1:
        head, _, tail = cleaned.rpartition(".")
        cleaned = head.replace(".", "") + "." + tail
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


_FIELD_LABELS = (
    "Цена контракта",
    "Заключение контракта",
    "Срок исполнения",
    "Объекты закупки",
    "Размещен контракт в реестре контрактов",
    "Обновлен контракт в реестре контрактов",
    "Заказчик",
    "Вложения",
    "Сведения закупки",
    "Сведения о заказчике",
    "Дополнительная информация",
    "Реквизиты закупки",
    "Уникальный номер позиции плана-графика",
    "Контракт",
)
_STOP_LABELS_RE = "|".join(re.escape(l) for l in _FIELD_LABELS)


def _clean_text(chunk: str) -> str:
    s = re.sub(r"<[^>]+>", " ", chunk)
    s = s.replace("&nbsp;", " ").replace("&#8381;", "₽")
    s = re.sub(r"&[a-z]+;", " ", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def _field(text: str, label: str, max_len: int = 300) -> str:
    """Строковое значение поля между подписью и следующей подписью."""
    pattern = rf"{re.escape(label)}\s+(.+?)(?=\s+(?:{_STOP_LABELS_RE})\b|$)"
    m = re.search(pattern, text, re.DOTALL)
    if not m:
        return ""
    return m.group(1).strip()[:max_len]


def _parse_card(chunk: str) -> dict | None:
    rn_match = _RE_NUMBER.search(chunk)
    if not rn_match:
        return None
    reg_number = rn_match.group(1)

    text = _clean_text(chunk)

    # Заказчик — берём из исходного HTML внутри <a>…</a> после «Заказчик»
    customer = ""
    cust_block = re.search(
        r"Заказчик.*?<a[^>]*>(.+?)</a>", chunk, re.DOTALL
    )
    if cust_block:
        customer = _clean_text(cust_block.group(1))

    subject = _field(text, "Объекты закупки")
    price = _parse_money(_field(text, "Цена контракта"))

    sign_text = _field(text, "Заключение контракта")
    sign_match = _RE_DATE.search(sign_text)
    sign_date = sign_match.group(1) if sign_match else ""

    status_match = re.search(
        r"registry-entry__header-mid__title[^>]*>\s*([^<]+)\s*<", chunk
    )
    status = _clean_text(status_match.group(1)) if status_match else ""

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
    """Сколько всего записей нашёл реестр."""
    m = re.search(r"Найдено\s*[:\-]?\s*<[^>]+>\s*([\d\s\u00a0]+)", html)
    if m:
        return int(re.sub(r"\D", "", m.group(1)) or "0")
    m = re.search(r'data-count="(\d+)"', html)
    if m:
        return int(m.group(1))
    return 0


def _parse_cards(html: str) -> list[dict]:
    # Каждая карточка начинается с registry-entry__header
    parts = re.split(r'registry-entry__header"', html)
    cards: list[dict] = []
    for p in parts[1:]:
        # ограничиваем кусок до начала следующего блока (на всякий случай)
        chunk = p[:15000]
        card = _parse_card(chunk)
        if card:
            cards.append(card)
    # уникализуем по reg_number
    seen: set[str] = set()
    uniq: list[dict] = []
    for c in cards:
        if c["reg_number"] in seen:
            continue
        seen.add(c["reg_number"])
        uniq.append(c)
    return uniq


# ---------- Публичный API ----------

async def contracts_by_inn(
    inn: str, role: str = "supplier", limit: int = 50, max_pages: int = 3
) -> dict:
    """Контракты, в которых организация с указанным ИНН выступает в роли role.

    role:
      - "supplier" — поставщик / исполнитель;
      - "customer" — заказчик.
    """
    inn = inn.strip()
    if not inn.isdigit() or len(inn) not in (10, 12):
        raise ClearSpendingError("ИНН должен содержать 10 или 12 цифр")

    base_params: dict[str, Any] = {
        "morphology": "on",
        "fz44": "on",
        "fz223": "on",
        "fz94": "on",
        "sortBy": "UPDATE_DATE",
        "sortDirection": "false",
        "recordsPerPage": "_50",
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
        html = await _fetch_results_page(params)
        if page == 1:
            total = _parse_total(html)
        cards = _parse_cards(html)
        if not cards:
            break
        all_cards.extend(cards)
        if len(all_cards) >= limit:
            break
        if len(cards) < 10:  # последняя страница
            break

    # обрежем
    all_cards = all_cards[:limit]
    return {
        "inn": inn,
        "role": role,
        "total_in_registry": total or len(all_cards),
        "contracts": all_cards,
    }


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

        # год по дате заключения
        date = c.get("sign_date") or ""
        year = date[-4:] if date else "—"
        ystat = by_year.setdefault(year, {"count": 0, "sum": 0.0})
        ystat["count"] += 1
        ystat["sum"] += price

        # статус
        status = c.get("status") or "—"
        by_status[status] = by_status.get(status, 0) + 1

        # топ-заказчики (если ищем по supplier)
        if role == "supplier":
            cust = c.get("customer") or "—"
            row = customers.setdefault(cust, {"name": cust, "count": 0, "sum": 0.0})
            row["count"] += 1
            row["sum"] += price

    avg_sum = total_sum / len(contracts) if contracts else 0.0
    top_customers = sorted(
        customers.values(), key=lambda r: r["sum"], reverse=True
    )[:5]

    # «свежие» 5 контрактов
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
