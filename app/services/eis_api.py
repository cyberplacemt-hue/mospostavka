"""Клиент SOAP API ЕИС закупки (zakupki.gov.ru/getDocsIP) для поиска по региону.

API работает в два этапа:
1. SOAP-запрос → ответ содержит <archiveUrl> — ссылку на ZIP-архив
2. GET запрос к archiveUrl с заголовком individualPerson_token → скачивание ZIP с XML-уведомлениями
"""
from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import uuid
import zipfile
from datetime import datetime, date
from xml.etree import ElementTree as ET

import httpx

log = logging.getLogger(__name__)

STUNNEL_PORT = int(os.getenv("STUNNEL_PORT", "8080"))
EIS_ENDPOINT = f"http://localhost:{STUNNEL_PORT}/eis-integration/services/getDocsIP"
WS_NS = "http://zakupki.gov.ru/fz44/get-docs-ip/ws"
SOAP_ENV_NS = "http://schemas.xmlsoap.org/soap/envelope/"

RETRY_ATTEMPTS = 3
RETRY_BASE_DELAY = 5.0
REQUEST_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
ARCHIVE_TIMEOUT = httpx.Timeout(60.0, connect=10.0)

EIS_REGIONS = {
    "": "Все регионы",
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
    "47": "Ленинградская обл.",
    "48": "Липецкая обл.",
    "49": "Магаданская обл.",
    "50": "Московская обл.",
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
    "77": "г. Москва",
    "78": "г. Санкт-Петербург",
    "79": "Еврейская автономная обл.",
    "83": "Ненецкий АО",
    "86": "Ханты-Мансийский АО — Югра",
    "87": "Чукотский АО",
    "89": "Ямало-Ненецкий АО",
    "91": "Республика Крым",
    "92": "г. Севастополь",
    "99": "г. Байконур",
}


def get_eis_token() -> str:
    return os.getenv("EIS_TOKEN", "").strip()


def is_stunnel_ready() -> bool:
    from app.services import stunnel_manager
    return stunnel_manager.is_running()


async def test_connection() -> dict:
    token = get_eis_token()
    if not token:
        return {"ok": False, "error": "Токен ЕИС не задан. Введите токен в поле выше и нажмите «Сохранить»."}
    from app.services import stunnel_manager
    if not stunnel_manager.is_running():
        return {"ok": False, "error": "stunnel-msspi не запущен. Нажмите «Настроить ГОСТ» и перезагрузите компьютер."}
    try:
        result = await search_by_region("77", search_date=date.today().strftime("%Y-%m-%d"))
        if result.get("error"):
            return {"ok": False, "error": result["error"]}
        return {"ok": True, "count": len(result.get("results", []))}
    except Exception as exc:
        return {"ok": False, "error": f"Ошибка соединения: {exc}"}


def _mask_token(token: str) -> str:
    if not token:
        return ""
    if len(token) <= 8:
        return "****"
    return token[:4] + "****" + token[-4:]


def _build_soap_envelope(token: str, org_region: str, search_date: str = "") -> str:
    uid = str(uuid.uuid4())
    dt = datetime.now().strftime("%Y-%m-%dT%H:%M:%S.000+03:00")
    if not search_date:
        search_date = date.today().strftime("%Y-%m-%d")

    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/"'
        f' xmlns:ws="{WS_NS}">'
        '<soapenv:Header>'
        f'<individualPerson_token>{token}</individualPerson_token>'
        '</soapenv:Header>'
        '<soapenv:Body>'
        '<ws:getDocsByOrgRegionRequest>'
        '<index>'
        f'<id>{uid}</id>'
        f'<createDateTime>{dt}</createDateTime>'
        '<mode>PROD</mode>'
        '</index>'
        '<selectionParams>'
        f'<orgRegion>{org_region}</orgRegion>'
        '<subsystemType>PRIZ</subsystemType>'
        '<documentType44>epNotificationEZK2020</documentType44>'
        '<periodInfo>'
        f'<exactDate>{search_date}</exactDate>'
        '</periodInfo>'
        '</selectionParams>'
        '</ws:getDocsByOrgRegionRequest>'
        '</soapenv:Body>'
        '</soapenv:Envelope>'
    )


def _extract_archive_url(xml_text: str) -> str:
    root = ET.fromstring(xml_text)
    for el in root.iter():
        tag = el.tag
        if "}" in tag:
            tag = tag.split("}", 1)[1]
        if tag == "archiveUrl":
            return (el.text or "").strip()
    return ""


def _check_soap_fault(xml_text: str) -> str:
    root = ET.fromstring(xml_text)
    for el in root.iter():
        tag = el.tag
        if "}" in tag:
            tag = tag.split("}", 1)[1]
        if tag == "Fault":
            reason = ""
            for child in el:
                ctag = child.tag
                if "}" in ctag:
                    ctag = ctag.split("}", 1)[1]
                if ctag in ("faultstring", "Text", "reason"):
                    reason = (child.text or "").strip()
                    if reason:
                        return reason
            return "Неизвестная ошибка SOAP"
    return ""


