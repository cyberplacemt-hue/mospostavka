"""Генератор отчётов по тендерам в HTML (печатная форма)."""
from __future__ import annotations

import json
import logging
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from app.services.paths import reports_dir

log = logging.getLogger(__name__)

def _report_dir() -> Path:
    return reports_dir()

_STATUS_LABELS = {
    "Найдена": "Найдена",
    "Анализ": "На анализе",
    "Готовлю заявку": "Готовлю заявку",
    "Подана": "Заявка подана",
    "Выиграл": "Выигран",
    "Проиграл": "Проигран",
    "Отказ": "Отказ",
}

_VERDICT_LABELS = {
    "green": ("Подаю", "#059669"),
    "yellow": ("Внимание", "#d97706"),
    "red": ("Отказ", "#dc2626"),
}


def _fmt_money(v: float) -> str:
    if v is None:
        return "—"
    try:
        return f"{float(v):,.2f}".replace(",", " ").replace(".", ",") + " ₽"
    except Exception:
        return str(v)


def _ai_section(data: dict) -> str:
    if not isinstance(data, dict) or not any(v for v in data.values() if v not in (None, "", [], False)):
        return "<p>Анализ отсутствует</p>"

    verdict, verdict_color = _VERDICT_LABELS.get(data.get("verdict", ""), ("—", "#64748b"))
    reason = data.get("verdict_reason", "")
    summary = data.get("summary", "")

    risks_html = ""
    for r in data.get("risks", []):
        if not isinstance(r, dict):
            continue
        level = r.get("level", "").lower()
        color = {"high": "#dc2626", "medium": "#d97706", "low": "#059669"}.get(level, "#64748b")
        title = r.get("title", "")
        desc = r.get("description", "")
        risks_html += f'<div class="risk-item" style="border-left:4px solid {color};padding-left:8px;margin-bottom:6px;"><b style="color:{color};">{level.upper()}</b> — {title}{f"<br><small>{desc}</small>" if desc else ""}</div>'

    penalties = data.get("penalties", {})
    penalties_html = ""
    if isinstance(penalties, dict):
        for key, label in [
            ("delivery_penalty", "Просрочка поставки"),
            ("quality_penalty", "Некачественный товар"),
            ("other_penalties", "Другое"),
        ]:
            val = penalties.get(key, "").strip()
            if val:
                penalties_html += f'<div><b>{label}:</b> {val}</div>'

    checks = data.get("checks", {})
    checks_html = ""
    if isinstance(checks, dict):
        for key, label in [
            ("needs_license", "Требуется лицензия"),
            ("needs_registry_rf", "Требуется РУ/реестр РФ"),
            ("needs_experience", "Требуется опыт"),
            ("needs_smp", "Только для СМП"),
            ("ip_allowed", "ИП допускается"),
        ]:
            val = checks.get(key)
            if val is not None:
                icon = "✓" if val else "✗"
                color = "#059669" if val else "#dc2626"
                checks_html += f'<span class="check-badge" style="display:inline-block;padding:3px 8px;border-radius:4px;background:#f1f5f9;margin:2px;font-size:12px;">{icon} <b style="color:{color};">{label}</b></span>'

    return f"""
    <div class="ai-block">
      <div class="verdict-bar" style="background:{verdict_color};color:#fff;padding:10px 14px;border-radius:6px;font-weight:700;font-size:16px;margin-bottom:12px;">
        Вердикт AI: {verdict}{f" — {reason}" if reason else ""}
      </div>
      {f'<p><b>Краткое описание:</b> {summary}</p>' if summary else ''}
      {f'<h4>Риски</h4><div class="risks">{risks_html}</div>' if risks_html else ''}
      {f'<h4>Штрафы</h4><div class="text-sm">{penalties_html}</div>' if penalties_html else ''}
      {f'<div style="margin-top:8px;">{checks_html}</div>' if checks_html else ''}
    </div>
    """


