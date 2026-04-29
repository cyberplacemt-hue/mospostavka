"""МосПоставка помогатор — приложение для ИП на АУСН, работающего с госзакупками.

Три модуля:
  1. AI-ассистент по техзаданиям (разбор ТЗ через Groq).
  2. Анализ заказчика и конкурентов по ИНН (через clearspending.ru).
  3. Калькулятор маржи и аукционной стратегии для АУСН.
"""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.routers import auto, calculator, contractor, tz_analyzer

BASE_DIR = Path(__file__).resolve().parent
APP_VERSION = "1.0.0"

app = FastAPI(
    title="МосПоставка помогатор",
    description="Помощник по госзакупкам для ИП на АУСН",
    version=APP_VERSION,
)

app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")

# Подключаем модули
app.include_router(auto.router, prefix="/auto", tags=["auto"])
app.include_router(tz_analyzer.router, prefix="/tz", tags=["tz"])
app.include_router(contractor.router, prefix="/contractor", tags=["contractor"])
app.include_router(calculator.router, prefix="/calculator", tags=["calculator"])


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse(
        "index.html",
        {"request": request, "version": APP_VERSION},
    )


@app.get("/health")
async def health():
    return {"status": "ok", "version": APP_VERSION}


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "8080"))
    uvicorn.run("app.main:app", host="0.0.0.0", port=port, reload=False)
