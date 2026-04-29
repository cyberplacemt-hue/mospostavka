#!/usr/bin/env bash
# ============================================================================
#  Tender Cockpit — установщик для VPS на Ubuntu 22.04 / 24.04
#  Запуск:
#     sudo bash install.sh
#
#  Скрипт ставит: Python 3.12, venv, nginx, certbot (HTTPS), systemd-сервис.
#  В конце спрашивает домен/e-mail/логин-пароль и поднимает приложение.
# ============================================================================
set -euo pipefail

APP_NAME="mospostavka"
APP_USER="mospostavka"
APP_DIR="/opt/${APP_NAME}"
SERVICE_FILE="/etc/systemd/system/${APP_NAME}.service"
NGINX_CONF="/etc/nginx/sites-available/${APP_NAME}"

C_OK="\033[1;32m"
C_INFO="\033[1;36m"
C_WARN="\033[1;33m"
C_ERR="\033[1;31m"
C_END="\033[0m"

say()  { echo -e "${C_INFO}▸${C_END} $*"; }
ok()   { echo -e "${C_OK}✔${C_END} $*"; }
warn() { echo -e "${C_WARN}⚠${C_END} $*"; }
die()  { echo -e "${C_ERR}✖ $*${C_END}"; exit 1; }

[[ $EUID -eq 0 ]] || die "Запускайте через sudo: sudo bash install.sh"

# ───────── 1. Опросник ──────────────────────────────────────────────────────
echo ""
echo "============================================================"
echo "    Установка МосПоставка-помогатор на ваш VPS"
echo "============================================================"
echo ""

read -rp "Домен, направленный на этот сервер (нажмите Enter если домена нет — будем работать по IP): " DOMAIN

HTTPS_MODE="selfsigned"   # selfsigned | letsencrypt | none
if [[ -n "${DOMAIN}" ]]; then
  read -rp "E-mail для Let's Encrypt: " LE_EMAIL
  [[ -n "${LE_EMAIL}" ]] || die "E-mail обязателен для Let's Encrypt"
  HTTPS_MODE="letsencrypt"
fi

read -rp "Логин для входа в приложение [admin]: " AUTH_USER
AUTH_USER="${AUTH_USER:-admin}"

