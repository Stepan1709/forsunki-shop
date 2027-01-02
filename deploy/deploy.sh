#!/usr/bin/env bash
# Выкатка и откат prod на сервере (запускается из каталога deploy/).
#
#   ./deploy.sh up <тег>      скачать образы тега, перезапустить сервисы, дождаться здоровья
#   ./deploy.sh rollback      вернуться на предыдущий тег (одной командой)
#   ./deploy.sh status        какой тег сейчас выкачен и какой был до него
#
# Если после выкатки сервисы не стали здоровыми, скрипт сам откатывается на предыдущий тег. Теги хранятся в файле .deploy-state
# (текущий и предыдущий). Миграции идут одноразовым контейнером перед запуском api: откат кода НЕ откатывает схему БД, поэтому
# миграции пишутся обратно совместимыми (старый код работает на новой схеме), см. docs/adr.
#
# После удачной выкатки образы магазина старше предыдущего тега удаляются с сервера, чтобы не занимали диск.
#
# Настройки сервера лежат в файле .env рядом со скриптом (образец: env.prod.example); выкатка его не затирает:
#   STACK=standard|full     standard это вариант A (ядро, Prometheus и Grafana, логи только в S3), full это вариант B
#                           (то же и Elasticsearch с Kibana); по умолчанию standard
#   S3=external|local       внешнее S3 (по умолчанию) или контейнер RustFS на этом же сервере
#   BACKUP=1|0              резервные копии Postgres по расписанию в S3; по умолчанию 1 при S3=external
#   MAILSINK=1              приёмник писем Mailpit вместо настоящего SMTP (письма не уходят наружу)
#   SITE_URL, GHCR_OWNER, S3_*, SMTP_* и остальные переменные compose
# Переменные окружения: SECRETS_DIR (каталог секретов), GHCR_OWNER, SITE_URL; COMPOSE_EXTRA_ARGS (например, --profile tracing);
# SKIP_PULL=1 не скачивать образы (локальная проверка, образы уже собраны на этой машине).
set -euo pipefail

cd "$(dirname "$0")"
STATE=".deploy-state"

# Настройки сервера из .env (compose читает тот же файл для подстановок, а скрипту нужны STACK, S3 и MAILSINK).
if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

# Каталог проверки домена Let's Encrypt монтируется в nginx: он должен существовать до запуска.
mkdir -p certbot-www

# Секреты уведомлений в Telegram необязательны, но compose требует, чтобы файлы были. Пустой файл: уведомления выключены.
SECRETS_PATH="${SECRETS_DIR:-./secrets}"
for name in telegram_bot_token telegram_chat_id telegram_orders_bot_token; do
  if [ ! -e "$SECRETS_PATH/$name" ]; then
    (umask 022 && : >"$SECRETS_PATH/$name")
    echo "создан пустой $SECRETS_PATH/$name (уведомления выключены, включить: bash telegram-setup.sh)"
  fi
done

STACK="${STACK:-standard}"
S3="${S3:-external}"
PROFILES=(--profile monitoring)
case "$STACK" in
  standard) PROFILES+=(--profile logs); export FLUENT_BIT_CONF=fluent-bit.conf ;;
  full) PROFILES+=(--profile logging); export FLUENT_BIT_CONF=fluent-bit-elk.conf ;;
  *) echo "STACK должен быть standard или full, а не '$STACK'" >&2; exit 2 ;;
esac
case "$S3" in
  external) ;;
  local) PROFILES+=(--profile localstorage) ;;
  *) echo "S3 должен быть external или local, а не '$S3'" >&2; exit 2 ;;
esac
# Резервные копии по расписанию: по умолчанию включены с внешним S3 (копия на том же сервере не копия).
BACKUP="${BACKUP:-$([ "$S3" = external ] && echo 1 || echo 0)}"
if [ "$BACKUP" != "0" ]; then PROFILES+=(--profile backup); fi
if [ -n "${MAILSINK:-}" ] && [ "$MAILSINK" != "0" ]; then PROFILES+=(--profile mailsink); fi

