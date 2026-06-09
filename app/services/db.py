"""SQLite-хранилище: мои тендеры, каталог товаров, трекер 60М."""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from app.services.paths import db_path

DB_PATH = db_path()
_thread_local = threading.local()


def _conn() -> sqlite3.Connection:
    """Возвращает соединение SQLite с row_factory. Использует thread-local для reuse."""
    conn = getattr(_thread_local, "db_conn", None)
    if conn is not None:
        try:
            conn.execute("SELECT 1")
        except sqlite3.ProgrammingError:
            conn = None
    if conn is None:
        conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        _thread_local.db_conn = conn
    return conn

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


def _migrate_tenders(conn: sqlite3.Connection) -> None:
    """Добавляем новые колонки без потери данных (ALTER TABLE)."""
    existing = {r[1] for r in conn.execute("PRAGMA table_info(tenders)")}
    migrations = {
        "ai_analysis": "ALTER TABLE tenders ADD COLUMN ai_analysis TEXT DEFAULT ''",
        "risk_score": "ALTER TABLE tenders ADD COLUMN risk_score INTEGER DEFAULT 0",
        "next_action": "ALTER TABLE tenders ADD COLUMN next_action TEXT DEFAULT ''",
        "law": "ALTER TABLE tenders ADD COLUMN law TEXT DEFAULT ''",
        "okpd2": "ALTER TABLE tenders ADD COLUMN okpd2 TEXT DEFAULT ''",
        "attachments": "ALTER TABLE tenders ADD COLUMN attachments TEXT DEFAULT ''",
        "source": "ALTER TABLE tenders ADD COLUMN source TEXT DEFAULT ''",
        "raw_url": "ALTER TABLE tenders ADD COLUMN raw_url TEXT DEFAULT ''",
        "calc_strategy": "ALTER TABLE tenders ADD COLUMN calc_strategy TEXT DEFAULT ''",
        "decision_reason": "ALTER TABLE tenders ADD COLUMN decision_reason TEXT DEFAULT ''",
        "close_reason": "ALTER TABLE tenders ADD COLUMN close_reason TEXT DEFAULT ''",
        "economic_score": "ALTER TABLE tenders ADD COLUMN economic_score INTEGER DEFAULT 0",
        "ai_verdict": "ALTER TABLE tenders ADD COLUMN ai_verdict TEXT DEFAULT ''",
        "last_ai_at": "ALTER TABLE tenders ADD COLUMN last_ai_at TEXT DEFAULT ''",
    }
    for col, sql in migrations.items():
        if col not in existing:
            conn.execute(sql)


def _migrate_users(conn: sqlite3.Connection) -> None:
    """Добавляем must_change_password если отсутствует."""
    existing = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
    if "must_change_password" not in existing:
        conn.execute("ALTER TABLE users ADD COLUMN must_change_password INTEGER DEFAULT 0")


