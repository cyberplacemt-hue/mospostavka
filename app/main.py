"""МосПоставка помогатор — приложение для ИП на АУСН, работающего с госзакупками."""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from collections import defaultdict
from pathlib import Path

from dotenv import load_dotenv

from app.services.paths import app_dir, env_path

_ep = env_path()
load_dotenv(_ep, override=True)

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, Response, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.routers import auth, auto, calculator, contractor, pipeline, search, tz_analyzer, products, revenue, settings
from app.services import db, notifications, telegram_bot
from app.services import auto_search
from app.template_engine import templates

BASE_DIR = Path(__file__).resolve().parent
APP_VERSION = "1.9.0"

import logging.handlers

if not logging.getLogger().handlers:
    _LOG_DIR = app_dir() / "logs"
    _LOG_DIR.mkdir(parents=True, exist_ok=True)
    _log_handlers = [
        logging.handlers.RotatingFileHandler(
            _LOG_DIR / "app.log",
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        ),
    ]
    if sys.stderr is not None:
        _log_handlers.insert(0, logging.StreamHandler())
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-8s %(name)s  %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=_log_handlers,
    )
log = logging.getLogger(__name__)
log.info("MosPostavka %s starting...", APP_VERSION)

app = FastAPI(
    title="МосПоставка помогатор",
    description="Помощник по госзакупкам для ИП и ООО",
    version=APP_VERSION,
    root_path=os.getenv("ROOT_PATH", ""),
)

BASE_URL = os.getenv("ROOT_PATH", "")

app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates.env.globals["base_url"] = BASE_URL

app.include_router(auth.router, prefix="/auth", tags=["auth"])
app.include_router(auto.router, prefix="/auto", tags=["auto"])
app.include_router(tz_analyzer.router, prefix="/tz", tags=["tz"])
app.include_router(contractor.router, prefix="/contractor", tags=["contractor"])
app.include_router(search.router, prefix="/search", tags=["search"])
app.include_router(calculator.router, prefix="/calculator", tags=["calculator"])
app.include_router(pipeline.router, prefix="/pipeline", tags=["pipeline"])
app.include_router(products.router, prefix="/products", tags=["products"])
app.include_router(revenue.router, prefix="/revenue", tags=["revenue"])
app.include_router(settings.router, tags=["settings"])


# Redirect anonymous users to login for HTML pages (except auth and health)
_PUBLIC_PATHS = {"/auth", "/health", "/static", "/api/save-keys", "/api/save-eis-settings", "/api/test-eis", "/api/configure-gost", "/api/external-link", "/api/print-card", "/report"}


@app.middleware("http")
async def no_cache_html(request: Request, call_next):
    resp = await call_next(request)
    ct = resp.headers.get("content-type", "")
    if "text/html" in ct:
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        resp.headers["Pragma"] = "no-cache"
    return resp


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path
    # Public paths skip auth
    if any(path.startswith(p) for p in _PUBLIC_PATHS):
        return await call_next(request)
    # API endpoints return 401 JSON (handled by endpoint or generic exception)
    if path.startswith("/api/"):
        return await call_next(request)

    # Auto-create default admin/admin if no users exist (once per process)
    if not getattr(auth_middleware, '_admin_ensured', False):
        db._ensure_default_admin(auth._hash)
        auth_middleware._admin_ensured = True

    sess = auth._get_session(request)
    request.state.user = sess
    must_change = False
    if sess:
        db_user = db.get_user_by_username(sess["username"])
        must_change = bool(db_user and db_user.get("must_change_password"))
        sess["must_change_password"] = must_change
    request.state.must_change_password = must_change

    # HTMX requests: return HX-Redirect header so HTMX performs full-page redirect
    if request.headers.get("hx-request"):
        if not sess:
            resp = Response(status_code=401)
            resp.headers["HX-Redirect"] = "/auth/login"
            return resp
        if must_change and path != "/auth/change-password" and not path.startswith("/auth/logout"):
            resp = Response(status_code=403)
            resp.headers["HX-Redirect"] = "/auth/change-password"
            return resp
        return await call_next(request)

    # Full HTML requests: server-side redirect
    if not sess:
        if path != "/auth/login":
            next_param = f"?next={path}" if path != "/" else ""
            return RedirectResponse(url=f"/auth/login{next_param}", status_code=303)
    else:
        # Force password change for default admin
        if must_change and path != "/auth/change-password" and not path.startswith("/auth/logout"):
            return RedirectResponse(url="/auth/change-password", status_code=303)
    return await call_next(request)


