"""Получение данных закупки по номеру извещения.

Источники (в порядке приоритета):
  1. clearspending.ru — JSON API «Госзатраты», регистрозависимый ключ.
  2. zakupki.gov.ru — публичная HTML-карточка (парсинг). Работает без авторизации,
     но требует, чтобы выходной IP не был заблокирован порталом ЕИС
     (надёжно — с российских IP).
  3. zakupki.gov.ru — RSS-лента извещения (fallback с минимальным набором полей).

В случае успеха возвращает словарь с нормализованными полями:
  reg_number, title, customer_name, customer_inn, nmck, currency,
  okpd2, etps_name, etps_url, publish_date, deadline_date, contract_security_pct,
  bid_security_pct, source, raw_url, attachments[]
"""
from __future__ import annotations

import html as html_module
import os
import re
from typing import Any
from urllib.parse import urljoin

import httpx

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
TIMEOUT = httpx.Timeout(20.0, connect=10.0)
PORTAL = "https://zakupki.gov.ru"
CS_BASE = "https://clearspending.ru/api/v1"


class NoticeFetchError(RuntimeError):
    pass


def _is_valid_reg_number(value: str) -> bool:
    """Реестровый номер закупки — 19 цифр для 44-ФЗ и 11 для 223-ФЗ.

    Реальные номера 44-ФЗ — ровно 19 цифр; 223-ФЗ — 11; ПП-615 — 19.
    Принимаем 9–25 цифр, чтобы не отсечь экзотические форматы.
    """
    return bool(re.fullmatch(r"\d{9,25}", value.strip()))


# ────────────────────────────── ClearSpending ────────────────────────────────


async def _from_clearspending(reg_number: str) -> dict | None:
    api_key = os.getenv("CLEARSPENDING_KEY", "").strip()
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    params = {"regnum": reg_number}
    if api_key:
        params["apiKey"] = api_key

    async with httpx.AsyncClient(timeout=TIMEOUT, headers=headers, follow_redirects=True) as client:
        # Пробуем поиск по извещениям и по контрактам.
        for path in ("/notifications/search", "/contracts/search"):
            try:
                resp = await client.get(f"{CS_BASE}{path}", params=params)
            except httpx.HTTPError:
                continue
            ct = resp.headers.get("content-type", "")
            if resp.status_code != 200 or "json" not in ct:
                continue
            try:
                data = resp.json()
            except ValueError:
                continue
            normalized = _normalize_clearspending(data, reg_number)
            if normalized:
                return normalized
    return None


def _normalize_clearspending(payload: dict, reg_number: str) -> dict | None:
    notifications = payload.get("notifications", {}).get("data") or []
    contracts = payload.get("contracts", {}).get("data") or []
    items = notifications or contracts
    if not items:
        return None
    n = items[0]

    customer = n.get("customer") or {}
    okpd_codes: list[str] = []
    for p in n.get("products", []) or []:
        code = p.get("OKPD2_code") or p.get("OKPDCode")
        if code:
            okpd_codes.append(code)

    return {
        "reg_number": n.get("regNumber") or n.get("purchaseNumber") or reg_number,
        "title": n.get("notificationName") or n.get("subject") or "—",
        "customer_name": customer.get("fullName") or customer.get("shortName") or "—",
        "customer_inn": customer.get("inn", ""),
        "customer_kpp": customer.get("kpp", ""),
        "customer_reg_number": customer.get("regNum", "") or customer.get("reg_num", ""),
        "nmck": float(n.get("price") or n.get("currentContractStage", {}).get("startMaximumPrice") or 0),
        "currency": (n.get("currency") or {}).get("code", "RUB"),
        "okpd2": okpd_codes,
        "etp_name": (n.get("placingWay") or {}).get("name", ""),
        "etp_url": n.get("href") or n.get("printFormUrl", ""),
        "publish_date": n.get("publishDate", "") or n.get("docPublishDate", ""),
        "deadline_date": n.get("notificationEndDate") or n.get("collectingEndDate") or "",
        "law": n.get("federalLaw") or "44-ФЗ",
        "source": "clearspending.ru",
        "raw_url": (
            f"https://clearspending.ru/notification/?search={reg_number}"
        ),
        "attachments": [],
    }


# ────────────────────────────── zakupki.gov.ru ───────────────────────────────


