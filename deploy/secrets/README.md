# Секреты

Реальные значения в репозиторий не попадают. Каталог `dev/` создаётся командой `make secrets`
(случайные значения, игнорируется git). Файлы `*.example` показывают формат.

| Файл | Кто читает |
|---|---|
| `postgres_password` | Postgres (`POSTGRES_PASSWORD_FILE`), приложения |
| `redis_password` | Redis (при старте), приложения |
| `rabbitmq_password` | RabbitMQ (`RABBITMQ_DEFAULT_PASS_FILE`), приложения |
| `jwt_secret` | api (подпись JWT, не короче 32 символов) |
| `s3_access_key`, `s3_secret_key` | S3-хранилища RustFS (root-пользователь) и api (доступ к хранилищу картинок) |
| `payment_api_key` | api и воркер (доступ к платёжному провайдеру), payment_stub (проверка ключа) |
| `smtp_password` | воркер (вход на SMTP-сервер); пустой файл = без входа (Mailpit). Остальные настройки почты в `.env` |
| `telegram_bot_token`, `telegram_chat_id` | бот статистики и сбоев: контейнер `bot`, воркер, Alertmanager; `telegram_chat_id` это чат владельца. Пустые файлы = выключено. Заполняет `deploy/telegram-setup.sh` |
| `telegram_orders_bot_token` | бот заказов и заявок: `bot` и воркер. Заполняет `deploy/telegram-setup.sh orders` |
| `payment_webhook_secret` | подпись webhook: payment_stub подписывает, api проверяет |

В контейнере файл доступен как `/run/secrets/<имя>`. В prod файлы лежат на сервере вне репозитория
(права 600), путь задаётся переменной `SECRETS_DIR`.