def _format_date(s: str) -> str:
    if not s:
        return ""
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%d", "%d.%m.%Y"):
        try:
            raw = s[:26] if "." in s[:10] else s[:19]
            return datetime.strptime(raw, fmt).strftime("%d.%m.%Y")
        except (ValueError, IndexError):
            continue
    return s[:10]


def _parse_notification_xml(xml_content: bytes, filename: str = "") -> list[dict]:
    try:
        text = xml_content.decode("utf-8")
    except UnicodeDecodeError:
        try:
            text = xml_content.decode("windows-1251")
        except UnicodeDecodeError:
            log.warning("Cannot decode XML from archive entry: %s", filename)
            return []

    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        log.debug("ET parse error in %s: %s", filename, exc)
        return []

    results = []
    ns_map = {}

    for elem in [root] + list(root.iter()):
        if "}" in elem.tag:
            ns = elem.tag.split("}")[0].lstrip("{")
            if ns not in ns_map:
                ns_map[ns] = ns

    def _find_text(parent: ET.Element, *local_names: str) -> str:
        for el in parent.iter():
            tag = el.tag
            if "}" in tag:
                tag = tag.split("}", 1)[1]
            if tag in local_names:
                return (el.text or "").strip()
        for el in parent:
            tag = el.tag
            if "}" in tag:
                tag = tag.split("}", 1)[1]
            if tag in local_names:
                return (el.text or "").strip()
        return ""

    def _find_element(parent: ET.Element, local_name: str) -> ET.Element | None:
        for el in parent.iter():
            tag = el.tag
            if "}" in tag:
                tag = tag.split("}", 1)[1]
            if tag == local_name:
                return el
        return None

    reg_number = _find_text(root, "purchaseNumber", "regNumber", "notificationNumber")
    if not reg_number:
        return []

    title = _find_text(root, "purchaseObjectInfo", "docName", "objectInfo") or "—"
    doc_publish_date = _find_text(root, "docPublishDate", "publishDate")
    deadline = _find_text(root, "hrefdocCloseDate", "notificationEndDate",
                          "collectingEndDate", "endDate", "deadlineDate")
    law = _find_text(root, "federalLaw") or "44-ФЗ"

    customer_el = _find_element(root, "customer") or _find_element(root, "placer")
    customer_name = ""
    if customer_el is not None:
        customer_name = _find_text(customer_el, "shortName", "fullName", "name", "orgName")
    if not customer_name:
        customer_name = "—"

    customer_inn = ""
    if customer_el is not None:
        customer_inn = _find_text(customer_el, "inn", "INN")

    region_code = _find_text(root, "orgRegion", "regionCode")
    region = EIS_REGIONS.get(region_code, region_code) if region_code else ""

    price = 0.0
    lot_el = _find_element(root, "lot") or _find_element(root, "lots")
    if lot_el is not None:
        price_text = _find_text(lot_el, "initialSum", "maxPrice", "price", "nmck")
        if price_text:
            try:
                price = float(price_text.replace(",", ".").replace(" ", "").replace("\xa0", ""))
            except ValueError:
                pass
    if price == 0.0:
        price_text = _find_text(root, "initialSum", "maxPrice", "price", "nmck", "lotSum")
        if price_text:
            try:
                price = float(price_text.replace(",", ".").replace(" ", "").replace("\xa0", ""))
            except ValueError:
                pass

    notice_type = ""
    if "ea44" in filename.lower() or "ea20" in filename.lower():
        notice_type = "ea44"
    elif "zk44" in filename.lower() or "zk20" in filename.lower():
        notice_type = "zk44"
    elif "ok44" in filename.lower() or "ok20" in filename.lower():
        notice_type = "ok44"
    else:
        notice_type = "ea20"

    url = f"https://zakupki.gov.ru/epz/order/notice/{notice_type}/view/common-info.html?regNumber={reg_number}"

    results.append({
        "reg_number": reg_number,
        "title": title,
        "price": price,
        "customer": customer_name,
        "customer_inn": customer_inn,
        "region_code": region_code,
        "region": region,
        "date": _format_date(doc_publish_date),
        "deadline": _format_date(deadline),
        "status": "",
        "law": law,
        "url": url,
    })
    return results


def _parse_archive(zip_content: bytes) -> list[dict]:
    results = []
    try:
        with zipfile.ZipFile(io.BytesIO(zip_content)) as zf:
            xml_files = [n for n in zf.namelist()
                         if n.lower().endswith(".xml") and not n.startswith("__")]
            log.info("EIS archive contains %d XML files", len(xml_files))
            for name in xml_files:
                try:
                    content = zf.read(name)
                    parsed = _parse_notification_xml(content, filename=name)
                    results.extend(parsed)
                except Exception as exc:
                    log.debug("Parse error in %s: %s", name, exc)
                    continue
    except zipfile.BadZipFile as exc:
        log.error("EIS archive is not a valid ZIP: %s", exc)
    except Exception as exc:
        log.error("EIS archive extraction error: %s", exc)
    return results


