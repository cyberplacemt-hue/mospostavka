"""Получение данных закупки по номеру извещения.

Оптимизировано: все запросы параллельно, минимальные таймауты.
"""
from __future__ import annotations

import asyncio
import html as html_module
import logging
import os
import re
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup, Tag

from app.services import cache
from app.services.text_utils import _clean, _parse_money

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
FAST_TIMEOUT = httpx.Timeout(8.0, connect=4.0)
PORTAL = "https://zakupki.gov.ru"
CS_BASE = "https://clearspending.ru/api/v1"
CACHE_TTL = 600.0

log = logging.getLogger(__name__)


class NoticeFetchError(RuntimeError):
    pass


def _is_valid_reg_number(value: str) -> bool:
    return bool(re.fullmatch(r"\d{9,25}", value.strip()))


async def _from_clearspending(reg_number: str) -> dict | None:
    api_key = os.getenv("CLEARSPENDING_KEY", "").strip()
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    params = {"regnum": reg_number}
    if api_key:
        params["apiKey"] = api_key

    last_exc = None
    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=FAST_TIMEOUT, headers=headers, follow_redirects=True) as client:
                tasks = []
                for path in ("/notifications/search", "/contracts/search"):
                    tasks.append(asyncio.create_task(client.get(f"{CS_BASE}{path}", params=params)))
                responses = await asyncio.gather(*tasks, return_exceptions=True)

                for resp in responses:
                    if isinstance(resp, Exception):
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
                # If we got here, no valid response — retry if server error
                server_errors = [r for r in responses if not isinstance(r, Exception) and r.status_code >= 500]
                if not server_errors:
                    return None
        except (httpx.ConnectError, httpx.ReadTimeout, httpx.NetworkError) as exc:
            last_exc = exc
            log.warning("ClearSpending retryable error (attempt %d/3): %s", attempt + 1, exc)
            await asyncio.sleep(2 ** attempt)
            continue
        except Exception as exc:
            log.warning("ClearSpending unexpected error: %s", exc)
            return None
    log.warning("ClearSpending unavailable after 3 attempts: %s", last_exc)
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
        "raw_url": f"https://clearspending.ru/notification/?search={reg_number}",
        "attachments": [],
    }


PRIORITY_PATHS = [
    "/epz/order/notice/ea20/view/common-info.html",
    "/epz/order/notice/ea44/view/common-info.html",
    "/epz/order/notice/zp223/view/common-info.html",
    "/epz/order/notice/notice223/view/common-info.html",
]
OTHER_PATHS = [
    "/epz/order/notice/ok20/view/common-info.html",
    "/epz/order/notice/ok44/view/common-info.html",
    "/epz/order/notice/zk20/view/common-info.html",
    "/epz/order/notice/zk44/view/common-info.html",
    "/epz/order/notice/epNoticeEF44/view/common-info.html",
    "/epz/order/notice/ep20/view/common-info.html",
    "/epz/order/notice/ep44/view/common-info.html",
    "/epz/order/notice/ok223/view/common-info.html",
    "/epz/order/notice/inquiry223/view/common-info.html",
    "/223/purchase/public/purchase/info/common-info.html",
]


async def _probe_url(client: httpx.AsyncClient, url: str, reg_number: str) -> tuple[str, str, str] | None:
    last_exc = None
    for attempt in range(3):
        try:
            resp = await client.get(url)
            if resp.status_code != 200:
                if resp.status_code >= 500:
                    await asyncio.sleep(2 ** attempt)
                    continue
                return None
            html_text = resp.text
            if reg_number not in html_text or len(html_text) < 3000:
                return None
            matched_path = url.replace(f"{PORTAL}", "").split("?")[0]
            return (url, html_text, matched_path)
        except (httpx.ConnectError, httpx.ReadTimeout, httpx.NetworkError) as exc:
            last_exc = exc
            log.debug("probe_url retryable (attempt %d/3): %s", attempt + 1, exc)
            await asyncio.sleep(2 ** attempt)
            continue
        except httpx.HTTPError as exc:
            log.warning("probe_url HTTP error: %s", exc)
            return None
    log.debug("probe_url failed after 3 attempts: %s", last_exc)
    return None