# Кандидаты типов закупки на портале (для построения URL карточки)
NOTICE_VIEW_PATHS = [
    "/epz/order/notice/ea20/view/common-info.html",     # электронный аукцион 44-ФЗ (новый формат)
    "/epz/order/notice/ea44/view/common-info.html",     # электронный аукцион 44-ФЗ
    "/epz/order/notice/ok20/view/common-info.html",     # открытый конкурс новый
    "/epz/order/notice/ok44/view/common-info.html",
    "/epz/order/notice/zk20/view/common-info.html",     # запрос котировок новый
    "/epz/order/notice/zk44/view/common-info.html",
    "/epz/order/notice/epNoticeEF44/view/common-info.html",
    "/epz/order/notice/ep20/view/common-info.html",
    "/epz/order/notice/ep44/view/common-info.html",
    "/epz/order/notice/zp223/view/common-info.html",
    "/epz/order/notice/ok223/view/common-info.html",
    "/epz/order/notice/inquiry223/view/common-info.html",
]


async def _from_zakupki_html(reg_number: str) -> dict | None:
    headers = {"User-Agent": USER_AGENT, "Accept": "text/html"}
    async with httpx.AsyncClient(timeout=TIMEOUT, headers=headers, follow_redirects=True) as client:
        # Сначала пробуем универсальный редирект через поиск
        try:
            search = await client.get(
                f"{PORTAL}/epz/main/public/search/results.html",
                params={"searchString": reg_number, "morphology": "on"},
            )
        except httpx.HTTPError as exc:
            raise NoticeFetchError(f"zakupki.gov.ru недоступен: {exc}") from exc

        target_url = None
        if search.status_code == 200 and "common-info.html?regNumber=" + reg_number in search.text:
            m = re.search(
                rf'href="(/epz/order/notice/[^"]+common-info\.html\?regNumber={reg_number})"',
                search.text,
            )
            if m:
                target_url = urljoin(PORTAL, m.group(1))

        if not target_url:
            # Перебираем известные пути
            for path in NOTICE_VIEW_PATHS:
                url = f"{PORTAL}{path}?regNumber={reg_number}"
                try:
                    head = await client.get(url)
                except httpx.HTTPError:
                    continue
                if head.status_code == 200 and reg_number in head.text and ("Сведения закупки" in head.text or "Извещение" in head.text):
                    target_url = url
                    break

        if not target_url:
            return None

        page = await client.get(target_url)
        if page.status_code != 200:
            return None

    return _parse_zakupki_html(page.text, reg_number, target_url)


def _clean(text: str) -> str:
    """Снять HTML-теги, раскодировать сущности и нормализовать пробелы."""
    no_tags = re.sub(r"<[^>]+>", " ", text)
    decoded = html_module.unescape(no_tags)
    # неразрывные пробелы → обычные
    decoded = decoded.replace("\u00a0", " ").replace("\u2009", " ")
    return re.sub(r"\s+", " ", decoded).strip()


def _extract_field(html: str, label: str) -> str:
    """Ищет блок section__title=label, возвращает текст соседнего section__info."""
    pattern = re.compile(
        rf'section__title[^>]*>\s*{re.escape(label)}\s*</span>\s*'
        rf'<span[^>]*section__info[^>]*>(.*?)</span>',
        re.DOTALL | re.IGNORECASE,
    )
    m = pattern.search(html)
    if m:
        return _clean(m.group(1))
    # Альтернативная разметка с div/section
    alt = re.compile(
        rf'>\s*{re.escape(label)}\s*<[^>]*>\s*</[^>]+>\s*<[^>]+>(.*?)<',
        re.DOTALL | re.IGNORECASE,
    )
    m = alt.search(html)
    return _clean(m.group(1)) if m else ""