async def _download_archive(client: httpx.AsyncClient, archive_url: str, token: str) -> bytes:
    headers = {"individualPerson_token": token}
    log.info("Downloading EIS archive from %s...", archive_url[:100])
    resp = await client.get(archive_url, headers=headers, timeout=ARCHIVE_TIMEOUT)
    if resp.status_code != 200:
        raise httpx.HTTPStatusError(
            f"Archive download failed (HTTP {resp.status_code})",
            request=resp.request,
            response=resp,
        )
    return resp.content


async def search_by_region(
    org_region: str,
    *,
    search_date: str = "",
    page: int = 1,
) -> dict:
    token = get_eis_token()
    if not token:
        return {"results": [], "total": 0, "page": page, "has_more": False,
                "error": "Токен ЕИС не задан. Введите токен в Настройках и нажмите «Сохранить»."}

    from app.services import stunnel_manager
    if not stunnel_manager.is_running():
        return {"results": [], "total": 0, "page": page, "has_more": False,
                "error": "ГОСТ-TLS прокси не запущен. Запустите stunnel-msspi в Настройках."}

    envelope = _build_soap_envelope(token, org_region, search_date)
    headers = {"Content-Type": "text/xml; charset=utf-8", "SOAPAction": ""}

    last_exc: Exception | None = None
    for attempt in range(1, RETRY_ATTEMPTS + 1):
        try:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
                log.info("EIS API request: region=%s date=%s attempt=%d token=%s",
                         org_region, search_date or "today", attempt, _mask_token(token))

                resp = await client.post(
                    EIS_ENDPOINT,
                    content=envelope.encode("utf-8"),
                    headers=headers,
                )
                log.info("EIS API response: status=%d len=%d", resp.status_code, len(resp.text))

                if resp.status_code == 401 or resp.status_code == 403:
                    return {"results": [], "total": 0, "page": page, "has_more": False,
                            "error": "Токен ЕИС отклонён (HTTP %d). Проверьте токен в Настройках." % resp.status_code}

                if resp.status_code != 200:
                    log.warning("EIS API returned HTTP %d", resp.status_code)
                    if attempt < RETRY_ATTEMPTS:
                        await asyncio.sleep(RETRY_BASE_DELAY * attempt)
                        continue
                    return {"results": [], "total": 0, "page": page, "has_more": False,
                            "error": "ЕИС API вернул ошибку (HTTP %d). Попробуйте позже." % resp.status_code}

                fault = _check_soap_fault(resp.text)
                if fault:
                    log.warning("EIS SOAP fault: %s", fault)
                    return {"results": [], "total": 0, "page": page, "has_more": False,
                            "error": "Ошибка ЕИС API: %s" % fault}

                archive_url = _extract_archive_url(resp.text)
                if not archive_url:
                    log.warning("EIS response has no archiveUrl")
                    return {"results": [], "total": 0, "page": page, "has_more": False,
                            "error": "ЕИС API не вернул ссылку на архив. Возможно, нет данных за указанную дату."}

                log.info("EIS archiveUrl: %s", archive_url[:100])

                zip_content = await _download_archive(client, archive_url, token)
                log.info("EIS archive downloaded: %d bytes", len(zip_content))

                results = _parse_archive(zip_content)
                total = len(results)
                has_more = False

                return {
                    "results": results,
                    "total": total,
                    "page": page,
                    "has_more": has_more,
                    "error": "",
                }

        except httpx.ConnectError as exc:
            last_exc = exc
            log.warning("EIS API connect error (attempt %d): %s", attempt, exc)
        except httpx.TimeoutException as exc:
            last_exc = exc
            log.warning("EIS API timeout (attempt %d): %s", attempt, exc)
        except httpx.HTTPStatusError as exc:
            log.warning("EIS archive download failed: %s", exc)
            return {"results": [], "total": 0, "page": page, "has_more": False,
                    "error": "Не удалось скачать архив с данными: %s" % exc}
        except ET.ParseError as exc:
            log.error("EIS API XML parse error: %s", exc)
            return {"results": [], "total": 0, "page": page, "has_more": False,
                    "error": "Не удалось разобрать ответ ЕИС API."}
        except zipfile.BadZipFile as exc:
            log.error("EIS archive is not a valid ZIP: %s", exc)
            return {"results": [], "total": 0, "page": page, "has_more": False,
                    "error": "Скачанный архив повреждён. Попробуйте позже."}
        except Exception as exc:
            last_exc = exc
            log.warning("EIS API error (attempt %d): %s", attempt, exc)

        if attempt < RETRY_ATTEMPTS:
            await asyncio.sleep(RETRY_BASE_DELAY * attempt)

    return {"results": [], "total": 0, "page": page, "has_more": False,
            "error": "Соединение с ЕИС недоступно. Проверьте КриптоПро CSP и stunnel-msspi."}
