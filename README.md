# 🎯 Tender Cockpit

Веб-приложение для ИП на АУСН, занимающегося госзакупками медоборудования.

## 🚀 Что умеет

1. **⚡ Авто-разбор по номеру извещения** — вводите 19-значный номер закупки, всё подтягивается само:
   - НМЦК, заказчик (ИНН), объект, ОКПД2, сроки, обеспечения
   - ссылки на документацию из карточки
   - сразу: расчёт маржи + AI-разбор рисков
2. **🧠 AI-разбор техзадания** — загрузка PDF/DOCX → резюме, ловушки (лицензии, РУ Росздравнадзора, ПП-616/617), чек-лист документов, черновик заявки.
3. **🔎 Анализ заказчика и конкурентов** по ИНН — история контрактов, средний дисконт, любимые поставщики, ОКПД2.
4. **📊 Калькулятор маржи (АУСН)** — налог 8% / 20% / мин.3%, обеспечения, точка безубытка, шаги аукциона.

## 📦 Установка на VPS Ubuntu 24.04 (sweb.ru и любой другой)

### Шаг 1. Загрузить файлы на сервер

Подключитесь к VPS (через веб-консоль sweb.ru или SSH) и выполните:

```bash
cd /tmp
wget https://example.com/tender-cockpit.zip   # или загрузите zip любым удобным способом
unzip tender-cockpit.zip
cd tender-cockpit
```

> Если у вас нет прямой ссылки — скачайте zip через панель sweb (раздел «Файлы»),
> либо передайте через SFTP/scp/Filezilla.

### Шаг 2. Запустить установщик одной командой

```bash
sudo bash install.sh
```

Скрипт спросит:

- **домен** (например, `tender.example.ru`) — должен быть направлен A-записью на IP вашего VPS;
- **e-mail** для Let's Encrypt;
- **логин и пароль** для входа (Basic Auth);
- **API-ключи** Groq и Clearspending (можно оставить пустыми, добавить позже).

Дальше всё автоматически: ставит Python 3.12, nginx, certbot, systemd-сервис,
получает SSL и поднимает приложение. Занимает 1-3 минуты.

### Шаг 3. Открыть в браузере

После установки скрипт покажет адрес. Например:
```
   Откройте: https://tender.example.ru/auto/
   Логин:  admin
   Пароль: (ваш)
```

## 🔑 API-ключи (бесплатные)

| Ключ | Зачем | Где получить | Лимит |
|------|-------|--------------|-------|
| `GROQ_API_KEY` | AI-разбор ТЗ через Llama 3.3 70B | [console.groq.com/keys](https://console.groq.com/keys) | 1000 разборов/день |
| `CLEARSPENDING_KEY` | Аналитика по ИНН и закупкам | [clearspending.ru/cabinet](https://clearspending.ru/cabinet) | 1000 запросов/мес |

Можно прописать после установки:
```bash
sudo nano /opt/tender-cockpit/.env
sudo systemctl restart tender-cockpit
```

## 🛠️ Управление сервисом

```bash
# Статус
sudo systemctl status tender-cockpit

# Просмотр логов
sudo journalctl -u tender-cockpit -f

# Перезапуск
sudo systemctl restart tender-cockpit

# Изменить .env
sudo nano /opt/tender-cockpit/.env && sudo systemctl restart tender-cockpit

# Сменить пароль входа
sudo htpasswd /etc/nginx/.tender-cockpit.htpasswd admin
```

## 🏗️ Стек

- Python 3.12, FastAPI, Jinja2, HTMX, Tailwind (CDN)
- SQLite не используется (всё хранится в памяти + .env)
- Nginx + Basic Auth + Let's Encrypt SSL
- systemd-сервис

## 📂 Структура проекта

```
/opt/tender-cockpit/
├── app/
│   ├── main.py              # FastAPI app
│   ├── routers/             # 4 модуля (auto, tz, contractor, calculator)
│   ├── services/
│   │   ├── ausn.py          # формулы налогов АУСН
│   │   ├── notice_fetcher.py # получение карточки закупки по номеру
│   │   ├── clearspending.py # клиент Госзатраты
│   │   ├── groq_ai.py       # клиент Groq (AI)
│   │   └── document_parser.py # извлечение текста из PDF/DOCX
│   ├── templates/           # Jinja2 шаблоны
│   └── static/
├── requirements.txt
├── install.sh               # установщик для Ubuntu
├── start.sh                 # запуск без install.sh
└── .env                     # ключи API (создаётся install.sh)
```

## 🔄 Локальная разработка (на ПК)

```bash
python -m venv .venv
source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env         # пропишите ключи
uvicorn app.main:app --reload --port 8080
# открыть http://localhost:8080
```

## 🧪 Откуда берутся данные о закупках

- **Основной источник:** [clearspending.ru API](https://clearspending.ru/for-developers) — JSON.
- **Резервный:** парсинг HTML-карточки с zakupki.gov.ru — без авторизации.

> ⚠️ Портал `zakupki.gov.ru` иногда блокирует зарубежные IP. На российском
> VPS (как ваш sweb) это не проблема — данные тянутся напрямую.

## 📌 Что можно докрутить дальше

- ✅ Telegram-бот «Тендер-радар» — мониторинг новых закупок по фильтрам.
- ✅ Сохранение истории расчётов в SQLite.
- ✅ Канбан-CRM по статусам тендеров (Найден → Подал → Выиграл → Поставил).
- ✅ Экспорт «карточки тендера» в PDF.

## 📜 Лицензия

Используйте свободно. Данные «Госзатраты» — CC BY 4.0.