def generate_report(tender: dict, ai_data: dict | None = None) -> Path:
    """Создаёт HTML-отчёт и возвращает путь к файлу."""
    _report_dir().mkdir(parents=True, exist_ok=True)
    reg = tender.get("reg_number", "unknown")
    date_str = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    filename = f"Отчет_{reg}_{date_str}.html"
    path = _report_dir() / filename

    nmck = _fmt_money(tender.get("nmck"))
    bid = _fmt_money(tender.get("bid_price"))
    cost = _fmt_money(tender.get("cost"))
    logistics = _fmt_money(tender.get("logistics"))
    other = _fmt_money(tender.get("other_expenses"))
    status = _STATUS_LABELS.get(tender.get("status", ""), tender.get("status", ""))
    risk_score = tender.get("risk_score", 0) or 0

    # Try to compute economics if we have enough data
    econ_rows = ""
    if tender.get("bid_price") and tender.get("cost") is not None:
        try:
            from app.services.ausn import TenderEconomics
            te = TenderEconomics(
                revenue=tender.get("bid_price") or 0,
                cost=tender.get("cost") or 0,
                logistics=tender.get("logistics") or 0,
                other_expenses=tender.get("other_expenses") or 0,
                bid_security_pct=Decimal("1.0"),
                contract_security_pct=Decimal("5.0"),
                nmck=tender.get("nmck") or 0,
                regime=tender.get("regime") or "usn_income",
            )
            econ_rows = f"""
            <tr><td>Себестоимость</td><td>{_fmt_money(tender.get('cost'))}</td></tr>
            <tr><td>Логистика</td><td>{_fmt_money(tender.get('logistics'))}</td></tr>
            <tr><td>Прочие расходы</td><td>{_fmt_money(tender.get('other_expenses'))}</td></tr>
            <tr><td>Налог</td><td>{_fmt_money(te.tax())}</td></tr>
            <tr><td><b>Чистая прибыль</b></td><td><b>{_fmt_money(te.profit())}</b></td></tr>
            <tr><td>Маржа</td><td>{te.margin_pct():.1f}%</td></tr>
            """
        except Exception as e:
            log.warning("Economics calculation failed in report: %s", e)

    risk_color = "#059669" if risk_score < 40 else "#d97706" if risk_score < 70 else "#dc2626"

    html = f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<title>Отчёт по тендеру {reg}</title>