# Simple in-memory rate limiter (per user/session or IP)
_RATE_LIMIT_STORE: dict[str, list[float]] = defaultdict(list)
_RATE_LIMIT_API_STORE: dict[str, list[float]] = defaultdict(list)
_RATE_LIMIT_WINDOW = 60.0
_RATE_LIMIT_DEFAULT = 60
_RATE_LIMIT_API = 120

@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    path = request.url.path
    if path.startswith("/static") or path.startswith("/health"):
        return await call_next(request)
    client_id = request.client.host if request.client else "unknown"
    sess = auth._get_session(request)
    if sess:
        client_id = f"user:{sess.get('username', 'unknown')}"
    now = time.monotonic()
    is_api = path.startswith("/api/")
    store = _RATE_LIMIT_API_STORE if is_api else _RATE_LIMIT_STORE
    limit = _RATE_LIMIT_API if is_api else _RATE_LIMIT_DEFAULT
    times = store.get(client_id, [])
    times = [t for t in times if now - t < _RATE_LIMIT_WINDOW]
    if len(times) >= limit:
        return JSONResponse(
            {"error": "Слишком много запросов. Подождите минуту."},
            status_code=429,
        )
    times.append(now)
    store[client_id] = times
    return await call_next(request)


# Basic CSRF protection for state-changing requests
@app.middleware("http")
async def csrf_middleware(request: Request, call_next):
    if request.method not in ("POST", "PUT", "DELETE", "PATCH"):
        return await call_next(request)
    # Skip login/setup (no session yet) and public API endpoints
    path = request.url.path
    if path.startswith(("/auth/login", "/auth/setup", "/api/", "/search/")):
        return await call_next(request)
    # For requests with a session, check Origin/Referer matches Host
    host = request.headers.get("host", "")
    origin = request.headers.get("origin", "")
    referer = request.headers.get("referer", "")
    if origin:
        expected = f"http://{host}" if "localhost" in host or "127.0.0.1" in host else f"https://{host}"
        if not origin.startswith(expected):
            log.warning("CSRF blocked: origin %s does not match host %s", origin, host)
            return JSONResponse({"error": "Недопустимый origin"}, status_code=403)
    elif referer:
        if not (referer.startswith(f"http://{host}") or referer.startswith(f"https://{host}")):
            log.warning("CSRF blocked: referer %s does not match host %s", referer, host)
            return JSONResponse({"error": "Недопустимый referer"}, status_code=403)
    # If neither Origin nor Referer present (e.g. some local clients), allow for now
    return await call_next(request)


def _mask_secret(s: str) -> str:
    if not s:
        return ""
    if len(s) <= 8:
        return "****"
    return s[:4] + "****" + s[-4:]


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "version": APP_VERSION,
        },
    )


@app.post("/api/external-link", response_class=JSONResponse)
async def open_external_link(request: Request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False}, status_code=400)
    url = (body.get("url") or "").strip()
    if url and url.startswith(("http://", "https://")):
        import webbrowser
        webbrowser.open(url)
        return {"ok": True}
    return JSONResponse({"ok": False}, status_code=400)


