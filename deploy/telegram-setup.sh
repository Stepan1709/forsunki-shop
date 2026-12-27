#!/usr/bin/env bash
# Подключает бота Telegram к серверу: проверяет токен и сохраняет его в файл секрета. Запускать из каталога deploy/:
#   bash telegram-setup.sh           бот статистики и сбоев; сначала напишите боту «Старт», ваш чат станет чатом владельца
#   bash telegram-setup.sh orders    бот заказов и заявок
# Сотрудники подключаются потом сами: профиль на сайте, раздел Telegram.
# Токен вводится с клавиатуры и не показывается; в аргументы команд и в историю он не попадает.
set -euo pipefail
export LC_ALL=C.UTF-8 # имя чата приходит в виде \u0421: без UTF-8 оно не раскодируется
cd "$(dirname "$0")"
BOT="${1:-stats}"
[[ "$BOT" == stats || "$BOT" == orders ]] || { echo "использование: $0 [stats|orders]" >&2; exit 2; }
DIR="${SECRETS_DIR:-./secrets}"
[ -d "$DIR" ] || { echo "нет каталога секретов: $DIR" >&2; exit 1; }

containers() { # containers <сервис>: id контейнеров сервиса (пусто, если ещё не выкачен)
  docker ps -aq --filter label=com.docker.compose.project=forsunki --filter "label=com.docker.compose.service=$1"
}
restart() { # файлы секретов читаются при запуске контейнера
  local service
  for service in "$@"; do containers "$service" | xargs -r docker restart >/dev/null; done
}

read -rsp "Токен бота от @BotFather (ввод не виден): " TOKEN
echo
[[ "$TOKEN" =~ ^[0-9]+:[A-Za-z0-9_-]{30,}$ ]] || { echo "это не похоже на токен бота" >&2; exit 1; }

# Адрес с токеном передаётся curl через стандартный ввод: в списке процессов его не видно.
api() { # api <метод> [параметры curl...]
  local method="$1"; shift
  printf 'url = "https://api.telegram.org/bot%s/%s"\n' "$TOKEN" "$method" | curl -sS -m 20 -K - "$@"
}

api getMe | grep -q '"ok":true' || { echo "Telegram не принял токен или не ответил, попробуйте ещё раз" >&2; exit 1; }

if [ "$BOT" = orders ]; then
  printf '%s' "$TOKEN" >"$DIR/telegram_orders_bot_token"
  chmod 644 "$DIR/telegram_orders_bot_token"
  restart bot worker
  echo "Готово: бот заказов настроен. Подключитесь к нему в профиле на сайте, раздел Telegram."
  exit 0
fi

# Сообщения боту может читать только один процесс: на время настройки контейнер бота останавливаем.
trap 'restart bot' EXIT
containers bot | xargs -r docker stop >/dev/null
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
restart alertmanager worker # контейнер bot запустит trap
echo "Чтобы выбирать, что получать, подключитесь к боту в профиле на сайте, раздел Telegram."
