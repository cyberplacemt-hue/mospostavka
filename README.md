# МосПоставка помогатор

Веб-приложение для ИП и ООО, участвующих в госзакупках РФ (44-ФЗ, 223-ФЗ). Основной фокус — медицинские поставки (расходники, оборудование, аптечки, ИВЛ), но работает с любыми отраслями.

## Возможности

1. **Авто-разбор по номеру извещения** — введите реестровый номер закупки (19 цифр для 44-ФЗ, 11 для 223-ФЗ):
   - автоматически подтягиваются НМЦК, заказчик, ИНН, ОКПД2, сроки, обеспечения
   - ссылки на документацию из карточки zakupki.gov.ru
   - сразу: расчёт маржи + AI-разбор рисков
2. **AI-разбор техзадания** — загрузка PDF/DOC/DOCX/TXT → резюме, скрытые ловушки (лицензии, РУ Росздравнадзора, ПП-616/617/878), чек-лист документов.
3. **Анализ заказчика и конкурентов** по ИНН — история контрактов с zakupki.gov.ru, средний дисконт, любимые поставщики, ОКПД2.
4. **Калькулятор маржи** — поддержка АУСН, УСН, ОСНО; расчёт налогов, точки безубытка, шагов аукциона.
5. **Твои Тендеры (Pipeline/CRM)** — канбан по статусам: Найдена → Анализ → Подал → Выиграл → Поставил. Отслеживание дедлайнов, AI-анализ, экспорт отчётов и Excel.
6. **Каталог товаров** — сохранение типовых товаров с ОКПД2, себестоимостью и логистикой для быстрого расчёта.
7. **Трекер доходов** — контроль лимита 60 млн ₽/год для УСН.
8. **Поиск закупок** — по ключевым словам по реестру zakupki.gov.ru.
9. **Email-уведомления** — SMTP-рассылка о срочных дедлайнах (≤1 день, 2–3 дня) и автопоиск.

## Стек

- Python 3.14, FastAPI, Jinja2, HTMX, Tailwind CSS (CDN)
- SQLite (wal-mode, thread-local connections)
- GigaChat API (Сбер) — AI-разбор извещений и ТЗ
- Nginx + Let's Encrypt (для VPS-установки)
- PyInstaller — portable `.exe` для Windows

## API-ключи