@app.get("/report/{tender_id}", response_class=HTMLResponse)
async def view_report(request: Request, tender_id: int):
    from app.services import db, report_generator
    import json as _json
    tender = await asyncio.to_thread(db.get_tender, tender_id)
    if not tender:
        raise HTTPException(404, "Извещение не найдено")
    ai_data = {}
    try:
        raw = tender.get("ai_analysis", "") or ""
        if raw:
            ai_data = _json.loads(raw)
    except Exception:
        pass
    path = report_generator.generate_report(dict(tender), ai_data)
    return HTMLResponse(content=path.read_text(encoding="utf-8"))


@app.post("/api/print-card", response_class=JSONResponse)
async def print_card(request: Request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False}, status_code=400)
    tender_id = body.get("tender_id")
    if not tender_id:
        return JSONResponse({"ok": False, "error": "no tender_id"}, status_code=400)
    import webbrowser
    report_url = f"http://127.0.0.1:8082/report/{tender_id}"
    webbrowser.open(report_url)
    return {"ok": True}


@app.post("/api/save-keys", response_class=JSONResponse)
async def save_keys(request: Request):
    # Require authentication
    from app.routers.auth import _get_session
    if not _get_session(request):
        return JSONResponse({"ok": False, "error": "Требуется авторизация"}, status_code=401)

    origin = request.headers.get("origin", "")
    host = request.headers.get("host", "")
    if origin and host:
        expected = f"http://{host}" if "localhost" in host or "127.0.0.1" in host else f"https://{host}"
        if not origin.startswith(expected):
            return JSONResponse({"ok": False, "error": "Недопустимый origin"}, status_code=403)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "Невалидный JSON"}, status_code=400)

    auth_key = (body.get("auth_key") or "").strip()
    cid = (body.get("client_id") or "").strip()
    csec = (body.get("client_secret") or "").strip()

    for val, name in [(auth_key, "auth_key"), (cid, "client_id"), (csec, "client_secret")]:
        if any(c in val for c in ("\n", "\r", "\0")):
            return JSONResponse({"ok": False, "error": f"Недопустимый символ в {name}"}, status_code=400)

    from app.services.paths import env_path as _env_path_func
    env_path = _env_path_func()
    env_path.parent.mkdir(parents=True, exist_ok=True)

    lines = []
    if env_path.exists():
        with open(env_path, "r", encoding="utf-8") as f:
            lines = f.readlines()

    keys = {
        "GIGACHAT_AUTH_KEY": auth_key,
        "GIGACHAT_CLIENT_ID": cid,
        "GIGACHAT_CLIENT_SECRET": csec,
    }
    for key, val in keys.items():
        found = False
        for i, line in enumerate(lines):
            if line.strip().startswith(key + "="):
                lines[i] = f"{key}={val}\n"
                found = True
                break
        if not found:
            lines.append(f"{key}={val}\n")

    tmp_path = env_path.with_suffix(".env.tmp")
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.writelines(lines)
        tmp_path.replace(env_path)
    except OSError as exc:
        log.error("Failed to write .env: %s", exc)
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        return JSONResponse({"ok": False, "error": "Ошибка записи .env"}, status_code=500)

    os.environ["GIGACHAT_AUTH_KEY"] = auth_key
    os.environ["GIGACHAT_CLIENT_ID"] = cid
    os.environ["GIGACHAT_CLIENT_SECRET"] = csec

    from app.services import gigachat_ai
    gigachat_ai.update_keys(auth_key, cid, csec)

    return {"ok": True}


