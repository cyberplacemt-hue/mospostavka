"""SQLite-хранилище: мои тендеры, каталог товаров, трекер 60М."""
from __future__ import annotations

import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent.parent / "tender_cockpit.db"

STATUS_ORDER = [
    "Найдена",
    "Анализ",
    "Решение: подаю",
    "Заявка готовится",
    "Заявка подана",
    "Ожидание итогов",
    "Выиграл",
    "Проиграл",
    "Исполнение",
    "Завершено",
    "Отказ",
]

_STATUS_CASE = " CASE status " + " ".join(
    f"WHEN ? THEN {i}" for i in range(len(STATUS_ORDER))
) + " END "


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn


def _migrate_tenders(conn: sqlite3.Connection) -> None:
    """Добавляем новые колонки без потери данных (ALTER TABLE)."""
    existing = {r[1] for r in conn.execute("PRAGMA table_info(tenders)")}
    migrations = {
        "ai_analysis": "ALTER TABLE tenders ADD COLUMN ai_analysis TEXT DEFAULT ''",
        "risk_score": "ALTER TABLE tenders ADD COLUMN risk_score INTEGER DEFAULT 0",
        "next_action": "ALTER TABLE tenders ADD COLUMN next_action TEXT DEFAULT ''",
    }
    for col, sql in migrations.items():
        if col not in existing:
            conn.execute(sql)


def init_db() -> None:
    conn = _conn()
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS tenders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                reg_number TEXT UNIQUE NOT NULL,
                title TEXT DEFAULT '',
                customer_name TEXT DEFAULT '',
                customer_inn TEXT DEFAULT '',
                nmck REAL DEFAULT 0,
                deadline TEXT DEFAULT '',
                status TEXT DEFAULT 'Найдена',
                bid_price REAL DEFAULT 0,
                cost REAL DEFAULT 0,
                logistics REAL DEFAULT 0,
                other_expenses REAL DEFAULT 0,
                discount_pct REAL DEFAULT 5,
                regime TEXT DEFAULT 'income',
                notes TEXT DEFAULT '',
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                okpd2 TEXT DEFAULT '',
                cost_price REAL DEFAULT 0,
                logistics REAL DEFAULT 0,
                notes TEXT DEFAULT '',
                created_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS revenue_tracker (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                year INTEGER NOT NULL,
                source TEXT DEFAULT '',
                amount REAL NOT NULL,
                reg_number TEXT DEFAULT '',
                created_at TEXT DEFAULT (datetime('now'))
            );

            CREATE INDEX IF NOT EXISTS idx_tenders_status ON tenders(status);
            CREATE INDEX IF NOT EXISTS idx_revenue_year ON revenue_tracker(year);
        """)
        _migrate_tenders(conn)
        conn.commit()
    finally:
        conn.close()


init_db()


def save_tender(notice: dict, **kwargs) -> int:
    conn = _conn()
    try:
        reg_number = notice.get("reg_number", "")
        if not reg_number:
            return -1
        row = conn.execute(
            "SELECT id FROM tenders WHERE reg_number=?", (reg_number,)
        ).fetchone()
        bid_price = float(notice.get("bid_price", 0) or 0)
        cost = float(notice.get("cost", 0) or 0)
        logistics = float(notice.get("logistics", 0) or 0)
        other_expenses = float(notice.get("other_expenses", 0) or 0)
        discount_pct = float(notice.get("discount_pct", 5) or 5)
        regime = notice.get("regime", "income") or "income"
        if row:
            existing = dict(conn.execute("SELECT * FROM tenders WHERE id=?", (row["id"],)).fetchone())
            conn.execute(
                """UPDATE tenders SET title=?, customer_name=?, customer_inn=?,
                   nmck=?, deadline=?,
                   updated_at=datetime('now') WHERE id=?""",
                (
                    notice.get("title", ""),
                    notice.get("customer_name", ""),
                    notice.get("customer_inn", ""),
                    notice.get("nmck", 0),
                    notice.get("deadline_date", ""),
                    row["id"],
                ),
            )
            conn.commit()
            return row["id"]
        cur = conn.execute(
            """INSERT INTO tenders (reg_number, title, customer_name, customer_inn,
               nmck, deadline, bid_price, cost, logistics, other_expenses,
               discount_pct, regime, status)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                reg_number,
                notice.get("title", ""),
                notice.get("customer_name", ""),
                notice.get("customer_inn", ""),
                notice.get("nmck", 0),
                notice.get("deadline_date", ""),
                bid_price, cost, logistics, other_expenses, discount_pct, regime,
                "Найдена",
            ),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def list_tenders() -> list[dict]:
    conn = _conn()
    try:
        rows = conn.execute(
            f"SELECT * FROM tenders ORDER BY{_STATUS_CASE}, updated_at DESC",
            STATUS_ORDER,
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def count_by_status() -> dict[str, int]:
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT status, COUNT(*) as c FROM tenders GROUP BY status"
        ).fetchall()
        result = {s: 0 for s in STATUS_ORDER}
        result.update({r["status"]: r["c"] for r in rows})
        return result
    finally:
        conn.close()


