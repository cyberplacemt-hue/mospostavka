# Установка МосПоставка-помогатор

## Системные требования
- **Windows 10/11** (64-bit)
- **Python 3.14+** — скачать с [python.org](https://www.python.org/downloads/)
- **Microsoft Word** (опционально, для открытия старых `.doc` файлов)
- **LibreOffice** (опционально, fallback для `.doc` если нет Word)

## Быстрая установка

### 1. Распакуйте архив
```
C:\Users\<имя>\Desktop\МосПоставка-помогатор\
```

### 2. Создайте виртуальное окружение
Откройте PowerShell или CMD в папке проекта и выполните:
```bash
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

### 3. Настройте GigaChat API ключ
Откройте файл `.env` в блокноте и вставьте ваш AUTH_KEY:
```env
GIGACHAT_AUTH_KEY=ваш_ключ_от_сбера
```
Ключ получить: [developers.sber.ru/giga-chat](https://developers.sber.ru/giga-chat/)

### 4. Запустите
Двойной клик по `start.bat` или в терминале:
```bash
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8082
```

Откройте браузер: [http://127.0.0.1:8082](http://127.0.0.1:8082)

## Автозапуск при старте Windows

### Способ A: Папка Автозагрузка
1. Нажмите `Win + R`, введите `shell:startup`
2. Создайте ярлык на `start.bat`

### Способ B: Планировщик задач (надежнее)
1. `Win + R` → `taskschd.msc`
2. Действие → Создать задачу
3. **Общие**: имя `МосПоставка`, галка «Выполнять независимо от регистрации пользователя»
4. **Триггеры**: «При запуске компьютера»
5. **Действия**: `C:\Users\<имя>\Desktop\МосПоставка-помогатор\start.bat`
6. **Условия**: снять галку «Запускать только при питании от сети»

## Обновление
```bash
cd C:\Users\<имя>\Desktop\МосПоставка-помогатор
.venv\Scripts\pip install -r requirements.txt --upgrade
```

## Резервное копирование
Важные файлы для копирования:
- `tender_cockpit.db` — вся база данных (тендеры, продукты, выручка)
- `.env` — ваши API-ключи
- `app/russian_ca_bundle.pem` — если меняли

## Устранение неполадок

| Проблема | Решение |
|---------|---------|
| «Не удалось прочитать .doc» | Установите Word или LibreOffice, либо сохраните файл как `.docx` |
| «AI-анализ недоступен» | Проверьте `GIGACHAT_AUTH_KEY` в `.env`, ключ действует 30 минут — получите новый |
| Порт 8082 занят | Измените порт в `start.bat` или закройте другую программу |
| База данных повреждена | Скопируйте `tender_cockpit.db` из бэкапа |

## Контакты
- AI: [GigaChat Сбер](https://developers.sber.ru/giga-chat/)
- Данные тендеров: [zakupki.gov.ru](https://zakupki.gov.ru)