@app.post("/api/save-eis-settings", response_class=JSONResponse)
async def save_eis_settings(request: Request):
    from app.routers.auth import _get_session
    if not _get_session(request):
        return JSONResponse({"ok": False, "error": "Требуется авторизация"}, status_code=401)

    origin = request.headers.get("origin", "")
    host = request.headers.get("host", "")
    if origin and host:
        expected = f"http://{host}" if "localhost" in host or "127.0.0.1" in host else f"https://{host}"
        if not origin.startswith(expected):
            return JSONResponse({"ok": False, "error": "Недопустимый origin"}, status_code=403)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "Невалидный JSON"}, status_code=400)

    token = (body.get("eis_token") or "").strip()
    stunnel_path = (body.get("stunnel_path") or "").strip()
    use_eis = body.get("eis_use_stunnel", True)

    for val, name in [(token, "eis_token"), (stunnel_path, "stunnel_path")]:
        if any(c in val for c in ("\n", "\r", "\0")):
            return JSONResponse({"ok": False, "error": f"Недопустимый символ в {name}"}, status_code=400)

    from app.services.paths import env_path as _env_path_func
    env_path = _env_path_func()
    env_path.parent.mkdir(parents=True, exist_ok=True)

    lines = []
    if env_path.exists():
        with open(env_path, "r", encoding="utf-8") as f:
            lines = f.readlines()

    env_keys = {"EIS_TOKEN": token, "STUNNEL_PATH": stunnel_path}
    for key, val in env_keys.items():
        found = False
        for i, line in enumerate(lines):
            if line.strip().startswith(key + "="):
                lines[i] = f"{key}={val}\n"
                found = True
                break
        if not found:
            lines.append(f"{key}={val}\n")

    tmp_path = env_path.with_suffix(".env.tmp")
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.writelines(lines)
        tmp_path.replace(env_path)
    except OSError as exc:
        log.error("Failed to write .env: %s", exc)
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        return JSONResponse({"ok": False, "error": "Ошибка записи .env"}, status_code=500)

    os.environ["EIS_TOKEN"] = token
    os.environ["STUNNEL_PATH"] = stunnel_path

    from app.services import db
    db.set_setting("stunnel_path", stunnel_path)
    db.set_setting("eis_use_stunnel", "1" if use_eis else "0")

    if use_eis:
        from app.services import stunnel_manager
        if not stunnel_manager.is_running():
            started = await asyncio.to_thread(stunnel_manager.start)
            if not started:
                return {"ok": False, "error": "stunnel-msspi не запустился. Проверьте путь и КриптоПро CSP."}

    return {"ok": True}


@app.post("/api/test-eis", response_class=JSONResponse)
async def test_eis_connection(request: Request):
    from app.routers.auth import _get_session
    if not _get_session(request):
        return JSONResponse({"ok": False, "error": "Требуется авторизация"}, status_code=401)

    from app.services import eis_api
    result = await eis_api.test_connection()
    return result


