"""Настройки: автопоиск, SMTP, GigaChat, ключевые слова."""
from __future__ import annotations

import asyncio
import os
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.routers.auth import get_current_user
from app.services import db

router = APIRouter(tags=["settings"])


def _mask(s: str) -> str:
    if not s:
        return ""
    if len(s) <= 8:
        return "****"
    return s[:4] + "****" + s[-4:]


@router.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request, user: Annotated[dict, Depends(get_current_user)]):
    from app.template_engine import templates
    queries = db.list_search_queries()
    settings = db.get_all_settings()
    crypto = {}
    try:
        from app.services import stunnel_manager
        crypto = await asyncio.to_thread(stunnel_manager.check_crypto_pro)
    except Exception:
        pass
    return templates.TemplateResponse(
        "settings.html",
        {
            "request": request,
            "queries": queries,
            "settings": settings,
            "user": user,
            "gigachat_auth_key": _mask(os.getenv("GIGACHAT_AUTH_KEY", "")),
            "gigachat_client_id": _mask(os.getenv("GIGACHAT_CLIENT_ID", "")),
            "gigachat_client_secret": _mask(os.getenv("GIGACHAT_CLIENT_SECRET", "")),
            "eis_token": _mask(os.getenv("EIS_TOKEN", "")),
            "stunnel_path": os.getenv("STUNNEL_PATH", "") or db.get_setting("stunnel_path", ""),
            "stunnel_running": crypto.get("installed", False) and _stunnel_port_open(),
            "crypto_installed": crypto.get("installed", False),
            "cpsspi_ok": crypto.get("cpsspi_ok", False),
            "cpsspi_need_install": crypto.get("cpsspi_need_install", False),
            "gost_need_reboot": (crypto.get("gost_priority") != "FIRST" or not crypto.get("cpsspi_ok", False)) and crypto.get("installed", False),
            "eis_use_stunnel": db.get_setting("eis_use_stunnel", "0") == "1",
        },
    )


def _stunnel_port_open() -> bool:
    import socket
    try:
        with socket.create_connection(("127.0.0.1", 8080), timeout=0.3):
            return True
    except (OSError, ConnectionRefusedError):
        return False


@router.post("/settings/queries/add")
async def add_query(user: Annotated[dict, Depends(get_current_user)], query: Annotated[str, Form()]):
    if query.strip():
        db.add_search_query(query.strip())
    return RedirectResponse(url="/settings", status_code=303)


@router.post("/settings/queries/toggle/{query_id}")
async def toggle_query(user: Annotated[dict, Depends(get_current_user)], query_id: int):
    db.toggle_search_query(query_id)
    return RedirectResponse(url="/settings", status_code=303)


@router.post("/settings/queries/delete/{query_id}")
async def delete_query(user: Annotated[dict, Depends(get_current_user)], query_id: int):
    db.delete_search_query(query_id)
    return RedirectResponse(url="/settings", status_code=303)


@router.post("/settings/save")
async def save_settings(
    user: Annotated[dict, Depends(get_current_user)],
    auto_search_enabled: Annotated[str, Form()] = "0",
    auto_search_hour: Annotated[str, Form()] = "9",
    smtp_host: Annotated[str, Form()] = "",
    smtp_port: Annotated[str, Form()] = "587",
    smtp_user: Annotated[str, Form()] = "",
    smtp_password: Annotated[str, Form()] = "",
    smtp_from: Annotated[str, Form()] = "",
    notify_email: Annotated[str, Form()] = "",
):
    db.set_setting("auto_search_enabled", "1" if auto_search_enabled == "on" else "0")
    db.set_setting("auto_search_hour", auto_search_hour)
    db.set_setting("smtp_host", smtp_host.strip())
    db.set_setting("smtp_port", smtp_port.strip())
    db.set_setting("smtp_user", smtp_user.strip())
    db.set_setting("smtp_password", smtp_password.strip())
    db.set_setting("smtp_from", smtp_from.strip() or smtp_user.strip())
    db.set_setting("notify_email", notify_email.strip())

    # Update running scheduler
    from app.services import notifications
    notifications.reload_settings()

    return RedirectResponse(url="/settings?success=1", status_code=303)