| Ключ | Зачем | Где получить |
|------|-------|--------------|
| `GIGACHAT_AUTH_KEY` | AI-разбор через GigaChat (Сбер) | [developers.sber.ru/giga-chat](https://developers.sber.ru/giga-chat) |
| `EIS_TOKEN` | SOAP API ЕИС (поиск по региону через ГОСТ-TLS) | [pmd.zakupki.gov.ru](https://pmd.zakupki.gov.ru/) |
| `TELEGRAM_BOT_TOKEN` | Telegram-бот «Тендер-радар» (опционально) | [@BotFather](https://t.me/BotFather) |

Без ключа AI работает в режиме эвристики (keyword matching).
Без `EIS_TOKEN` поиск работает через scraping zakupki.gov.ru.

## ЕИС API через ГОСТ-TLS

Поиск по региону работает через SOAP API ЕИС (`getDocsIP`), который доступен только по ГОСТ-TLS.

### Архитектура

```
Python (httpx) → localhost:8080 → stunnel-msspi.exe (SSPI/msspi) → int44.zakupki.gov.ru:443
```

### Требования

1. **КриптоПро CSP 5.0+** — [скачать бесплатно](https://www.cryptopro.ru/products/csp/downloads). Лицензия **не нужна** для одностороннего клиентского ГОСТ-TLS.
2. **stunnel-msspi.exe** — [скачать с GitHub](https://github.com/CryptoPro/stunnel-msspi/releases) (stunnel-5.77-cpro-0.75 amd64). Положить в `stunnel\` рядом с приложением или указать путь в Настройках.
3. **EIS-токен** — получить на [pmd.zakupki.gov.ru](https://pmd.zakupki.gov.ru/).

### Настройка (один раз)

1. Установить КриптоПро CSP 5.0+
2. Открыть Настройки → ЕИС API → нажать **«Настроить ГОСТ»** (UAC-запрос)
3. Перезагрузить компьютер
4. Указать путь к `stunnel-msspi.exe` и EIS-токен → Сохранить
5. Нажать **«Проверить»** — должен быть успешный ответ

### Файлы

- `stunnel/stunnel-msspi.exe` — ГОСТ-TLS прокси
- `stunnel/stunnel.conf` — конфигурация stunnel
- `app/services/stunnel_manager.py` — управление stunnel (start/stop/health)
- `app/services/eis_api.py` — SOAP-клиент ЕИС

## Локальная разработка

```bash
python -m venv .venv
.venv\Scripts\activate   # Windows
pip install -r requirements.txt
# создайте .env (опционально — ключ GigaChat)
uvicorn app.main:app --reload --port 8082
# открыть http://127.0.0.1:8082
```

## Установка на Windows (для пользователей)

1. Скачайте `Setup_MosPostavka_130.exe` (~42 МБ)
2. Запустите, следуйте мастеру установки
3. На рабочем столе появится ярлык **«МосПоставка помогатор»**
4. Кликните ярлык — откроется браузер с приложением (`http://127.0.0.1:8082`)
5. Логин по умолчанию: `admin` / `admin` — система сразу потребует сменить пароль

При установке в **Program Files** данные (база, `.env`, отчёты) хранятся в `%LOCALAPPDATA%\MosPostavka\` — это позволяет обновлять приложение без потери данных.

Удаление: **Панель управления → Программы и компоненты → МосПоставка помогатор**.

## Сборка из исходников (для разработчиков)

```bash
build.bat
```

Скрипт соберёт `.exe` и `Setup_MosPostavka_130.exe` (требуется Inno Setup 6+).
Результаты попадут в `dist\` и `для зауска программы\`.

## Установка на VPS (Ubuntu)

```bash
sudo bash install.sh
```

Скрипт спросит домен, e-mail для Let's Encrypt, логин/пароль и ключи API.

```bash
# Управление сервисом
sudo systemctl status tender-cockpit
sudo journalctl -u tender-cockpit -f
sudo systemctl restart tender-cockpit
```

## Структура проекта

```
app/
├── main.py                 # FastAPI приложение, middleware, rate limiting
├── routers/
│   ├── auth.py             # авторизация (bcrypt, сессии 48ч)
│   ├── auto.py             # авто-разбор извещения по номеру
│   ├── calculator.py       # калькулятор маржи и аукциона
│   ├── contractor.py       # анализ заказчика/конкурентов по ИНН
│   ├── pipeline.py         # CRM: тендеры, статусы, дедлайны, экспорт
│   ├── products.py         # каталог товаров с ОКПД2
│   ├── revenue.py          # трекер доходов (лимит 60М)
│   ├── search.py           # поиск закупок по ключевым словам
│   ├── settings.py         # настройки SMTP и авто-поиска
│   └── tz_analyzer.py      # AI-разбор ТЗ (с chunking для больших файлов)
├── services/
│   ├── ausn.py             # формулы налогов (АУСН/УСН/ОСНО)
│   ├── auto_search.py      # фоновый авто-поиск закупок
│   ├── cache.py            # in-memory TTL-кэш для HTTP
│   ├── clearspending.py    # клиент реестра контрактов
│   ├── db.py               # SQLite: тендеры, пользователи, товары, настройки
│   ├── document_parser.py  # извлечение текста из PDF/DOC/DOCX/TXT
│   ├── gigachat_ai.py      # клиент GigaChat API (Сбер)
│   ├── inn_validator.py    # валидация ИНН
│   ├── notice_fetcher.py   # получение карточки закупки (ClearSpending + zakupki HTML)
│   ├── notifications.py    # SMTP-уведомления и APScheduler
│   ├── paths.py            # portable-пути (PyInstaller-aware)
│   ├── report_generator.py # генерация Excel/текстовых отчётов
│   ├── search.py           # поисковый клиент zakupki.gov.ru
│   ├── stunnel_manager.py  # управление stunnel-msspi (ГОСТ-TLS прокси)
│   ├── eis_api.py          # SOAP-клиент ЕИС (getDocsIP)
│   ├── telegram_bot.py     # scaffolding Telegram-бота (future радар)
│   ├── tax_calculator.py   # расчёт налогов и маржи
│   ├── text_utils.py       # утилиты для парсинга сумм
│   └── tz_chunker.py       # chunking больших ТЗ для AI
├── templates/              # Jinja2-шаблоны (dark mode, mobile-first)
└── static/                 # статика
```

## Источники данных

- **ЕИС SOAP API** (приоритет) — поиск по региону через `getDocsIP` с ГОСТ-TLS (требуется КриптоПро CSP + stunnel-msspi)
- **zakupki.gov.ru** (фоллбэк) — HTML-парсинг публичного реестра (без авторизации)
- **clearspending.ru** API (внутренний, для карточки контракта)

## Лицензия

Используйте свободно.
