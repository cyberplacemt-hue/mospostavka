@echo off
chcp 65001 >nul 2>&1
cd /d "%~dp0"

if not exist .venv\Scripts\python.exe (
    echo [ERROR] Виртуальное окружение .venv не найдено.
    echo 1. Установите Python 3.14^+ с python.org
    echo 2. Выполните: python -m venv .venv
    echo 3. Установите зависимости: .venv\Scripts\pip install -r requirements.txt
    pause
    exit /b 1
)

.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8082 --workers 1

if errorlevel 1 (
    echo [ERROR] Сервер остановлен с ошибкой.
    pause
)
