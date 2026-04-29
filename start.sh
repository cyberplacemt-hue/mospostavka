#!/usr/bin/env bash
set -e

# Скрипт запуска для Wispbyte (Generic Python egg).
# Wispbyte пробрасывает выделенный порт в переменную SERVER_PORT (или PORT).

PORT="${SERVER_PORT:-${PORT:-8080}}"

# Установка зависимостей (только если их ещё нет)
if [ ! -f ".deps_installed" ] || [ "requirements.txt" -nt ".deps_installed" ]; then
  echo "[start.sh] Установка зависимостей..."
  pip install --no-cache-dir --user -r requirements.txt
  touch .deps_installed
fi

echo "[start.sh] Запуск Tender Cockpit на порту $PORT"
exec python -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT"