<style>
  body {{ font-family: "Inter", -apple-system, "Segoe UI", system-ui, sans-serif; line-height:1.6; max-width:900px; margin:40px auto; padding:0 20px; color:#0f172a; background:#fff; }}
  h1 {{ font-size:22px; margin-bottom:6px; }}
  h2 {{ font-size:16px; margin-top:24px; margin-bottom:10px; border-bottom:1px solid #e2e8f0; padding-bottom:4px; }}
  h4 {{ font-size:14px; margin-top:14px; margin-bottom:6px; color:#475569; }}
  .meta {{ color:#64748b; font-size:13px; margin-bottom:16px; }}
  table {{ width:100%; border-collapse:collapse; margin-top:10px; font-size:13px; }}
  th, td {{ text-align:left; padding:8px 10px; border-bottom:1px solid #e2e8f0; }}
  th {{ background:#f8fafc; font-weight:600; }}
  .risk-item {{ font-size:13px; }}
  .risk-item small {{ color:#64748b; }}
  ul {{ margin:4px 0; padding-left:18px; font-size:13px; }}
  li {{ margin-bottom:3px; }}
  pre {{ font-family: "Consolas", "SF Mono", monospace; }}
  .footer {{ margin-top:30px; padding-top:10px; border-top:1px solid #e2e8f0; font-size:12px; color:#94a3b8; }}
</style>
</head>
<body>
  <h1>Отчёт по тендеру {reg}</h1>
  <div class="meta">
    Сформирован: {datetime.now().strftime("%d.%m.%Y %H:%M")}<br>
    Статус: {status}<br>
    {f'Риск: <b style="color:{risk_color};">{risk_score}%</b><br>' if risk_score else ''}
    {f'Следующий шаг: {tender.get("next_action","")}<br>' if tender.get("next_action") else ''}
  </div>

  <h2>📋 Основные данные</h2>
  <table>
    <tr><th>Параметр</th><th>Значение</th></tr>
    <tr><td>Реестровый номер</td><td>{reg}</td></tr>
    <tr><td>Закон</td><td>{tender.get('law','—')}</td></tr>
    <tr><td>Заказчик</td><td>{tender.get('customer_name','—')}</td></tr>
    <tr><td>ИНН заказчика</td><td>{tender.get('customer_inn','—')}</td></tr>
    <tr><td>НМЦК</td><td>{nmck}</td></tr>
    <tr><td>Дедлайн подачи</td><td>{tender.get('deadline','—')}</td></tr>
    <tr><td>Цена предложения</td><td>{bid}</td></tr>
  </table>

  {f'<h2>💰 Экономика</h2><table><tr><th>Параметр</th><th>Значение</th></tr>{econ_rows}</table>' if econ_rows else ''}

  <h2>🤖 AI-анализ</h2>
  {_ai_section(ai_data or {})}

  {f'<h2>📝 Заметки</h2><p>{tender.get("notes","")}</p>' if tender.get("notes") else ''}

  <div class="footer">
    МосПоставка помогатор · 44-ФЗ / 223-ФЗ · AI: GigaChat
  </div>
</body>
</html>"""

    path.write_text(html, encoding="utf-8")
    log.info("Report saved: %s", path)
    return path


def generate_excel(tender: dict) -> Path:
    """Создаёт Excel-файл с таблицей экономики и возвращает путь."""
    _report_dir().mkdir(parents=True, exist_ok=True)
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side

    reg = tender.get("reg_number", "unknown")
    date_str = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    filename = f"Экономика_{reg}_{date_str}.xlsx"
    path = _report_dir() / filename

    wb = Workbook()
    ws = wb.active
    ws.title = "Экономика"

    # Styles
    header_fill = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
    header_font = Font(bold=True)
    thin_border = Border(
        left=Side(style="thin"), right=Side(style="thin"),
        top=Side(style="thin"), bottom=Side(style="thin"),
    )

    # Header
    ws.append(["Параметр", "Значение", "Комментарий"])
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.border = thin_border
        cell.alignment = Alignment(horizontal="left", vertical="center")

    # Data
    rows = [
        ("Реестровый номер", reg, ""),
        ("Заказчик", tender.get("customer_name", ""), ""),
        ("НМЦК, ₽", tender.get("nmck", 0), ""),
        ("Цена предложения, ₽", tender.get("bid_price", 0), ""),
        ("Себестоимость, ₽", tender.get("cost", 0), ""),
        ("Логистика, ₽", tender.get("logistics", 0), ""),
        ("Прочие расходы, ₽", tender.get("other_expenses", 0), ""),
    ]

    # Economics
    econ_rows = []
    if tender.get("bid_price") and tender.get("cost") is not None:
        try:
            from app.services.ausn import TenderEconomics
            te = TenderEconomics(
                revenue=tender.get("bid_price") or 0,
                cost=tender.get("cost") or 0,
                logistics=tender.get("logistics") or 0,
                other_expenses=tender.get("other_expenses") or 0,
                bid_security_pct=Decimal("1.0"),
                contract_security_pct=Decimal("5.0"),
                nmck=tender.get("nmck") or 0,
                regime=tender.get("regime") or "usn_income",
            )
            rows.append(("Налог, ₽", float(te.tax()), f"Режим: {tender.get('regime', 'usn_income')}"))
            rows.append(("Чистая прибыль, ₽", float(te.profit()), ""))
            rows.append(("Маржа, %", float(te.margin_pct()), ""))
            rows.append(("Обесп. заявки, ₽", float(te.bid_security_amount()), "1% от НМЦК"))
            rows.append(("Обесп. контракта, ₽", float(te.contract_security_amount()), "5% от цены"))
        except Exception as e:
            log.warning("Excel economics failed: %s", e)

    for label, value, comment in rows:
        ws.append([label, value, comment])

    for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
        for cell in row:
            cell.border = thin_border
            cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
            if isinstance(cell.value, (int, float)) and cell.value != 0:
                cell.number_format = '#,##0.00'

    ws.column_dimensions["A"].width = 28
    ws.column_dimensions["B"].width = 20
    ws.column_dimensions["C"].width = 35

    wb.save(path)
    log.info("Excel saved: %s", path)
    return path