async def _from_zakupki_html(reg_number: str) -> dict | None:
    headers = {"User-Agent": USER_AGENT, "Accept": "text/html"}
    async with httpx.AsyncClient(timeout=FAST_TIMEOUT, headers=headers, follow_redirects=True) as client:
        urls = [f"{PORTAL}{p}?regNumber={reg_number}" for p in PRIORITY_PATHS]
        tasks = [asyncio.create_task(_probe_url(client, u, reg_number)) for u in urls]
        for coro in asyncio.as_completed(tasks):
            result = await coro
            if result:
                return _parse_zakupki_html(result[1], reg_number, result[0], result[2])

        for i in range(0, len(OTHER_PATHS), 3):
            batch = OTHER_PATHS[i:i+3]
            urls2 = [f"{PORTAL}{p}?regNumber={reg_number}" for p in batch]
            tasks2 = [asyncio.create_task(_probe_url(client, u, reg_number)) for u in urls2]
            for coro in asyncio.as_completed(tasks2):
                result = await coro
                if result:
                    return _parse_zakupki_html(result[1], reg_number, result[0], result[2])

        found = await _search_discover_url(client, reg_number)
        if found:
            return found


async def _search_discover_url(client: httpx.AsyncClient, reg_number: str) -> dict | None:
    search_params = {
        "searchString": reg_number,
        "morphology": "on",
        "fz44": "on",
        "fz223": "on",
        "pageNumber": "1",
        "sort": "false",
        "recordsPerPage": "_10",
    }
    try:
        resp = await client.get(
            f"{PORTAL}/epz/order/extendedsearch/results.html",
            params=search_params,
        )
        if resp.status_code != 200:
            return None
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(resp.text, "lxml")
        for a_tag in soup.find_all("a", href=True):
            href = a_tag["href"]
            m = re.search(r"regNumber=(\d+)", href)
            if m and m.group(1) == reg_number:
                link = href if href.startswith("http") else f"{PORTAL}{href}"
                probe = await _probe_url(client, link, reg_number)
                if probe:
                    return _parse_zakupki_html(probe[1], reg_number, probe[0], probe[2])
                break
        for a_tag in soup.find_all("a", href=True):
            href = a_tag["href"]
            if reg_number in href and "regNumber=" not in href:
                if "common-info" in href or "info" in href:
                    link = href if href.startswith("http") else f"{PORTAL}{href}"
                    probe = await _probe_url(client, link, reg_number)
                    if probe:
                        return _parse_zakupki_html(probe[1], reg_number, probe[0], probe[2])
    except Exception as exc:
        log.debug("search_discover_url error: %s", exc)
    return None


def _next_text(el: Tag) -> str:
    for candidate in [
        el.find_next_sibling(),
        el.parent.find_next_sibling() if el.parent else None,
    ]:
        if candidate and isinstance(candidate, Tag):
            return _clean(candidate.get_text())
    return ""


def _extract_field_bs(soup: BeautifulSoup, label: str) -> str:
    label_lower = label.lower()

    for span in soup.find_all("span", class_="section__title"):
        if label_lower in span.get_text(strip=True).lower():
            info = span.find_next_sibling("span", class_="section__info")
            if info:
                return _clean(info.get_text())

    for span in soup.find_all("span", class_="cardMainInfo__title"):
        if label_lower in span.get_text(strip=True).lower():
            content = span.find_next_sibling("span", class_="cardMainInfo__content")
            if content:
                return _clean(content.get_text())
            txt = _next_text(span)
            if txt:
                return txt

    for el in soup.find_all(string=re.compile(rf"^\s*{re.escape(label)}\s*$")):
        parent = el.parent
        if parent and isinstance(parent, Tag):
            txt = _next_text(parent)
            if txt:
                return txt

    for el in soup.find_all(string=re.compile(re.escape(label), re.IGNORECASE)):
        parent = el.parent
        if parent and isinstance(parent, Tag):
            cls = " ".join(parent.get("class", []))
            if any(k in cls for k in ["title", "label", "header", "greyText"]):
                txt = _next_text(parent)
                if txt:
                    return txt

    return ""