while true; do
  read -rsp "Пароль (минимум 8 символов): " AUTH_PASS; echo
  read -rsp "Повторите пароль: " AUTH_PASS2; echo
  [[ "${AUTH_PASS}" == "${AUTH_PASS2}" ]] || { warn "Пароли не совпадают"; continue; }
  [[ ${#AUTH_PASS} -ge 8 ]] || { warn "Минимум 8 символов"; continue; }
  break
done

read -rp "GigaChat AUTH_KEY (Base64, получить в кабинете Сбер, можно оставить пустым): " GIGA_KEY
read -rp "GigaChat Client ID (альтернатива AUTH_KEY, можно оставить пустым): " GIGA_CID
read -rp "GigaChat Client Secret (альтернатива AUTH_KEY, можно оставить пустым): " GIGA_CSEC
read -rp "CLEARSPENDING_KEY (https://clearspending.ru/cabinet, можно оставить пустым): " CS_KEY

echo ""
say "Стартуем установку. Это займёт 1-3 минуты."

# ───────── 2. Системные пакеты ──────────────────────────────────────────────
say "Обновляем apt и ставим зависимости..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip nginx apache2-utils ufw curl >/dev/null
ok "Базовые пакеты установлены"

if [[ "${HTTPS_MODE}" == "letsencrypt" ]]; then
  apt-get install -y -qq certbot python3-certbot-nginx >/dev/null
  ok "Certbot установлен"
fi

apt-get install -y -qq openssl >/dev/null

# ───────── 3. Пользователь и каталог приложения ─────────────────────────────
if ! id -u "${APP_USER}" &>/dev/null; then
  useradd --system --create-home --home-dir "/home/${APP_USER}" --shell /bin/bash "${APP_USER}"
fi

mkdir -p "${APP_DIR}"

# Источник кода: либо текущая директория со скриптом, либо ./tender-cockpit
SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
if [[ -d "${SRC_DIR}/app" && -f "${SRC_DIR}/requirements.txt" ]]; then
  say "Копирую код из ${SRC_DIR}..."
  rsync -a --delete --exclude '.venv' --exclude '__pycache__' --exclude '.deps_installed' \
        "${SRC_DIR}/" "${APP_DIR}/"
elif [[ -d "${SRC_DIR}/tender-cockpit" ]]; then
  rsync -a --delete --exclude '.venv' --exclude '__pycache__' \
        "${SRC_DIR}/tender-cockpit/" "${APP_DIR}/"
else
  die "Не нашёл папку app/ рядом со скриптом. Распакуйте zip и запустите install.sh из папки tender-cockpit/."
fi

chown -R "${APP_USER}:${APP_USER}" "${APP_DIR}"
ok "Код приложения в ${APP_DIR}"

# ───────── 4. Виртуальное окружение Python ──────────────────────────────────
say "Создаю venv и ставлю Python-зависимости..."
sudo -u "${APP_USER}" python3 -m venv "${APP_DIR}/.venv"
sudo -u "${APP_USER}" "${APP_DIR}/.venv/bin/pip" install --quiet --upgrade pip
sudo -u "${APP_USER}" "${APP_DIR}/.venv/bin/pip" install --quiet -r "${APP_DIR}/requirements.txt"
ok "Python-окружение готово"

# ───────── 5. .env файл ─────────────────────────────────────────────────────
cat > "${APP_DIR}/.env" <<EOF
GIGACHAT_AUTH_KEY=${GIGA_KEY}
GIGACHAT_CLIENT_ID=${GIGA_CID}
GIGACHAT_CLIENT_SECRET=${GIGA_CSEC}
CLEARSPENDING_KEY=${CS_KEY}
PORT=8080
EOF
chmod 600 "${APP_DIR}/.env"
chown "${APP_USER}:${APP_USER}" "${APP_DIR}/.env"

# ───────── 6. systemd ───────────────────────────────────────────────────────
say "Создаю systemd-сервис..."
cat > "${SERVICE_FILE}" <<EOF
[Unit]
Description=Tender Cockpit (FastAPI)
After=network.target

[Service]
Type=simple
User=${APP_USER}
Group=${APP_USER}
WorkingDirectory=${APP_DIR}
EnvironmentFile=${APP_DIR}/.env
ExecStart=${APP_DIR}/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8080 --workers 2
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --quiet "${APP_NAME}"
systemctl restart "${APP_NAME}"
sleep 2
if ! systemctl is-active --quiet "${APP_NAME}"; then
  warn "Сервис не запустился, смотрим логи:"
  journalctl -u "${APP_NAME}" -n 30 --no-pager
  die "Прерываю установку"
fi
ok "Systemd-сервис ${APP_NAME} запущен"

# ───────── 7. Basic-auth ────────────────────────────────────────────────────
say "Настраиваю авторизацию..."
htpasswd -bc /etc/nginx/.${APP_NAME}.htpasswd "${AUTH_USER}" "${AUTH_PASS}" >/dev/null
chmod 640 /etc/nginx/.${APP_NAME}.htpasswd

# ───────── 8. SSL-сертификат (самоподписанный для режима без домена) ───────
IP_ADDR=$(curl -s -m 3 https://api.ipify.org || hostname -I | awk '{print $1}')
SSL_DIR="/etc/ssl/${APP_NAME}"

if [[ "${HTTPS_MODE}" == "selfsigned" ]]; then
  say "Генерирую самоподписанный SSL-сертификат для IP ${IP_ADDR}..."
  mkdir -p "${SSL_DIR}"
  openssl req -x509 -nodes -days 3650 -newkey rsa:2048 \
    -keyout "${SSL_DIR}/privkey.pem" \
    -out    "${SSL_DIR}/fullchain.pem" \
    -subj "/CN=${IP_ADDR}" \
    -addext "subjectAltName=IP:${IP_ADDR}" \
    >/dev/null 2>&1
  chmod 600 "${SSL_DIR}/privkey.pem"
  ok "Сертификат создан в ${SSL_DIR}"
fi

# ───────── 9. nginx ─────────────────────────────────────────────────────────
SERVER_NAME="${DOMAIN:-${IP_ADDR}}"
say "Настраиваю nginx (server_name: ${SERVER_NAME})..."

if [[ "${HTTPS_MODE}" == "selfsigned" ]]; then
  cat > "${NGINX_CONF}" <<EOF
server {
    listen 80 default_server;
    server_name _;
    return 301 https://\$host\$request_uri;
}

server {
    listen 443 ssl default_server;
    server_name _;

    ssl_certificate     ${SSL_DIR}/fullchain.pem;
    ssl_certificate_key ${SSL_DIR}/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;

    client_max_body_size 25M;

    location / {
        auth_basic "MosPostavka";
        auth_basic_user_file /etc/nginx/.${APP_NAME}.htpasswd;

        proxy_pass http://127.0.0.1:8080;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 120s;
    }

    location = /health {
        proxy_pass http://127.0.0.1:8080/health;
    }
}
EOF
else
  cat > "${NGINX_CONF}" <<EOF
server {
    listen 80;
    server_name ${SERVER_NAME};

    client_max_body_size 25M;

    location / {
        auth_basic "MosPostavka";
        auth_basic_user_file /etc/nginx/.${APP_NAME}.htpasswd;

        proxy_pass http://127.0.0.1:8080;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 120s;
    }

    location = /health {
        proxy_pass http://127.0.0.1:8080/health;
    }
}
EOF
fi

ln -sf "${NGINX_CONF}" /etc/nginx/sites-enabled/${APP_NAME}
rm -f /etc/nginx/sites-enabled/default
nginx -t >/dev/null
systemctl reload nginx
ok "nginx настроен"

# ───────── 10. Firewall ─────────────────────────────────────────────────────
if command -v ufw &>/dev/null; then
  ufw allow OpenSSH >/dev/null 2>&1 || true
  ufw allow 'Nginx Full' >/dev/null 2>&1 || true
  yes | ufw enable >/dev/null 2>&1 || true
  ok "Файрвол настроен (открыты порты 22, 80, 443)"
fi

# ───────── 11. Let's Encrypt (если есть домен) ──────────────────────────────
if [[ "${HTTPS_MODE}" == "letsencrypt" ]]; then
  say "Получаю SSL-сертификат от Let's Encrypt для ${DOMAIN}..."
  if certbot --nginx --non-interactive --agree-tos -m "${LE_EMAIL}" -d "${DOMAIN}" --redirect; then
    ok "HTTPS включён"
  else
    warn "Не удалось получить сертификат. Проверьте, что A-запись домена смотрит на этот сервер."
    warn "Можете запустить вручную позже: certbot --nginx -d ${DOMAIN}"
  fi
fi

# ───────── 12. Готово ───────────────────────────────────────────────────────
if [[ "${HTTPS_MODE}" == "letsencrypt" ]]; then
  FINAL_URL="https://${DOMAIN}/"
else
  FINAL_URL="https://${IP_ADDR}/"
fi

echo ""
echo "============================================================"
echo -e "${C_OK}    МосПоставка-помогатор готов к работе${C_END}"
echo "============================================================"
echo ""
echo "   Откройте в браузере:  ${FINAL_URL}"
echo ""
echo "   Логин:  ${AUTH_USER}"
echo "   Пароль: (тот, что вы ввели)"
echo ""
if [[ "${HTTPS_MODE}" == "selfsigned" ]]; then
  echo "   ВАЖНО: сертификат самоподписанный, поэтому при первом заходе"
  echo "   браузер покажет предупреждение «Подключение не защищено»."
  echo "   Нажмите «Дополнительно» → «Перейти на сайт». Это нормально:"
  echo "   данные всё равно шифруются, и пароль защищает вход."
  echo ""
fi
echo "Полезные команды:"
echo "   Статус:       systemctl status ${APP_NAME}"
echo "   Логи:         journalctl -u ${APP_NAME} -f"
echo "   Перезапуск:   systemctl restart ${APP_NAME}"
echo "   Сменить .env: nano ${APP_DIR}/.env && systemctl restart ${APP_NAME}"
echo ""
echo "Если позже купите домен:"
echo "   1. Направьте A-запись домена на ${IP_ADDR}"
echo "   2. Запустите: sudo certbot --nginx -d ваш-домен.ru"
echo ""
