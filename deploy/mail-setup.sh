#!/usr/bin/env bash
# Подключает настоящую почту через Yandex Cloud Postbox. Запускать на сервере из каталога deploy/:
#   bash mail-setup.sh
# До запуска: домен подтверждён в Postbox (статус Success), у сервисного аккаунта роль postbox.sender, создан API-ключ с
# областью действия yc.postbox.send. Подробно: README, раздел «Настоящая почта».
# Сначала уходит пробное письмо. Настройки сохраняются, только если Postbox его принял.
set -euo pipefail
cd "$(dirname "$0")"
DIR="${SECRETS_DIR:-./secrets}"
[ -d "$DIR" ] || { echo "нет каталога секретов: $DIR" >&2; exit 1; }
DIR="$(cd "$DIR" && pwd)"
[ -f .env ] || { echo "нет файла .env" >&2; exit 1; }
WORKER="$(docker ps -q --filter label=com.docker.compose.project=forsunki --filter label=com.docker.compose.service=worker | head -1)"
[ -n "$WORKER" ] || { echo "воркер не запущен: сначала выкатите магазин" >&2; exit 1; }

EMAIL_RE='^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z0-9-]{2,}$'
ask_email() { # ask_email <вопрос> [empty]: почта; с empty можно оставить пустой
  local value
  while true; do
    read -rp "$1" value
    if [[ "$value" =~ $EMAIL_RE || ( -z "$value" && "${2:-}" = empty ) ]]; then printf '%s' "$value"; return; fi
    echo "это не похоже на адрес почты" >&2
  done
}

MAIL_FROM="$(ask_email 'Адрес отправителя, например no-reply@ваш-домен.ru: ')"
read -rp "Идентификатор API-ключа: " SMTP_USERNAME
read -rsp "Секретный ключ (ввод не виден): " SMTP_PASSWORD
echo
[[ -n "$SMTP_USERNAME" && -n "$SMTP_PASSWORD" ]] || { echo "ключ не введён" >&2; exit 1; }
NOTIFY="$(ask_email 'Куда присылать новые заявки (пусто: только в Telegram): ' empty)"
TO="$(ask_email 'Ваша почта для пробного письма: ')"

export MAIL_FROM SMTP_USERNAME SMTP_PASSWORD
export SMTP_HOST=postbox.cloud.yandex.net SMTP_PORT=587 SMTP_SECURITY=starttls
# Значения передаются через окружение без «=»: в списке процессов ключа не видно.
docker exec -e SMTP_HOST -e SMTP_PORT -e SMTP_SECURITY -e SMTP_USERNAME -e SMTP_PASSWORD -e MAIL_FROM \
  "$WORKER" python -m app.cli check-mail --to "$TO" ||
  { echo "Ничего не сохранено. Исправьте причину и запустите скрипт ещё раз." >&2; exit 1; }
read -rp "Письмо пришло (проверьте и «Спам»)? [y/N] " ANSWER
[[ "$ANSWER" == *[YyУуДд]* ]] || { echo "Ничего не сохранено. Проверьте DNS-записи домена и статус письма в консоли Postbox." >&2; exit 1; }

cp -p .env .env.before-mail
set_env() { # set_env <имя> <значение>: заменяет строку настройки, в том числе закомментированную
  sed -i -E "/^#? ?$1=/d" .env
  [ "$#" -lt 2 ] || printf '%s=%s\n' "$1" "$2" >>.env
}
[ -z "$(tail -c1 .env)" ] || echo >>.env
set_env MAILSINK
set_env SMTP_HOST "$SMTP_HOST"
set_env SMTP_PORT "$SMTP_PORT"
set_env SMTP_SECURITY "$SMTP_SECURITY"
set_env SMTP_USERNAME "$SMTP_USERNAME"
set_env MAIL_FROM "$MAIL_FROM"
set_env REPAIR_NOTIFY_EMAIL "$NOTIFY"
# 644, как у остальных секретов: процесс в контейнере работает не от владельца файла.
printf '%s' "$SMTP_PASSWORD" >"$DIR/smtp_password"
chmod 644 "$DIR/smtp_password"
unset SMTP_PASSWORD MAILSINK

# Перезапуск той же версии с новыми настройками. Владелец образов и тег берутся у работающего воркера.
IMAGE="$(docker inspect --format '{{.Config.Image}}' "$WORKER")" # ghcr.io/<владелец>/forsunki-api:<тег>
OWNER="$(cut -d/ -f2 <<<"$IMAGE")"
GHCR_OWNER="$OWNER" SECRETS_DIR="$DIR" ./deploy.sh up "${IMAGE##*:}"
docker ps -q --filter label=com.docker.compose.project=forsunki --filter label=com.docker.compose.service=mailpit | xargs -r docker stop >/dev/null
echo "Готово: письма уходят через Postbox. Прежние настройки сохранены в .env.before-mail."