def init_db() -> None:
    conn = _conn()
    try:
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
                regime TEXT DEFAULT 'usn_income',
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

            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                full_name TEXT DEFAULT '',
                is_admin INTEGER DEFAULT 0,
                must_change_password INTEGER DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS search_queries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                query TEXT NOT NULL,
                is_active INTEGER DEFAULT 1,
                last_run_at TEXT DEFAULT '',
                found_count INTEGER DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT DEFAULT '',
                updated_at TEXT DEFAULT (datetime('now'))
            );

            CREATE INDEX IF NOT EXISTS idx_tenders_status ON tenders(status);
            CREATE INDEX IF NOT EXISTS idx_revenue_year ON revenue_tracker(year);
        """)
        _migrate_tenders(conn)
        _migrate_users(conn)
        conn.commit()
    finally:
        conn.close()


def _ensure_default_admin(password_hash_func) -> None:
    """Если в БД нет пользователей — создаёт admin/admin с флагом смены пароля."""
    conn = _conn()
    try:
        row = conn.execute("SELECT id FROM users LIMIT 1").fetchone()
        if row:
            return
        from app.routers import auth
        conn.execute(
            "INSERT INTO users (username, password_hash, full_name, is_admin, must_change_password) VALUES (?,?,?,?,?)",
            ("admin", password_hash_func("ip9wwaa"), "Администратор", 1, 0),
        )
        conn.commit()
    finally:
        conn.close()


init_db()

# Инициализируем настройки по умолчанию
_settings_conn = sqlite3.connect(str(DB_PATH))
_settings_conn.execute("""CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT DEFAULT '',
    updated_at TEXT DEFAULT (datetime('now'))
)""")
defaults = {
    "auto_search_enabled": "1",
    "auto_search_hour": "9",
    "smtp_host": "",
    "smtp_port": "587",
    "smtp_user": "",
    "smtp_password": "",
    "smtp_from": "",
    "notify_email": "",
}
for k, v in defaults.items():
    _settings_conn.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES (?, ?)", (k, v))
_settings_conn.commit()
_settings_conn.close()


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
        regime = notice.get("regime", "usn_income") or "usn_income"
        import json
        okpd2 = ",".join(notice.get("okpd2") or [])
        attachments = json.dumps(notice.get("attachments") or [], ensure_ascii=False)
        law = notice.get("law", "")
        source = notice.get("source", "")
        raw_url = notice.get("raw_url", "")
        if row:
            conn.execute(
                """UPDATE tenders SET title=?, customer_name=?, customer_inn=?,
                   nmck=?, deadline=?, law=?, okpd2=?, attachments=?, source=?, raw_url=?,
                   updated_at=datetime('now') WHERE id=?""",
                (
                    notice.get("title", ""),
                    notice.get("customer_name", ""),
                    notice.get("customer_inn", ""),
                    notice.get("nmck", 0),
                    notice.get("deadline_date", ""),
                    law, okpd2, attachments, source, raw_url,
                    row["id"],
                ),
            )
            conn.commit()
            return row["id"]
        cur = conn.execute(
            """INSERT INTO tenders (reg_number, title, customer_name, customer_inn,
               nmck, deadline, bid_price, cost, logistics, other_expenses,
               discount_pct, regime, status, law, okpd2, attachments, source, raw_url,
               calc_strategy, decision_reason, close_reason, economic_score, ai_verdict, last_ai_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                reg_number,
                notice.get("title", ""),
                notice.get("customer_name", ""),
                notice.get("customer_inn", ""),
                notice.get("nmck", 0),
                notice.get("deadline_date", ""),
                bid_price, cost, logistics, other_expenses, discount_pct, regime,
                "Найдена",
                law, okpd2, attachments, source, raw_url,
                "", "", "", 0, "", "",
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


def update_tender_status(tender_id: int, status: str, reason: str | None = None) -> None:
    if status not in STATUS_ORDER:
        return
    conn = _conn()
    try:
        if reason:
            if status in ("Отказ",):
                conn.execute(
                    "UPDATE tenders SET status=?, decision_reason=?, updated_at=datetime('now') WHERE id=?",
                    (status, reason, tender_id),
                )
            elif status in ("Завершено", "Проиграл"):
                conn.execute(
                    "UPDATE tenders SET status=?, close_reason=?, updated_at=datetime('now') WHERE id=?",
                    (status, reason, tender_id),
                )
            else:
                conn.execute(
                    "UPDATE tenders SET status=?, updated_at=datetime('now') WHERE id=?",
                    (status, tender_id),
                )
        else:
            conn.execute(
                "UPDATE tenders SET status=?, updated_at=datetime('now') WHERE id=?",
                (status, tender_id),
            )
        conn.commit()
    finally:
        conn.close()


def update_tender_economics(tender_id: int, **kwargs) -> None:
    allowed = {"bid_price", "cost", "logistics", "other_expenses", "discount_pct", "regime", "notes", "calc_strategy", "economic_score", "ai_analysis", "risk_score", "next_action"}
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


def update_tender_ai_decision(
    tender_id: int,
    *,
    ai_verdict: str = "",
    last_ai_at: str = "",
    decision_reason: str = "",
) -> None:
    conn = _conn()
    try:
        conn.execute(
            """UPDATE tenders SET
               ai_verdict=?, last_ai_at=?, decision_reason=?,
               updated_at=datetime('now') WHERE id=?""",
            (ai_verdict, last_ai_at, decision_reason, tender_id),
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


def get_user_by_username(username: str) -> dict | None:
    conn = _conn()
    try:
        row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def create_user(username: str, password_hash: str, full_name: str = "", is_admin: int = 0, must_change_password: int = 0) -> int:
    conn = _conn()
    try:
        cur = conn.execute(
            "INSERT INTO users (username, password_hash, full_name, is_admin, must_change_password) VALUES (?,?,?,?,?)",
            (username, password_hash, full_name, is_admin, must_change_password),
        )
        conn.commit()
        return cur.lastrowid
    except sqlite3.IntegrityError:
        return -1
    finally:
        conn.close()


def set_password_changed(user_id: int) -> None:
    conn = _conn()
    try:
        conn.execute(
            "UPDATE users SET must_change_password=0 WHERE id=?",
            (user_id,),
        )
        conn.commit()
    finally:
        conn.close()


def update_user_password(user_id: int, password_hash: str) -> None:
    conn = _conn()
    try:
        conn.execute(
            "UPDATE users SET password_hash=? WHERE id=?",
            (password_hash, user_id),
        )
        conn.commit()
    finally:
        conn.close()


def list_users() -> list[dict]:
    conn = _conn()
    try:
        rows = conn.execute("SELECT id, username, full_name, is_admin, must_change_password, created_at FROM users ORDER BY id").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def delete_user(user_id: int) -> None:
    conn = _conn()
    try:
        conn.execute("DELETE FROM users WHERE id=?", (user_id,))
        conn.commit()
    finally:
        conn.close()



def get_setting(key: str, default: str = "") -> str:
    conn = _conn()
    try:
        row = conn.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default
    finally:
        conn.close()


def set_setting(key: str, value: str) -> None:
    conn = _conn()
    try:
        conn.execute(
            "INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, datetime('now')) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=datetime('now')",
            (key, value),
        )
        conn.commit()
    finally:
        conn.close()


def get_all_settings() -> dict[str, str]:
    conn = _conn()
    try:
        rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
        return {r["key"]: r["value"] for r in rows}
    finally:
        conn.close()


def list_search_queries(active_only: bool = False) -> list[dict]:
    conn = _conn()
    try:
        sql = "SELECT * FROM search_queries"
        params = ()
        if active_only:
            sql += " WHERE is_active=1"
        rows = conn.execute(sql + " ORDER BY created_at DESC", params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def add_search_query(query: str) -> int:
    conn = _conn()
    try:
        cur = conn.execute(
            "INSERT INTO search_queries (query, is_active) VALUES (?, 1)",
            (query.strip(),),
        )
        conn.commit()
        return cur.lastrowid
    except sqlite3.IntegrityError:
        return -1
    finally:
        conn.close()


def toggle_search_query(query_id: int) -> None:
    conn = _conn()
    try:
        conn.execute(
            "UPDATE search_queries SET is_active = CASE WHEN is_active=1 THEN 0 ELSE 1 END WHERE id=?",
            (query_id,),
        )
        conn.commit()
    finally:
        conn.close()


def delete_search_query(query_id: int) -> None:
    conn = _conn()
    try:
        conn.execute("DELETE FROM search_queries WHERE id=?", (query_id,))
        conn.commit()
    finally:
        conn.close()


def update_search_query_stats(query_id: int, found: int) -> None:
    conn = _conn()
    try:
        conn.execute(
            "UPDATE search_queries SET last_run_at=datetime('now'), found_count=? WHERE id=?",
            (found, query_id),
        )
        conn.commit()
    finally:
        conn.close()
