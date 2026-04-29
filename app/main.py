"""МосПоставка помогатор — приложение для ИП на АУСН, работающего с госзакупками."""
from __future__ import annotations

import logging
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.routers import auto, calculator, contractor, pipeline, search, tz_analyzer

BASE_DIR = Path(__file__).resolve().parent
APP_VERSION = "1.3.0"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)

app = FastAPI(
    title="МосПоставка помогатор",
    description="Помощник по госзакупкам для ИП на АУСН",
    version=APP_VERSION,
    root_path=os.getenv("ROOT_PATH", ""),
)

BASE_URL = os.getenv("ROOT_PATH", "")

app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")
templates.env.globals["base_url"] = BASE_URL

app.include_router(auto.router, prefix="/auto", tags=["auto"])
app.include_router(tz_analyzer.router, prefix="/tz", tags=["tz"])
app.include_router(contractor.router, prefix="/contractor", tags=["contractor"])
app.include_router(search.router, prefix="/search", tags=["search"])
app.include_router(calculator.router, prefix="/calculator", tags=["calculator"])
app.include_router(pipeline.router, prefix="/pipeline", tags=["pipeline"])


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
            "gigachat_auth_key": _mask_secret(os.getenv("GIGACHAT_AUTH_KEY", "")),
            "gigachat_client_id": _mask_secret(os.getenv("GIGACHAT_CLIENT_ID", "")),
            "gigachat_client_secret": _mask_secret(os.getenv("GIGACHAT_CLIENT_SECRET", "")),
        },
    )


@app.post("/api/save-keys", response_class=JSONResponse)
async def save_keys(request: Request):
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

    env_path = Path(__file__).resolve().parent.parent / ".env"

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

    from app.services import groq_ai
    groq_ai.update_keys(auth_key, cid, csec)

    return {"ok": True}


@app.get("/health")
async def health():
    return {"status": "ok", "version": APP_VERSION}


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "8080"))
    uvicorn.run("app.main:app", host="127.0.0.1", port=port, reload=False)