def get_tender(tender_id: int) -> dict | None:
    conn = _conn()
    try:
        row = conn.execute("SELECT * FROM tenders WHERE id=?", (tender_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_tender_by_reg(reg_number: str) -> dict | None:
    if not reg_number:
        return None
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT * FROM tenders WHERE reg_number=?", (reg_number,)
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def delete_tender_by_reg(reg_number: str) -> None:
    conn = _conn()
    try:
        conn.execute("DELETE FROM tenders WHERE reg_number=?", (reg_number,))
        conn.commit()
    finally:
        conn.close()


def count_tenders(status: str | None = None) -> int:
    conn = _conn()
    try:
        if status:
            row = conn.execute(
                "SELECT COUNT(*) c FROM tenders WHERE status=?", (status,)
            ).fetchone()
        else:
            row = conn.execute("SELECT COUNT(*) c FROM tenders").fetchone()
        return row["c"] if row else 0
    finally:
        conn.close()


def update_tender_status(tender_id: int, status: str) -> None:
    if status not in STATUS_ORDER:
        return
    conn = _conn()
    try:
        conn.execute(
            "UPDATE tenders SET status=?, updated_at=datetime('now') WHERE id=?",
            (status, tender_id),
        )
        conn.commit()
    finally:
        conn.close()


def update_tender_economics(tender_id: int, **kwargs) -> None:
    allowed = {"bid_price", "cost", "logistics", "other_expenses", "discount_pct", "regime", "notes", "ai_analysis", "risk_score", "next_action"}
    sets = ", ".join(f"{k}=?" for k in kwargs if k in allowed)
    vals = [kwargs[k] for k in kwargs if k in allowed]
    if not sets:
        return
    vals.append(tender_id)
    conn = _conn()
    try:
        conn.execute(f"UPDATE tenders SET {sets}, updated_at=datetime('now') WHERE id=?", vals)
        conn.commit()
    finally:
        conn.close()


def update_tender_ai_analysis(tender_id: int, ai_analysis: str, risk_score: int = 0, next_action: str = "") -> None:
    conn = _conn()
    try:
        conn.execute(
            "UPDATE tenders SET ai_analysis=?, risk_score=?, next_action=?, updated_at=datetime('now') WHERE id=?",
            (ai_analysis, risk_score, next_action, tender_id),
        )
        conn.commit()
    finally:
        conn.close()


def delete_tender(tender_id: int) -> None:
    conn = _conn()
    try:
        conn.execute("DELETE FROM tenders WHERE id=?", (tender_id,))
        conn.commit()
    finally:
        conn.close()


def list_products() -> list[dict]:
    conn = _conn()
    try:
        rows = conn.execute("SELECT * FROM products ORDER BY name").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def add_product(name: str, okpd2: str = "", cost_price: float = 0, logistics: float = 0, notes: str = "") -> int:
    conn = _conn()
    try:
        cur = conn.execute(
            "INSERT INTO products (name, okpd2, cost_price, logistics, notes) VALUES (?,?,?,?,?)",
            (name, okpd2, cost_price, logistics, notes),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def update_product(product_id: int, **kwargs) -> None:
    allowed = {"name", "okpd2", "cost_price", "logistics", "notes"}
    sets = ", ".join(f"{k}=?" for k in kwargs if k in allowed)
    vals = [kwargs[k] for k in kwargs if k in allowed]
    if not sets:
        return
    vals.append(product_id)
    conn = _conn()
    try:
        conn.execute(f"UPDATE products SET {sets} WHERE id=?", vals)
        conn.commit()
    finally:
        conn.close()


def delete_product(product_id: int) -> None:
    conn = _conn()
    try:
        conn.execute("DELETE FROM products WHERE id=?", (product_id,))
        conn.commit()
    finally:
        conn.close()


def add_revenue(year: int, amount: float, source: str = "", reg_number: str = "") -> int:
    conn = _conn()
    try:
        cur = conn.execute(
            "INSERT INTO revenue_tracker (year, amount, source, reg_number) VALUES (?,?,?,?)",
            (year, amount, source, reg_number),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def get_revenue_year(year: int) -> dict:
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT * FROM revenue_tracker WHERE year=? ORDER BY created_at", (year,)
        ).fetchall()
        total = sum(r["amount"] for r in rows)
        return {"year": year, "total": total, "limit": 60_000_000, "entries": [dict(r) for r in rows]}
    finally:
        conn.close()


def delete_revenue(entry_id: int) -> None:
    conn = _conn()
    try:
        conn.execute("DELETE FROM revenue_tracker WHERE id=?", (entry_id,))
        conn.commit()
    finally:
        conn.close()