@app.post("/api/configure-gost", response_class=JSONResponse)
async def configure_gost(request: Request):
    from app.routers.auth import _get_session
    if not _get_session(request):
        return JSONResponse({"ok": False, "error": "Требуется авторизация"}, status_code=401)

    from app.services import stunnel_manager
    crypto = stunnel_manager.check_crypto_pro()
    if not crypto.get("installed"):
        return {"ok": False, "error": "КриптоПро CSP не установлен. Установите КриптоПро CSP 5.0+ (бесплатно) с сайта cryptopro.ru", "need_install": True}

    needs_fix = not crypto.get("cpsspi_ok") or crypto.get("gost_priority") != "FIRST" or not crypto.get("security_providers_ok")
    if needs_fix:
        ok = await asyncio.to_thread(stunnel_manager.set_cipher_priority_admin)
        if not ok:
            return {"ok": False, "error": "Не удалось настроить ГОСТ. Подтвердите запрос UAC (права администратора)."}

    new_crypto = stunnel_manager.check_crypto_pro()
    needs_reboot = not new_crypto.get("cpsspi_ok") or new_crypto.get("gost_priority") != "FIRST"
    if needs_reboot:
        return {"ok": True, "message": "ГОСТ настроен. Перезагрузите компьютер для применения.", "need_reboot": True}
    return {"ok": True, "message": "ГОСТ настроен и готов к работе.", "need_reboot": False}


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 404:
        return HTMLResponse(
            '<!doctype html><html lang="ru"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<title>Страница не найдена</title></head><body style="font-family:system-ui,sans-serif;'
            'display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;'
            'background:#f8fafc;color:#0f172a;">'
            '<div style="text-align:center;padding:2rem;">'
            '<h1 style="font-size:4rem;margin:0;color:#0f766e;">404</h1>'
            '<p style="font-size:1.1rem;margin:.5rem 0 1.5rem;">Страница не найдена</p>'
            '<a href="/" style="display:inline-block;padding:.55rem 1rem;background:#0f766e;'
            'color:#fff;text-decoration:none;border-radius:.5rem;font-weight:600;">На главную</a>'
            '</div></body></html>',
            status_code=404,
        )
    # For other HTTP errors, return simple JSON if API, HTML if browser
    accept = request.headers.get("accept", "")
    if "text/html" in accept:
        return HTMLResponse(
            f'<!doctype html><html lang="ru"><head><meta charset="utf-8">'
            f'<title>Ошибка {exc.status_code}</title></head><body style="font-family:system-ui,sans-serif;'
            f'display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;'
            f'background:#f8fafc;color:#0f172a;">'
            f'<div style="text-align:center;padding:2rem;">'
            f'<h1 style="font-size:3rem;margin:0;color:#dc2626;">{exc.status_code}</h1>'
            f'<p style="font-size:1.1rem;margin:.5rem 0 1.5rem;">{exc.detail}</p>'
            f'<a href="/" style="display:inline-block;padding:.55rem 1rem;background:#0f766e;'
            f'color:#fff;text-decoration:none;border-radius:.5rem;font-weight:600;">На главную</a>'
            f'</div></body></html>',
            status_code=exc.status_code,
        )
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception):
    log.exception("Unhandled exception")
    accept = request.headers.get("accept", "")
    if "text/html" in accept:
        return HTMLResponse(
            '<!doctype html><html lang="ru"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<title>Ошибка</title></head><body style="font-family:system-ui,sans-serif;'
            'display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;'
            'background:#f8fafc;color:#0f172a;">'
            '<div style="text-align:center;padding:2rem;">'
            '<h1 style="font-size:3rem;margin:0;color:#dc2626;">500</h1>'
            '<p style="font-size:1.1rem;margin:.5rem 0 1.5rem;">Произошла ошибка. '
            'Попробуйте перезагрузить страницу.</p>'
            '<a href="/" style="display:inline-block;padding:.55rem 1rem;background:#0f766e;'
            'color:#fff;text-decoration:none;border-radius:.5rem;font-weight:600;">На главную</a>'
            '</div></body></html>',
            status_code=500,
        )
    return JSONResponse({"detail": "Ошибка приложения"}, status_code=500)


@app.on_event("startup")
async def on_startup():
    from app.services import stunnel_manager, db
    if db.get_setting("eis_use_stunnel", "0") == "1" and stunnel_manager.is_configured():
        import asyncio
        try:
            started = await asyncio.wait_for(asyncio.to_thread(stunnel_manager.start), timeout=15)
            if not started:
                log.warning("stunnel-msspi failed to start — EIS API unavailable")
        except asyncio.TimeoutError:
            log.warning("stunnel-msspi start timed out — EIS API unavailable")
        except Exception as exc:
            log.warning("stunnel-msspi start error: %s", exc)
    notifications.start_scheduler()
    telegram_bot.start_bot()


@app.on_event("shutdown")
async def on_shutdown():
    try:
        from app.services import stunnel_manager
        stunnel_manager.stop()
    except Exception:
        pass
    notifications.shutdown_scheduler()


@app.get("/health")
async def health():
    return {"status": "ok", "version": APP_VERSION}


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "8082"))
    uvicorn.run("app.main:app", host="127.0.0.1", port=port, reload=False)
