#!/usr/bin/env bash
# Сертификат Let's Encrypt для nginx (проверка домена по HTTP через каталог certbot-www, порт 80 должен быть открыт).
#
#   ./tls-letsencrypt.sh issue <домен> [--staging]   выпустить сертификат (тестовый сервер: --staging, без лимитов)
#   ./tls-letsencrypt.sh renew                       продлить, если до конца срока меньше 30 дней (запускает cron раз в сутки)
#   ./tls-letsencrypt.sh status                      показать сертификат, который сейчас читает nginx
#
# Сертификат копируется в tls/fullchain.pem и tls/privkey.pem (их читает nginx), после обновления nginx перезагружается без
# остановки. Данные certbot (аккаунт и ключи) лежат в certbot-conf, их выкатка не затирает. Запускается из каталога deploy/.
# Почта для уведомлений не передаётся (--register-unsafely-without-email): срок сертификата отслеживает cron.
set -euo pipefail

cd "$(dirname "$0")"
CONF="$PWD/certbot-conf"
WEBROOT="$PWD/certbot-www"
TLS="$PWD/tls"
IMAGE="certbot/certbot:v3.1.0"
NGINX="${NGINX_CONTAINER:-forsunki-nginx-1}"

mkdir -p "$CONF" "$WEBROOT" "$TLS"

certbot() {
  docker run --rm -v "$CONF:/etc/letsencrypt" -v "$WEBROOT:/var/www/certbot" -v "$TLS:/tls" "$IMAGE" "$@"
}

# Вызывается certbot'ом после выпуска или продления (внутри контейнера): кладёт файлы туда, где их читает nginx.
HOOK='cp -L "$RENEWED_LINEAGE/fullchain.pem" /tls/fullchain.pem && cp -L "$RENEWED_LINEAGE/privkey.pem" /tls/privkey.pem && chmod 644 /tls/fullchain.pem /tls/privkey.pem'

fingerprint() { sha256sum "$TLS/fullchain.pem" 2>/dev/null | cut -d' ' -f1 || true; }

reload_nginx() {
  if docker exec "$NGINX" nginx -t >/dev/null 2>&1; then
    docker exec "$NGINX" nginx -s reload
    echo "==> nginx перезагружен"
  else
    echo "!! nginx не принял конфигурацию, перезагрузка пропущена" >&2
    return 1
  fi
}

case "${1:-}" in
  issue)
    domain="${2:?укажите домен: ./tls-letsencrypt.sh issue example.com}"
    staging=()
    [ "${3:-}" = "--staging" ] && staging=(--staging)
    before="$(fingerprint)"
    # Повторный issue заменяет прежний сертификат этого домена (например, тестовый на боевой). Старые файлы nginx остаются
    # на месте, пока не выпущен новый: tls/ перезаписывает только deploy-hook после успеха.
    certbot delete --cert-name "$domain" --non-interactive >/dev/null 2>&1 || true
    certbot certonly --webroot -w /var/www/certbot -d "$domain" "${staging[@]}" \
      --non-interactive --agree-tos --register-unsafely-without-email --deploy-hook "$HOOK"
    if [ "$(fingerprint)" != "$before" ]; then reload_nginx; fi
    ;;
  renew)
    before="$(fingerprint)"
    certbot renew --webroot -w /var/www/certbot --non-interactive --deploy-hook "$HOOK"
    if [ "$(fingerprint)" != "$before" ]; then reload_nginx; else echo "==> сертификат не менялся"; fi
    ;;
  status)
    openssl x509 -in "$TLS/fullchain.pem" -noout -subject -issuer -dates
    ;;
  *)
    echo "использование: $0 issue <домен> [--staging] | renew | status" >&2
    exit 2
    ;;
esac