def _extract_inn(soup: BeautifulSoup) -> str:
    for span in soup.find_all("span", class_="greyText"):
        if "ИНН" in span.get_text():
            nxt = span.find_next_sibling("span")
            if nxt:
                m = re.search(r"(\d{10}|\d{12})", nxt.get_text())
                if m:
                    return m.group(1)
    inn = _extract_field_bs(soup, "ИНН")
    if inn:
        m = re.search(r"(\d{10}|\d{12})", inn)
        if m:
            return m.group(1)
    return ""


def _parse_zakupki_html(html: str, reg_number: str, url: str, matched_path: str = "") -> dict:
    soup = BeautifulSoup(html, "lxml")

    is_223 = "223" in matched_path or "/223/" in matched_path

    title = _extract_field_bs(soup, "Наименование объекта закупки") \
        or _extract_field_bs(soup, "Наименование закупки") or "—"
    customer = _extract_field_bs(soup, "Наименование заказчика") \
        or _extract_field_bs(soup, "Наименование организации") \
        or _extract_field_bs(soup, "Организация, осуществляющая размещение") \
        or _extract_field_bs(soup, "Заказчик") or "—"
    customer_inn = _extract_inn(soup)
    nmck_raw = _extract_field_bs(soup, "Начальная (максимальная) цена контракта") \
        or _extract_field_bs(soup, "Начальная цена") \
        or _extract_field_bs(soup, "Сумма") or ""
    publish = _extract_field_bs(soup, "Размещено") or _extract_field_bs(soup, "Дата размещения извещения")
    deadline = _extract_field_bs(soup, "Дата и время окончания срока подачи заявок") \
        or _extract_field_bs(soup, "Окончание подачи заявок")
    etp = _extract_field_bs(soup, "Наименование электронной площадки в информационно-телекоммуникационной сети «Интернет»") \
        or _extract_field_bs(soup, "Наименование электронной площадки")
    bid_sec = _extract_field_bs(soup, "Размер обеспечения заявки")
    contract_sec = _extract_field_bs(soup, "Размер обеспечения исполнения контракта")
    okpd_match = re.findall(r"\b(\d{2}\.\d{2}\.\d{2}(?:\.\d{3})?)\b", html)

    customer_reg_number = ""
    m_org = re.search(r'organization/view/info\.html\?reestrNumber=(\d{8,15})', html)
    if m_org:
        customer_reg_number = m_org.group(1)

    nmck_value = _parse_money(nmck_raw)

    attachments = []
    for a_tag in soup.find_all("a", href=True):
        href = a_tag["href"]
        link_text = a_tag.get_text(strip=True)
        is_file = bool(re.search(r"\.(?:pdf|docx?|xlsx?|zip|rar)$", link_text, re.IGNORECASE))
        is_download = bool(re.search(r"/download/download\.html\?", href))
        if is_file or is_download:
            if not link_text and is_download:
                continue
            file_url = urljoin(PORTAL, href) if not href.startswith("http") else href
            if not file_url.startswith(PORTAL) and not file_url.startswith("https://zakupki.gov.ru"):
                continue
            attachments.append({"name": link_text or "Документ", "url": file_url})

    law = "223-ФЗ" if is_223 else "44-ФЗ"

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
        "law": law,
        "source": "zakupki.gov.ru (HTML)",
        "raw_url": url,
        "attachments": attachments[:30],
    }


DOCS_VIEW_PATHS = [
    "/epz/order/notice/ea44/view/documents.html",
    "/epz/order/notice/ea20/view/documents.html",
    "/epz/order/notice/zp223/view/documents.html",
    "/epz/order/notice/notice223/documents.html",
    "/223/purchase/public/purchase/info/common-info.html",
]


