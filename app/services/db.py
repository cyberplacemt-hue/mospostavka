"""База данных SQLite для хранения извещений (pipeline)."""
from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path
from typing import Any

DB_PATH = Path(__file__).resolve().parent.parent.parent / "tender_cockpit.db"

STATUS_ORDER = {
    "new": 0,
    "analyzing": 1,
    "ai_done": 2,
    "calculating": 3,
    "done": 4,
    "error": 5,
}

log = logging.getLogger(__name__)


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db() -> None:
    conn = _conn()
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS notices (
                reg_number   TEXT PRIMARY KEY,
                title        TEXT,
                customer_name TEXT,
                customer_inn TEXT,
                nmck         REAL,
                law          TEXT,
                status       TEXT NOT NULL DEFAULT 'new',
                year         INTEGER,
                payload      TEXT,
                ai_result    TEXT,
                calc_result  TEXT,
                created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_notices_status
            ON notices(status)
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_notices_year
            ON notices(year)
        """)
        conn.commit()
    finally:
        conn.close()


def upsert_notice(notice: dict) -> None:
    reg_number = (notice.get("reg_number") or "").strip()
    if not reg_number:
        return
    year = _extract_year(notice)
    payload = json.dumps(notice, ensure_ascii=False, default=str)
    conn = _conn()
    try:
        existing = conn.execute(
            "SELECT 1 FROM notices WHERE reg_number = ?", (reg_number,)
        ).fetchone()
        if existing:
            conn.execute("""
                UPDATE notices SET
                    title = ?, customer_name = ?, customer_inn = ?,
                    nmck = ?, law = ?, year = ?, payload = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE reg_number = ?
            """, (
                notice.get("title", ""),
                notice.get("customer_name", ""),
                notice.get("customer_inn", ""),
                notice.get("nmck", 0),
                notice.get("law", ""),
                year,
                payload,
                reg_number,
            ))
            conn.commit()
        else:
            conn.execute("""
                INSERT INTO notices (reg_number, title, customer_name,
                    customer_inn, nmck, law, status, year, payload)
                VALUES (?, ?, ?, ?, ?, ?, 'new', ?, ?)
            """, (
                reg_number,
                notice.get("title", ""),
                notice.get("customer_name", ""),
                notice.get("customer_inn", ""),
                notice.get("nmck", 0),
                notice.get("law", ""),
                year,
                payload,
            ))
            conn.commit()
    finally:
        conn.close()


def get_notice(reg_number: str) -> dict | None:
    reg_number = (reg_number or "").strip()
    if not reg_number:
        return -1
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT * FROM notices WHERE reg_number = ?", (reg_number,)
        ).fetchone()
        if not row:
            return None
        return dict(row)
    finally:
        conn.close()


def update_status(reg_number: str, status: str, **kwargs: Any) -> None:
    if status not in STATUS_ORDER:
        raise ValueError(f"Invalid status: {status}")
    reg_number = (reg_number or "").strip()
    if not reg_number:
        return
    sets = ["status = ?", "updated_at = CURRENT_TIMESTAMP"]
    vals: list[Any] = [status]
    for key in ("ai_result", "calc_result"):
        if key in kwargs:
            sets.append(f"{key} = ?")
            vals.append(json.dumps(kwargs[key], ensure_ascii=False, default=str) if kwargs[key] else None)
    vals.append(reg_number)
    conn = _conn()
    try:
        conn.execute(
            f"UPDATE notices SET {', '.join(sets)} WHERE reg_number = ?",
            vals,
        )
        conn.commit()
    finally:
        conn.close()


def list_notices(
    status: str | None = None,
    year: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[dict]:
    conn = _conn()
    try:
        where_parts: list[str] = []
        params: list[Any] = []
        if status:
            where_parts.append("status = ?")
            params.append(status)
        if year:
            where_parts.append("year = ?")
            params.append(year)
        where_clause = (" WHERE " + " AND ".join(where_parts)) if where_parts else ""
        order_clause = (
            f" ORDER BY CASE status "
            + " ".join(f"WHEN ? THEN {v}" for v in range(len(STATUS_ORDER)))
            + " ELSE 99 END, updated_at DESC"
        )
        order_params = list(STATUS_ORDER.keys())
        rows = conn.execute(
            f"SELECT * FROM notices{where_clause}{order_clause} LIMIT ? OFFSET ?",
            params + order_params + [limit, offset],
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def delete_notice(reg_number: str) -> bool:
    reg_number = (reg_number or "").strip()
    if not reg_number:
        return False
    conn = _conn()
    try:
        cursor = conn.execute(
            "DELETE FROM notices WHERE reg_number = ?", (reg_number,)
        )
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def count_notices(status: str | None = None) -> int:
    conn = _conn()
    try:
        if status:
            row = conn.execute(
                "SELECT COUNT(*) as cnt FROM notices WHERE status = ?",
                (status,),
            ).fetchone()
        else:
            row = conn.execute("SELECT COUNT(*) as cnt FROM notices").fetchone()
        return row["cnt"] if row else 0
    finally:
        conn.close()


def _extract_year(notice: dict) -> int | None:
    for key in ("publish_date", "deadline_date"):
        val = notice.get(key, "")
        if val and len(val) >= 4:
            try:
                return int(val[-4:])
            except (ValueError, TypeError):
                continue
    return None
