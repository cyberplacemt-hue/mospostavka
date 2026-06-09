"""Аутентификация: логин/пароль через сессии (cookie)."""
from __future__ import annotations

import logging
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from passlib.context import CryptContext

from app.services import db

log = logging.getLogger(__name__)

router = APIRouter(tags=["auth"])
pwd_ctx = CryptContext(schemes=["bcrypt"], deprecated="auto")

SESSION_SECRET = os.getenv("SESSION_SECRET", "").strip() or secrets.token_urlsafe(32)
SESSION_COOKIE = "session_id"
SESSION_TTL_HOURS = 48

_sessions: dict[str, dict] = {}

_FAILED_LOGINS: dict[str, list[float]] = {}
_MAX_FAILED_ATTEMPTS = 5
_LOCKOUT_SECONDS = 300


def _safe_redirect_url(url: str) -> str:
    if not url:
        return "/"
    if not url.startswith("/") or url.startswith("//"):
        return "/"
    try:
        from urllib.parse import urlparse
        parsed = urlparse(url)
        if parsed.scheme or parsed.netloc:
            return "/"
    except Exception:
        return "/"
    return url


def _check_brute_force(client_ip: str) -> bool:
    now = datetime.now(timezone.utc).timestamp()
    attempts = _FAILED_LOGINS.get(client_ip, [])
    attempts = [t for t in attempts if now - t < _LOCKOUT_SECONDS]
    _FAILED_LOGINS[client_ip] = attempts
    return len(attempts) < _MAX_FAILED_ATTEMPTS


def _record_failed_login(client_ip: str) -> None:
    now = datetime.now(timezone.utc).timestamp()
    _FAILED_LOGINS.setdefault(client_ip, []).append(now)


def reset_brute_force(client_ip: str = "") -> None:
    if client_ip:
        _FAILED_LOGINS.pop(client_ip, None)
    else:
        _FAILED_LOGINS.clear()


def _hash(password: str) -> str:
    try:
        return pwd_ctx.hash(password)
    except Exception as exc:
        log.warning("bcrypt hash failed, using fallback: %s", exc)
        import hashlib, base64
        return "$fallback$" + base64.b64encode(hashlib.sha256(password.encode()).digest()).decode()


def _verify(password: str, hashed: str) -> bool:
    if hashed.startswith("$fallback$"):
        import hashlib, base64
        expected = "$fallback$" + base64.b64encode(hashlib.sha256(password.encode()).digest()).decode()
        return expected == hashed
    try:
        return pwd_ctx.verify(password, hashed)
    except Exception as exc:
        log.warning("bcrypt verify failed, trying fallback: %s", exc)
        import hashlib, base64
        expected = "$fallback$" + base64.b64encode(hashlib.sha256(password.encode()).digest()).decode()
        return expected == hashed


def _make_session(user_id: int, username: str, is_admin: bool) -> str:
    sid = secrets.token_urlsafe(32)
    _sessions[sid] = {
        "user_id": user_id,
        "username": username,
        "is_admin": is_admin,
        "expires": datetime.now(timezone.utc) + timedelta(hours=SESSION_TTL_HOURS),
    }
    return sid


def _get_session(request: Request) -> dict | None:
    sid = request.cookies.get(SESSION_COOKIE)
    if not sid:
        return None
    sess = _sessions.get(sid)
    if not sess:
        return None
    if datetime.now(timezone.utc) > sess["expires"]:
        _sessions.pop(sid, None)
        return None
    return sess


def get_current_user(request: Request) -> dict:
    sess = _get_session(request)
    if not sess:
        raise HTTPException(status_code=401, detail="Требуется вход")
    return sess


def require_admin(request: Request) -> dict:
    sess = get_current_user(request)
    if not sess.get("is_admin"):
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    return sess


def _login_redirect() -> RedirectResponse:
    resp = RedirectResponse(url="/auth/login", status_code=303)
    return resp


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, error: str = ""):
    from app.template_engine import templates
    next_url = request.query_params.get("next", "")
    return templates.TemplateResponse("login.html", {"request": request, "error": error, "next_url": next_url})


@router.post("/login")
async def login_post(request: Request, response: Response, username: Annotated[str, Form()], password: Annotated[str, Form()], next: Annotated[str, Form()] = ""):
    client_ip = request.client.host if request.client else "unknown"
    if not _check_brute_force(client_ip):
        log.warning("Brute-force lockout for IP %s", client_ip)
        return RedirectResponse(url="/auth/login?error=Слишком+много+попыток.+Подождите+5+минут.", status_code=303)

    user = db.get_user_by_username(username.strip().lower())
    if not user or not _verify(password, user["password_hash"]):
        _record_failed_login(client_ip)
        log.warning("Failed login for %s from %s", username, client_ip)
        return RedirectResponse(url="/auth/login?error=Неверный+логин+или+пароль", status_code=303)

    sid = _make_session(user["id"], user["username"], bool(user["is_admin"]))
    log.info("Login success: %s from %s", user["username"], client_ip)
    redirect_url = _safe_redirect_url(next)
    resp = RedirectResponse(url=redirect_url, status_code=303)
    resp.set_cookie(SESSION_COOKIE, sid, httponly=True, max_age=SESSION_TTL_HOURS * 3600, samesite="lax", secure=os.getenv("HTTPS", "") == "1")
    return resp


