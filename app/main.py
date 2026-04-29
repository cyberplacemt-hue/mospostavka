"""МосПоставка помогатор — приложение для ИП на АУСН, работающего с госзакупками.

Модули:
  1. AI-ассистент по техзаданиям (разбор ТЗ через Groq).
  2. Анализ заказчика и конкурентов по ИНН (через clearspending.ru).
  3. Калькулятор маржи и аукционной стратегии для АУСН.
  4. Pipeline — управление списком извещений.
"""
from __future__ import annotations

import logging
import os
import re
import tempfile
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.routers import auto, calculator, contractor, pipeline, search, tz_analyzer

APP_VERSION = "1.1.0"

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
)

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
STATIC_DIR = Path(__file__).resolve().parent / "static"

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

app.include_router(auto.router, prefix="/auto", tags=["auto"])
app.include_router(tz_analyzer.router, prefix="/tz", tags=["tz"])
app.include_router(contractor.router, prefix="/contractor", tags=["contractor"])
app.include_router(search.router, prefix="/search", tags=["search"])
app.include_router(calculator.router, prefix="/calculator", tags=["calculator"])
app.include_router(pipeline.router, prefix="/pipeline", tags=["pipeline"])


def _mask_secret(value: str) -> str:
    if not value or len(value) < 8:
        return "***" if value else ""
    return value[:4] + "****" + value[-4:]


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    clearspending_key = os.getenv("CLEARSPENDING_KEY", "").strip()
    gigachat_client_id = os.getenv("GIGACHAT_CLIENT_ID", "").strip()
    gigachat_client_secret = os.getenv("GIGACHAT_CLIENT_SECRET", "").strip()
    gigachat_scope = os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS").strip()
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "version": APP_VERSION,
            "groq_key_masked": _mask_secret(groq_key),
            "clearspending_key_masked": _mask_secret(clearspending_key),
            "gigachat_client_id_masked": _mask_secret(gigachat_client_id),
            "gigachat_client_secret_masked": _mask_secret(gigachat_client_secret),
            "gigachat_scope": gigachat_scope,
        },
    )


@app.post("/save-keys")
async def save_keys(request: Request):
    form = await request.form()
    groq_key = (form.get("groq_api_key") or "").strip()
    clearspending_key = (form.get("clearspending_key") or "").strip()
    gigachat_client_id = (form.get("gigachat_client_id") or "").strip()
    gigachat_client_secret = (form.get("gigachat_client_secret") or "").strip()
    gigachat_scope = (form.get("gigachat_scope") or "GIGACHAT_API_PERS").strip()

    if not groq_key and not clearspending_key and not gigachat_client_id and not gigachat_client_secret:
        return JSONResponse({"error": "Все поля пусты — нечего сохранять"}, status_code=400)

    env_path = BASE_DIR / ".env"
    lines: list[str] = []
    if env_path.exists():
        lines = env_path.read_text(encoding="utf-8").splitlines()

    keys_map = {
        "GROQ_API_KEY": groq_key,
        "CLEARSPENDING_KEY": clearspending_key,
        "GIGACHAT_CLIENT_ID": gigachat_client_id,
        "GIGACHAT_CLIENT_SECRET": gigachat_client_secret,
        "GIGACHAT_SCOPE": gigachat_scope,
    }

    updated = set()
    new_lines = []
    for line in lines:
        m = re.match(r"^([A-Z_]+)=", line)
        if m and m.group(1) in keys_map:
            key = m.group(1)
            val = keys_map[key]
            if val:
                new_lines.append(f"{key}={val}")
            else:
                new_lines.append(line)
            updated.add(key)
        else:
            new_lines.append(line)

    for key, val in keys_map.items():
        if key not in updated and val:
            new_lines.append(f"{key}={val}")

    content = "\n".join(new_lines) + "\n"

    tmp_path = env_path.with_suffix(".env.tmp")
    tmp_path.write_text(content, encoding="utf-8")
    try:
        tmp_path.rename(env_path)
    except OSError:
        env_path.write_text(content, encoding="utf-8")
    finally:
        if tmp_path.exists():
            tmp_path.unlink()

    if groq_key:
        os.environ["GROQ_API_KEY"] = groq_key
    if clearspending_key:
        os.environ["CLEARSPENDING_KEY"] = clearspending_key
    if gigachat_client_id:
        os.environ["GIGACHAT_CLIENT_ID"] = gigachat_client_id
    if gigachat_client_secret:
        os.environ["GIGACHAT_CLIENT_SECRET"] = gigachat_client_secret

    from app.services import groq_ai
    groq_ai.update_keys(groq_key or None)

    return {"ok": True}


@app.get("/health")
async def health():
    return {"status": "ok", "version": APP_VERSION}


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "8081"))
    uvicorn.run("app.main:app", host="127.0.0.1", port=port, reload=False)