def _parse_zakupki_html(html: str, reg_number: str, url: str) -> dict:
    title = _extract_field(html, "Наименование объекта закупки") \
        or _extract_field(html, "Наименование закупки") or "—"
    customer = _extract_field(html, "Наименование заказчика") \
        or _extract_field(html, "Организация, осуществляющая размещение") or "—"
    customer_inn = _extract_field(html, "ИНН")
    nmck_raw = _extract_field(html, "Начальная (максимальная) цена контракта") \
        or _extract_field(html, "Сумма") or ""
    publish = _extract_field(html, "Размещено") or _extract_field(html, "Дата размещения извещения")
    deadline = _extract_field(html, "Дата и время окончания срока подачи заявок") \
        or _extract_field(html, "Окончание подачи заявок")
    etp = _extract_field(html, "Наименование электронной площадки в информационно-телекоммуникационной сети «Интернет»") \
        or _extract_field(html, "Наименование электронной площадки")
    bid_sec = _extract_field(html, "Размер обеспечения заявки")
    contract_sec = _extract_field(html, "Размер обеспечения исполнения контракта")
    okpd_match = re.findall(r"\b(\d{2}\.\d{2}\.\d{2}(?:\.\d{3})?)\b", html)

    # СПЗ заказчика — берём из ссылки на профиль организации
    customer_reg_number = ""
    m_org = re.search(
        r'organization/view/info\.html\?reestrNumber=(\d{8,15})', html
    )
    if m_org:
        customer_reg_number = m_org.group(1)

    nmck_value = 0.0
    nmck_clean = re.sub(r"[^0-9,.\s]", "", nmck_raw).replace(" ", "").replace(",", ".")
    nmck_clean = re.sub(r"\.(?=\d{3}\b)", "", nmck_clean)  # убираем разделители тысяч-точкой
    try:
        nmck_value = float(nmck_clean) if nmck_clean else 0.0
    except ValueError:
        nmck_value = 0.0

    # Документы (извлекаем ссылки с расширениями файлов)
    attachments = []
    for m in re.finditer(
        r'href="([^"]+)"[^>]*>([^<]+\.(?:pdf|docx?|xlsx?|zip|rar))',
        html,
        re.IGNORECASE,
    ):
        attachments.append({
            "name": m.group(2).strip(),
            "url": urljoin(PORTAL, m.group(1)),
        })

    return {
        "reg_number": reg_number,
        "title": title,
        "customer_name": customer,
        "customer_inn": customer_inn,
        "customer_kpp": "",
        "customer_reg_number": customer_reg_number,
        "nmck": nmck_value,
        "nmck_raw": nmck_raw,
        "currency": "RUB",
        "okpd2": list(dict.fromkeys(okpd_match))[:5],
        "etp_name": etp,
        "etp_url": "",
        "publish_date": publish,
        "deadline_date": deadline,
        "bid_security_raw": bid_sec,
        "contract_security_raw": contract_sec,
        "law": "44-ФЗ" if "44" in url else "223-ФЗ",
        "source": "zakupki.gov.ru (HTML)",
        "raw_url": url,
        "attachments": attachments[:30],
    }


# ────────────────────────────── Главная функция ──────────────────────────────


# Пути страницы «Документы» для разных видов закупок
DOCS_VIEW_PATHS = [
    "/epz/order/notice/ea44/view/documents.html",
    "/epz/order/notice/ea20/view/documents.html",
    "/epz/order/notice/ok44/view/documents.html",
    "/epz/order/notice/ok20/view/documents.html",
    "/epz/order/notice/zk44/view/documents.html",
    "/epz/order/notice/zk20/view/documents.html",
    "/epz/order/notice/ep44/view/documents.html",
    "/epz/order/notice/ep20/view/documents.html",
    "/epz/order/notice/epNoticeEF44/view/documents.html",
    "/epz/order/notice/zp223/view/documents.html",
    "/epz/order/notice/ok223/view/documents.html",
    "/epz/order/notice/inquiry223/view/documents.html",
]


async def _fetch_documents(reg_number: str, notice_url: str = "") -> list[dict]:
    """Скачивает страницу «Документы» извещения и возвращает все файлы.

    Страница documents.html содержит полный список прикреплённых файлов
    (ТЗ, ИКЗ, проект контракта, обоснование НМЦК, и т.п.) в разделе с классом
    `attachment` — каждый файл имеет ссылку на filestore с uid.
    """
    if not reg_number:
        return []

    headers = {"User-Agent": USER_AGENT, "Accept": "text/html"}
    candidate_urls: list[str] = []

    # Если знаем URL common-info — мы знаем и вид закупки; меняем common-info → documents
    if notice_url:
        candidate_urls.append(notice_url.replace("common-info.html", "documents.html"))

    for path in DOCS_VIEW_PATHS:
        url = f"{PORTAL}{path}?regNumber={reg_number}"
        if url not in candidate_urls:
            candidate_urls.append(url)

    seen: dict[str, dict] = {}
    try:
        async with httpx.AsyncClient(
            timeout=TIMEOUT, headers=headers, follow_redirects=True, verify=False
        ) as client:
            for url in candidate_urls:
                try:
                    resp = await client.get(url)
                except httpx.HTTPError:
                    continue
                if resp.status_code != 200 or len(resp.text) < 5000:
                    continue
                if reg_number not in resp.text:
                    continue
                # Извлекаем все ссылки вида <a href="...filestore...download...">имя файла</a>
                for m in re.finditer(
                    r'<a[^>]+href="(https?://[^"]*filestore[^"]+download[^"]+)"[^>]*>([\s\S]*?)</a>',
                    resp.text,
                ):
                    file_url = m.group(1)
                    name = re.sub(r"<[^>]+>", " ", m.group(2))
                    name = html_module.unescape(name)
                    name = re.sub(r"\s+", " ", name).strip()
                    if not name or len(name) > 250:
                        continue
                    # Отбрасываем файлы электронной подписи и служебные xml
                    lower = name.lower()
                    if lower.endswith((".sig", ".p7s", ".sgn")):
                        continue
                    if file_url not in seen:
                        seen[file_url] = {"name": name, "url": file_url}
                if seen:
                    break  # успешно нашли на этой странице
    except httpx.HTTPError:
        return []

    return list(seen.values())[:50]