# Настройки монтируются файлами, и compose не замечает, что их содержимое изменилось: контейнер работал бы со старыми до
# следующего перезапуска. Хэш файлов попадает в метку контейнера, поэтому изменённые настройки пересоздают его.
config_hash() { find "$@" -type f -print0 | sort -z | xargs -0 sha256sum | sha256sum | cut -c1-12; }
export PROMETHEUS_CONFIG_HASH ALERTMANAGER_CONFIG_HASH NGINX_CONFIG_HASH FLUENT_BIT_CONFIG_HASH GRAFANA_CONFIG_HASH
PROMETHEUS_CONFIG_HASH="$(config_hash prometheus)"
ALERTMANAGER_CONFIG_HASH="$(config_hash alertmanager)"
NGINX_CONFIG_HASH="$(config_hash nginx)"
FLUENT_BIT_CONFIG_HASH="$(config_hash fluent-bit)"
GRAFANA_CONFIG_HASH="$(config_hash grafana)"

COMPOSE=(docker compose -f compose.yml -f compose.prod.yml "${PROFILES[@]}")
read -r -a EXTRA <<<"${COMPOSE_EXTRA_ARGS:-}"
TIMEOUT="${DEPLOY_TIMEOUT_SECONDS:-240}"

current_tag() { [ -f "$STATE" ] && sed -n 1p "$STATE" || true; }
previous_tag() { [ -f "$STATE" ] && sed -n 2p "$STATE" || true; }

apply() {
  local tag="$1"
  export TAG="$tag"
  echo "==> выкатываем тег $tag"
  if [ -z "${SKIP_PULL:-}" ]; then
    "${COMPOSE[@]}" ${EXTRA[@]+"${EXTRA[@]}"} pull --quiet
  fi
  # --build нужен для контейнера резервных копий: он собирается на сервере (остальные сервисы берут готовые образы).
  "${COMPOSE[@]}" ${EXTRA[@]+"${EXTRA[@]}"} up -d --build --remove-orphans --wait --wait-timeout "$TIMEOUT"
}

# Удаляет образы магазина, кроме перечисленных тегов. Чужие образы не трогает; образ работающего контейнера docker удалить не
# даст (без -f). Ошибка уборки не должна считаться ошибкой выкатки.
remove_old_images() {
  local image keep removed=0
  [ -z "${SKIP_PULL:-}" ] || return 0 # локальная проверка: образы собраны на этой машине, скачать их заново неоткуда
  while read -r image; do
    [[ "$image" =~ ^ghcr\.io/[^/]+/forsunki-(api|web|payment-stub):(.+)$ ]] || continue
    for keep in "$@"; do [ "${BASH_REMATCH[2]}" != "$keep" ] || continue 2; done
    if docker image rm "$image" >/dev/null 2>&1; then removed=$((removed + 1)); fi
  done < <(docker image ls --format '{{.Repository}}:{{.Tag}}' || true)
  if [ "$removed" -gt 0 ]; then echo "==> удалено старых образов: $removed"; fi
}

case "${1:-}" in
  up)
    tag="${2:?укажите тег: ./deploy.sh up v0.1.0}"
    old="$(current_tag)"
    # Повторная выкатка того же тега (изменили .env): откатываться по-прежнему нужно на предыдущую версию, а не на себя.
    if [ "$old" = "$tag" ]; then old="$(previous_tag)"; fi
    if apply "$tag"; then
      printf '%s\n%s\n' "$tag" "$old" >"$STATE"
      echo "==> готово: $tag (предыдущий: ${old:-нет})"
      remove_old_images "$tag" "$old" || true
      if [ "${SITE_INDEXING:-false}" != true ]; then echo "сайт закрыт от поисковиков (SITE_INDEXING в .env)"; fi
    else
      echo "!! выкатка $tag не удалась" >&2
      if [ -n "$old" ]; then
        echo "==> автоматический откат на $old" >&2
        apply "$old" || true
      fi
      exit 1
    fi
    ;;
  rollback)
    prev="$(previous_tag)"
    [ -n "$prev" ] || { echo "нет предыдущего тега для отката" >&2; exit 1; }
    cur="$(current_tag)"
    apply "$prev"
    printf '%s\n%s\n' "$prev" "$cur" >"$STATE"
    echo "==> откат выполнен: $cur -> $prev"
    ;;
  status)
    echo "текущий:    $(current_tag)"
    echo "предыдущий: $(previous_tag)"
    ;;
  *)
    echo "использование: $0 up <тег> | rollback | status" >&2
    exit 2
    ;;
esac