@router.post("/logout")
async def logout(request: Request):
    sid = request.cookies.get(SESSION_COOKIE)
    sess = _sessions.pop(sid, None) if sid else None
    client_ip = request.client.host if request.client else "unknown"
    if sess:
        log.info("Logout: %s from %s", sess.get("username"), client_ip)
    resp = RedirectResponse(url="/auth/login", status_code=303)
    resp.delete_cookie(SESSION_COOKIE)
    return resp


@router.get("/setup", response_class=HTMLResponse)
async def setup_page(request: Request):
    """Страница первоначальной настройки — создаёт админа если пользователей нет."""
    from app.template_engine import templates
    users = db.list_users()
    if users:
        return RedirectResponse(url="/", status_code=303)
    return templates.TemplateResponse("setup.html", {"request": request})


@router.post("/setup")
async def setup_post(username: Annotated[str, Form()], password: Annotated[str, Form()], full_name: Annotated[str, Form()] = ""):
    users = db.list_users()
    if users:
        raise HTTPException(status_code=403, detail="Уже настроено")
    if len(password) < 6:
        return RedirectResponse(url="/auth/setup?error=Пароль+минимум+6+символов", status_code=303)
    uid = db.create_user(username.strip().lower(), _hash(password), full_name, is_admin=1)
    if uid < 0:
        return RedirectResponse(url="/auth/setup?error=Имя+пользователя+занято", status_code=303)
    return RedirectResponse(url="/auth/login", status_code=303)


@router.get("/users", response_class=HTMLResponse)
async def users_page(request: Request, admin: Annotated[dict, Depends(require_admin)]):
    from app.template_engine import templates
    users = db.list_users()
    return templates.TemplateResponse("users.html", {"request": request, "users": users})


@router.post("/users/add")
async def add_user(
    request: Request,
    admin: Annotated[dict, Depends(require_admin)],
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
    full_name: Annotated[str, Form()] = "",
):
    if len(password) < 6:
        return RedirectResponse(url="/auth/users?error=Пароль+минимум+6+символов", status_code=303)
    uid = db.create_user(username.strip().lower(), _hash(password), full_name, is_admin=0)
    if uid < 0:
        return RedirectResponse(url="/auth/users?error=Имя+пользователя+занято", status_code=303)
    return RedirectResponse(url="/auth/users", status_code=303)


@router.get("/change-password", response_class=HTMLResponse)
async def change_password_page(request: Request, user: Annotated[dict, Depends(get_current_user)]):
    from app.template_engine import templates
    return templates.TemplateResponse("change_password.html", {"request": request, "user": user, "error": request.query_params.get("error", "")})


@router.post("/change-password")
async def change_password_post(
    request: Request,
    user: Annotated[dict, Depends(get_current_user)],
    old_password: Annotated[str, Form()],
    new_password: Annotated[str, Form()],
    confirm_password: Annotated[str, Form()],
):
    if new_password != confirm_password:
        return RedirectResponse(url="/auth/change-password?error=Новые+пароли+не+совпадают", status_code=303)
    if len(new_password) < 6:
        return RedirectResponse(url="/auth/change-password?error=Пароль+минимум+6+символов", status_code=303)

    # Verify old password
    db_user = db.get_user_by_username(user["username"])
    if not db_user or not _verify(old_password, db_user["password_hash"]):
        return RedirectResponse(url="/auth/change-password?error=Старый+пароль+неверен", status_code=303)

    # Update password and clear must_change flag
    db.update_user_password(user["user_id"], _hash(new_password))
    db.set_password_changed(user["user_id"])

    # Sync in-memory session so middleware stops redirecting
    sess = _get_session(request)
    if sess:
        sess["must_change_password"] = False

    client_ip = request.client.host if request.client else "unknown"
    log.info("Password changed: %s from %s", user["username"], client_ip)

    return RedirectResponse(url="/?success=Пароль+изменен", status_code=303)


@router.post("/users/delete/{user_id}")
async def delete_user(request: Request, admin: Annotated[dict, Depends(require_admin)], user_id: int):
    if admin["user_id"] == user_id:
        return RedirectResponse(url="/auth/users?error=Нельзя+удалить+себя", status_code=303)
    db.delete_user(user_id)
    return RedirectResponse(url="/auth/users", status_code=303)
