#!/bin/sh
# Запуск Alertmanager: с Telegram, если заданы токен и чат, иначе без отправки. Пустые секреты не ошибка: стек должен
# подниматься и там, где бот не нужен (dev, CI) или ещё не настроен.
set -eu

config=/etc/alertmanager/disabled.yml
if [ -s /run/secrets/telegram_bot_token ] && [ -s /run/secrets/telegram_chat_id ]; then
  config=/etc/alertmanager/alertmanager.yml
  # Адрес сайта в сообщении: видно, с какого сервера оно пришло.
  sed "s|__SITE_URL__|${SITE_URL:-}|" /etc/alertmanager/telegram.tmpl >/tmp/telegram.tmpl
  echo "Telegram настроен, алерты отправляются"
else
  echo "Telegram не настроен (см. telegram-setup.sh), алерты никуда не отправляются"
fi
exec /bin/alertmanager --config.file="$config" --storage.path=/alertmanager --cluster.listen-address=