async def _resolve_customer_inn(customer_reg_number: str = "") -> str:
    """Получает ИНН заказчика по его СПЗ (organizationCode).
    Открываем страницу профиля организации в ЕИС и достаём ИНН из блока
    "Регистрационные данные".
    """
    if not customer_reg_number or not customer_reg_number.isdigit():
        return ""

    headers = {"User-Agent": USER_AGENT, "Accept": "text/html"}
    url = f"{PORTAL}/epz/organization/view/info.html?organizationCode={customer_reg_number}"
    try:
        async with httpx.AsyncClient(
            timeout=TIMEOUT, headers=headers, follow_redirects=True, verify=False
        ) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return ""
            # Ищем «ИНН» поблизости от 10–12-значного числа
            m = re.search(
                r'ИНН\s*</(?:div|span)>\s*<(?:div|span)[^>]*>\s*(\d{10,12})',
                resp.text,
            )
            if m:
                return m.group(1)
            m = re.search(r'ИНН[\s\S]{0,200}?(\d{10,12})', resp.text)
            if m:
                return m.group(1)
    except httpx.HTTPError:
        return ""
    return ""




async def fetch_notice(reg_number: str) -> dict:
    reg_number = reg_number.strip().replace(" ", "")
    if not _is_valid_reg_number(reg_number):
        raise NoticeFetchError(
            "Номер извещения должен содержать только цифры (обычно 19 для 44-ФЗ или 11 для 223-ФЗ)."
        )

    errors = []
    data: dict | None = None

    # 1) clearspending
    try:
        data = await _from_clearspending(reg_number)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"clearspending: {exc}")

    # 2) zakupki.gov.ru HTML
    if not data:
        try:
            data = await _from_zakupki_html(reg_number)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"zakupki.gov.ru: {exc}")

    if not data:
        raise NoticeFetchError(
            "Не удалось получить данные ни из одного источника. "
            + (" | ".join(errors) if errors else "Закупка с таким номером не найдена.")
        )

    # Добираем ИНН заказчика, если его нет (карточка извещения его не содержит)
    if not data.get("customer_inn"):
        try:
            inn = await _resolve_customer_inn(
                data.get("customer_reg_number", "")
            )
            if inn:
                data["customer_inn"] = inn
        except Exception:  # noqa: BLE001
            pass

    # Подтягиваем полный список документов со страницы /documents.html
    try:
        full_docs = await _fetch_documents(
            reg_number, data.get("raw_url", "")
        )
        if full_docs:
            # Объединяем с уже имеющимися, дедублируем по URL
            existing_urls = {a.get("url") for a in data.get("attachments", [])}
            merged = list(data.get("attachments", []))
            for doc in full_docs:
                if doc["url"] not in existing_urls:
                    merged.append(doc)
                    existing_urls.add(doc["url"])
            data["attachments"] = merged[:50]
    except Exception:  # noqa: BLE001
        pass

    return data


async def fetch_attachment_text(url: str, max_bytes: int = 10 * 1024 * 1024) -> tuple[str, bytes]:
    """Скачивает приложение (PDF/DOCX) с zakupki.gov.ru."""
    headers = {"User-Agent": USER_AGENT}
    async with httpx.AsyncClient(timeout=TIMEOUT, headers=headers, follow_redirects=True) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        # имя файла из заголовка Content-Disposition
        cd = resp.headers.get("content-disposition", "")
        name_match = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', cd)
        filename = name_match.group(1) if name_match else "document"
        return filename, resp.content[:max_bytes]
