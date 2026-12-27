#!/usr/bin/env bash
# Подключает уведомления о сбоях в Telegram: проверяет токен бота, находит чат, шлёт пробное сообщение и сохраняет
# секреты. Запускать на сервере из каталога deploy/, после того как боту написали «Старт»:
#   bash telegram-setup.sh [каталог секретов]     по умолчанию ./secrets
# Токен вводится с клавиатуры и не показывается; в аргументы команд и в историю он не попадает.
set -euo pipefail
export LC_ALL=C.UTF-8 # имя чата приходит в виде \u0421: без UTF-8 оно не раскодируется
cd "$(dirname "$0")"
DIR="${1:-${SECRETS_DIR:-./secrets}}"
[ -d "$DIR" ] || { echo "нет каталога секретов: $DIR" >&2; exit 1; }

read -rsp "Токен бота от @BotFather (ввод не виден): " TOKEN
echo
[[ "$TOKEN" =~ ^[0-9]+:[A-Za-z0-9_-]{30,}$ ]] || { echo "это не похоже на токен бота" >&2; exit 1; }

# Адрес с токеном передаётся curl через стандартный ввод: в списке процессов его не видно.
api() { # api <метод> [параметры curl...]
  local method="$1"; shift
  printf 'url = "https://api.telegram.org/bot%s/%s"\n' "$TOKEN" "$method" | curl -sS -m 20 -K - "$@"
}

api getMe | grep -q '"ok":true' || { echo "Telegram не принял токен" >&2; exit 1; }
UPDATES="$(api getUpdates)"
CHAT="$(grep -oE '"chat":\{"id":-?[0-9]+' <<<"$UPDATES" | tail -1 | grep -oE -- '-?[0-9]+$' || true)"
[ -n "$CHAT" ] || { echo "Бот не видит сообщений. Напишите ему что-нибудь в Telegram и запустите скрипт ещё раз." >&2; exit 1; }

# Боту может написать кто угодно: убеждаемся, что последним писал именно владелец.
NAME="$(grep -oE "\"chat\":\{\"id\":$CHAT,[^}]*" <<<"$UPDATES" | tail -1 | grep -oE '"(first_name|title)":"[^"]*"' | head -1 | cut -d'"' -f4 || true)"
printf 'Последним боту писал чат «%b» (id %s). ' "$NAME" "$CHAT"
read -rp "Это вы? [y/N] " ANSWER
# Буква «у» в русской раскладке выглядит как «y», её тоже принимаем.
[[ "$ANSWER" == *[YyУуДд]* ]] || { echo "Отменено. Напишите боту со своего аккаунта и запустите скрипт ещё раз." >&2; exit 1; }

api sendMessage --data-urlencode "chat_id=$CHAT" \
  --data-urlencode "text=Уведомления о сбоях магазина подключены. Сюда будут приходить сообщения, если что-то сломается." |
  grep -q '"ok":true' || { echo "пробное сообщение не отправилось" >&2; exit 1; }

# 644, как у остальных секретов: процесс в контейнере работает не от владельца файла.
printf '%s' "$TOKEN" >"$DIR/telegram_bot_token"
printf '%s' "$CHAT" >"$DIR/telegram_chat_id"
chmod 644 "$DIR/telegram_bot_token" "$DIR/telegram_chat_id"
echo "Готово: пробное сообщение отправлено, секреты сохранены в $DIR."
# Файлы читаются при запуске контейнера. Если он ещё не выкачен, подхватит их при первой выкатке.
# alertmanager шлёт сбои, worker отчёты со статистикой.
for service in alertmanager worker; do
  docker ps -q --filter label=com.docker.compose.project=forsunki --filter "label=com.docker.compose.service=$service" |
    xargs -r docker restart >/dev/null
done
