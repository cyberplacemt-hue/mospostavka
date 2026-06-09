"""Email-уведомления о дедлайнах тендеров с resilient retry."""
from __future__ import annotations

import logging
import re
import smtplib
from datetime import datetime, timedelta, timezone
from email.mime.text import MIMEText
from threading import Lock
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler

from app.services import auto_search, db

log = logging.getLogger(__name__)

_scheduler: BackgroundScheduler | None = None

# In-memory queue for failed emails with retry backoff
_failed_queue: list[dict[str, Any]] = []
_queue_lock = Lock()
_MAX_RETRIES = 4
_RETRY_DELAYS = [15, 60, 240, 720]  # minutes


def _smtp_config() -> dict:
    """Читает SMTP-конфиг из БД."""
    return {
        "host": db.get_setting("smtp_host", ""),
        "port": int(db.get_setting("smtp_port", "587") or "587"),
        "user": db.get_setting("smtp_user", ""),
        "password": db.get_setting("smtp_password", ""),
        "from": db.get_setting("smtp_from", db.get_setting("smtp_user", "")),
        "notify": db.get_setting("notify_email", ""),
    }


_MSK = timezone(timedelta(hours=3))


def _parse_russian_date(date_str: str) -> datetime | None:
    if not date_str:
        return None
    m = re.match(r"(\d{2})\.(\d{2})\.(\d{4})(?:\s+(\d{2}):(\d{2}))?", date_str.strip())
    if not m:
        return None
    try:
        day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hour = int(m.group(4)) if m.group(4) else 0
        minute = int(m.group(5)) if m.group(5) else 0
        return datetime(year, month, day, hour, minute, tzinfo=_MSK)
    except ValueError:
        return None


def _days_until(deadline_str: str) -> int | None:
    """Сколько дней до дедлайна (целых)."""
    dt = _parse_russian_date(deadline_str)
    if not dt:
        return None
    now = datetime.now(timezone.utc)
    delta = dt - now
    return delta.days


def _enqueue_failed(subject: str, body: str) -> None:
    with _queue_lock:
        _failed_queue.append({
            "subject": subject,
            "body": body,
            "attempts": 0,
            "next_retry": datetime.now(timezone.utc) + timedelta(minutes=_RETRY_DELAYS[0]),
        })
    log.info("Email queued for retry: %s", subject)


def _send_email(subject: str, body: str) -> bool:
    cfg = _smtp_config()
    if not all([cfg["host"], cfg["user"], cfg["password"], cfg["notify"]]):
        log.debug("SMTP not configured, skipping email")
        return False
    try:
        msg = MIMEText(body, "plain", "utf-8")
        msg["Subject"] = subject
        msg["From"] = cfg["from"] or cfg["user"]
        msg["To"] = cfg["notify"]

        with smtplib.SMTP(cfg["host"], cfg["port"], timeout=15) as server:
            server.starttls()
            server.login(cfg["user"], cfg["password"])
            server.sendmail(msg["From"], [cfg["notify"]], msg.as_string())
        log.info("Email sent: %s", subject)
        return True
    except Exception as exc:
        log.warning("Failed to send email: %s", exc)
        _enqueue_failed(subject, body)
        return False


def retry_failed_emails() -> None:
    """Переотправляет неудачные письма из очереди с exponential backoff."""
    now = datetime.now(timezone.utc)
    with _queue_lock:
        pending = [e for e in _failed_queue if e["next_retry"] <= now]
        for entry in pending:
            _failed_queue.remove(entry)
    if not pending:
        return

    for entry in pending:
        if _send_email(entry["subject"], entry["body"]):
            continue
        # Still failed — re-queue if retries left
        entry["attempts"] += 1
        if entry["attempts"] >= _MAX_RETRIES:
            log.warning(
                "Giving up on email after %d retries: %s",
                entry["attempts"],
                entry["subject"],
            )
            continue
        delay = _RETRY_DELAYS[min(entry["attempts"], len(_RETRY_DELAYS) - 1)]
        entry["next_retry"] = now + timedelta(minutes=delay)
        with _queue_lock:
            _failed_queue.append(entry)
        log.info(
            "Email re-queued (attempt %d, next in %d min): %s",
            entry["attempts"],
            delay,
            entry["subject"],
        )


def check_deadlines() -> None:
    """Проверяет дедлайны и шлёт уведомления."""
    tenders = db.list_tenders()
    urgent = []  # ≤1 день
    soon = []    # 2–3 дня

    for t in tenders:
        if t.get("status") in ("Завершено", "Отказ", "Проиграл"):
            continue
        days = _days_until(t.get("deadline", ""))
        if days is None:
            continue
        if days <= 1:
            urgent.append(t)
        elif 2 <= days <= 3:
            soon.append(t)

    if not urgent and not soon:
        return

    lines = ["МосПоставка — уведомление о дедлайнах", "=" * 40]
    if urgent:
        lines.append(f"\nСРОЧНО (≤1 день) — {len(urgent)} тендер(ов):")
        for t in urgent:
            lines.append(f"  • {t['title'] or t['reg_number']} — дедлайн: {t['deadline']}")
    if soon:
        lines.append(f"\nВнимание (2–3 дня) — {len(soon)} тендер(ов):")
        for t in soon:
            lines.append(f"  • {t['title'] or t['reg_number']} — дедлайн: {t['deadline']}")
    lines.append("\nОткрыть приложение: МосПоставка помогатор")

    subject = f"МосПоставка: {len(urgent)} срочных + {len(soon)} скорых дедлайнов"
    _send_email(subject, "\n".join(lines))


def start_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        return
    _scheduler = BackgroundScheduler()
    _apply_schedule()
    _scheduler.start()
    log.info("Notification scheduler started")


def _apply_schedule() -> None:
    """Применяет текущее расписание из настроек БД."""
    if not _scheduler:
        return

    # Удаляем старые задачи
    for job_id in ("deadlines", "auto_search", "email_retry"):
        try:
            _scheduler.remove_job(job_id)
        except Exception:
            pass

    # Retry failed emails every 15 minutes
    _scheduler.add_job(retry_failed_emails, "cron", minute="*/15", id="email_retry")

    # Проверка дедлайнов каждые 6 часов
    _scheduler.add_job(check_deadlines, "cron", hour="8,14,20", minute=0, id="deadlines")

    # Автопоиск если включен
    if db.get_setting("auto_search_enabled", "1") == "1":
        hour = int(db.get_setting("auto_search_hour", "9") or "9")
        _scheduler.add_job(auto_search.auto_search, "cron", hour=hour, minute=0, id="auto_search")
        log.info("Auto-search scheduled at %02d:00", hour)


def reload_settings() -> None:
    """Перезагружает расписание при изменении настроек."""
    global _scheduler
    if _scheduler:
        _apply_schedule()
        log.info("Scheduler reloaded from DB settings")


def shutdown_scheduler() -> None:
    global _scheduler
    if _scheduler:
        _scheduler.shutdown(wait=False)
        _scheduler = None
        log.info("Notification scheduler stopped")