async def _fetch_documents(reg_number: str, notice_url: str = "") -> list[dict]:
    if not reg_number:
        return []

    headers = {"User-Agent": USER_AGENT, "Accept": "text/html"}
    candidate_urls: list[str] = []

    if notice_url:
        candidate_urls.append(notice_url.replace("common-info.html", "documents.html"))

    for path in DOCS_VIEW_PATHS:
        url = f"{PORTAL}{path}?regNumber={reg_number}"
        if url not in candidate_urls:
            candidate_urls.append(url)

    seen: dict[str, dict] = {}
    last_exc = None
    for attempt in range(2):
        try:
            async with httpx.AsyncClient(
                timeout=FAST_TIMEOUT, headers=headers, follow_redirects=True
            ) as client:
                for url in candidate_urls[:5]:
                    try:
                        resp = await client.get(url)
                    except (httpx.ConnectError, httpx.ReadTimeout, httpx.NetworkError) as exc:
                        last_exc = exc
                        log.debug("fetch_documents page retryable: %s", exc)
                        continue
                    except httpx.HTTPError as exc:
                        log.warning("fetch_documents page HTTP error: %s", exc)
                        continue
                    if resp.status_code != 200 or len(resp.text) < 5000:
                        continue
                    if reg_number not in resp.text:
                        continue
                    soup = BeautifulSoup(resp.text, "lxml")
                    for a_tag in soup.find_all("a", href=True):
                        href = a_tag["href"]
                        link_text = a_tag.get_text(strip=True)
                        is_filestore = "filestore" in href and "download" in href
                        is_download_page = bool(re.search(r"/download/download\.html\?", href))
                        if not is_filestore and not is_download_page:
                            continue
                        if is_download_page and not link_text:
                            continue
                        name = link_text or a_tag.get_text(strip=True)
                        name = html_module.unescape(name)
                        name = re.sub(r"\s+", " ", name).strip()
                        if not name or len(name) > 250:
                            continue
                        lower = name.lower()
                        if lower.endswith((".sig", ".p7s", ".sgn")):
                            continue
                        file_url = urljoin(PORTAL, href) if not href.startswith("http") else href
                        if not file_url.startswith(PORTAL) and not file_url.startswith("https://zakupki.gov.ru"):
                            continue
                        if file_url not in seen:
                            seen[file_url] = {"name": name, "url": file_url}
                    if seen:
                        break
            if seen:
                break
            if last_exc:
                await asyncio.sleep(2 ** attempt)
                last_exc = None
        except httpx.HTTPError as exc:
            log.warning("fetch_documents HTTP error: %s", exc)
            return []

    return list(seen.values())[:50]


async def fetch_notice(reg_number: str) -> dict:
    reg_number = reg_number.strip().replace(" ", "")
    if not _is_valid_reg_number(reg_number):
        raise NoticeFetchError(
            "Номер извещения должен содержать только цифры (обычно 19 для 44-ФЗ или 11 для 223-ФЗ)."
        )

    cached = cache.get(f"notice:{reg_number}")
    if cached is not None:
        return cached

    cs_task = asyncio.create_task(_safe(_from_clearspending, reg_number))
    zk_task = asyncio.create_task(_safe(_from_zakupki_html, reg_number))

    data = None
    for coro in asyncio.as_completed([cs_task, zk_task]):
        result = await coro
        if result:
            data = result
            break

    if not data:
        results = await asyncio.gather(cs_task, zk_task, return_exceptions=True)
        for r in results:
            if isinstance(r, dict):
                data = r
                break

    if not data:
        raise NoticeFetchError(
            "Не удалось получить данные. Проверьте номер извещения и попробуйте позже."
        )

    if not data.get("attachments"):
        docs = await _safe(_fetch_documents, reg_number, data.get("raw_url", ""))
        if docs:
            data["attachments"] = docs

    cache.set(f"notice:{reg_number}", data, ttl=CACHE_TTL)
    return data


async def _safe(fn, *args, **kwargs):
    try:
        return await fn(*args, **kwargs)
    except Exception as exc:
        log.debug("%s: %s", fn.__name__, exc)
        return None
