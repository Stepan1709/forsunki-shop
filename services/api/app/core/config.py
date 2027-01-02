"""Конфигурация приложения.

Несекретные настройки приходят из переменных окружения, пароли читаются из файлов
в каталоге секретов (в контейнере это /run/secrets, куда Compose монтирует `secrets:`).
Так пароли не попадают ни в `environment:`, ни в образ, ни в вывод `docker inspect`.
"""

from typing import Literal
from urllib.parse import quote

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Имя поля = имя файла секрета (например, postgres_password -> /run/secrets/postgres_password).
    model_config = SettingsConfigDict(secrets_dir="/run/secrets", extra="ignore")

    env: Literal["dev", "test", "prod"] = "dev"
    service_name: str = "api"
    log_level: str = "INFO"

    # Пул соединений с БД: создаётся один раз в lifespan и живёт всё время работы процесса.
    db_pool_size: int = 10
    db_max_overflow: int = 5
    # Таймаут одной проверки в /health/ready: зависшая БД не должна вешать сам healthcheck.
    health_check_timeout: float = 2.0
    http_client_timeout: float = 10.0

    postgres_host: str = "postgres"
    postgres_port: int = 5432
    postgres_user: str = "forsunki"
    postgres_db: str = "forsunki"
    postgres_password: SecretStr

    redis_host: str = "redis"
    redis_port: int = 6379
    redis_password: SecretStr

    rabbitmq_host: str = "rabbitmq"
    rabbitmq_port: int = 5672
    rabbitmq_user: str = "forsunki"
    rabbitmq_password: SecretStr

    # Подпись JWT. Короткий секрет легко подобрать, поэтому длину проверяем при старте.
    jwt_secret: SecretStr
    access_token_ttl_minutes: int = 15
    refresh_token_ttl_days: int = 30

    # S3-совместимое хранилище (RustFS в dev). Ключи доступа - секреты (файлы s3_access_key/s3_secret_key).
    s3_endpoint_url: str = "http://s3:9000"  # адрес для сервера (внутри сети Docker)
    # Адрес для БРАУЗЕРА: presigned-ссылка подписывается под тем хостом, по которому её откроют (при s3_public_read
    # он просто префикс ссылки).
    s3_public_endpoint_url: str = "http://localhost:9000"
    # Публичное чтение бакета картинок: ссылка стабильная (`<адрес>/<бакет>/<ключ>`), без подписи, поэтому браузер и CDN
    # кешируют картинку. Включается для внешнего S3 с публичным бакетом; для локального RustFS ссылки остаются
    # подписанными (бакет там приватный).
    s3_public_read: bool = False
    s3_bucket: str = "forsunki-images"
    s3_region: str = "us-east-1"
    s3_access_key: SecretStr
    s3_secret_key: SecretStr
    s3_create_bucket: bool = (
        True  # создавать бакет при старте (dev/test); в prod его создаёт администратор
    )
    image_url_ttl_seconds: int = 3600
    image_max_bytes: int = 2 * 1024 * 1024
    image_max_per_injector: int = 5  # главное и до четырёх дополнительных
    about_photos_max: int = 12  # фото мастерской на странице «О нас»
    # Сколько автомобилей пользователь может сохранить в профиле («Мои автомобили»).
    user_vehicles_max: int = 5

    # Кэш каталога (Redis). TTL с «разбросом» (jitter), чтобы ключи не истекали одновременно.
    cache_card_ttl_seconds: int = 600
    cache_list_ttl_seconds: int = 120
    cache_lock_ttl_seconds: int = 10

    # Воркер и обмен сообщениями (RabbitMQ).
    consumer_prefetch: int = 10  # сколько сообщений брокер выдаёт consumer'у без подтверждения
    # Паузы перед повторами (секунды); длина списка = максимум повторов. Менять можно только вместе с
    # пересозданием очередей: аргументы очереди после объявления не меняются.
    consumer_retry_delays_seconds: list[float] = [5.0, 30.0, 120.0]
    relay_batch_size: int = 50  # сколько событий outbox отправляется за одну итерацию
    relay_poll_interval_seconds: float = 0.5  # пауза, когда новых событий нет
    worker_shutdown_timeout_seconds: float = 25.0  # < stop_grace_period контейнера (30 с)
    # Метрики воркера: порт HTTP-сервера для Prometheus (None: выключено, например в тестах) и период обновления
    # значений, которые берутся из БД (заказы по статусам, состояние outbox).
    worker_metrics_port: int | None = None
    metrics_refresh_seconds: float = 15.0
    worker_heartbeat_path: str | None = "/tmp/worker-alive"  # noqa: S108  (файл-«пульс» для healthcheck)

    # Заказы: сколько минут даётся на оплату, затем резерв снимается (истечение заказа).
    order_payment_ttl_minutes: int = 60
    # Оплата при получении: заказ живёт столько дней (товар в резерве); администратор может продлить, но не дальше
    # `order_cash_max_days` от создания заказа, чтобы забытые заказы не держали товар в резерве бесконечно.
    order_cash_ttl_days: int = 3
    order_cash_max_days: int = 30

    # Платёжный провайдер (по умолчанию заглушка payment_stub). Ключи и секрет подписи - из файлов секретов.
    payment_provider: str = "stub"
    payment_provider_url: str = "http://payment_stub:8000"
    # Куда провайдер вернёт покупателя после оплаты; {order_id} подставляется автоматически.
    payment_return_url: str = "http://localhost:8001/orders/{order_id}"
    payment_api_key: SecretStr
    payment_webhook_secret: SecretStr
    payment_webhook_tolerance_seconds: int = (
        300  # подписи старше этого срока отвергаются (защита от повторной подачи)
    )
    payment_request_timeout_seconds: float = 10.0
    # Страховка истечения заказов: воркер раз в N секунд находит просроченные заказы, даже если сообщение потерялось.
    expiry_sweep_interval_seconds: float = 60.0
    expiry_sweep_grace_seconds: float = 30.0

    # Чистка служебных таблиц (сроки хранения в днях). inbox хранится дольше всего: он защищает от повторной
    # обработки, пока сообщение ещё может прийти снова.
    retention_interval_seconds: float = 3600.0
    retention_batch_size: int = 1000
    retention_outbox_days: float = 7.0
    retention_inbox_days: float = 14.0
    retention_idempotency_days: float = 7.0
    retention_unverified_days: float = 7.0  # аккаунты, не подтвердившие почту
    # Дневные итоги просмотров хранятся год: этого хватает для сравнения с прошлым годом.
    retention_stats_days: float = 365.0

    # Статистика просмотров: сайт считает их в своём Redis (база 1, там же его сессии), воркер раз в N секунд
    # переносит накопленное в Postgres. Чаще, чем раз в сутки, чтобы сегодняшний день был виден на странице.
    stats_redis_db: int = 1
    stats_flush_interval_seconds: float = 3600.0

    # Боты Telegram: статистика со сбоями и заказы с заявками. Пустой файл токена: бот выключен.
    telegram_bot_token: SecretStr = SecretStr("")
    telegram_orders_bot_token: SecretStr = SecretStr("")
    # Чат владельца: получает статистику и сбои, пока к боту не подключился ни один администратор.
    telegram_chat_id: str = ""
    telegram_api_url: str = "https://api.telegram.org"

    # Письма. В dev SMTP-сервер это Mailpit (принимает письма и показывает их в веб-интерфейсе, наружу не шлёт).
    smtp_host: str = "mailpit"
    smtp_port: int = 1025
    smtp_timeout_seconds: float = 10.0
    # Шифрование канала: starttls (порт 587, соединение обычное и переходит на TLS командой STARTTLS),
    # tls (порт 465, TLS с первого байта) или none (Mailpit в dev). Пароль по открытому каналу не отправляем:
    # при логине режим none не принимается (проверка ниже).
    smtp_security: Literal["none", "starttls", "tls"] = "none"
    smtp_username: str = ""
    # Пароль читается из файла секрета smtp_password; пустой файл означает «без входа» (Mailpit).
    smtp_password: SecretStr = SecretStr("")
    # Пауза между письмами. Postbox по умолчанию принимает одно письмо в секунду.
    smtp_min_interval_seconds: float = 1.0
    # Только адрес важен: имя отправителя берётся из «Данных сайта».
    mail_from: str = "Forsunki <noreply@forsunki.local>"
    # Кому приходят заявки на ремонт (мастеру/администратору). Пусто: письма нет, заявки видны в Telegram и админке.
    repair_notify_email: str = "repair@forsunki.local"
    # Адрес сайта для ссылок в письмах.
    shop_base_url: str = "http://localhost:8000"

    # Прокси, которым верим в X-Forwarded-For (адреса сети docker: сайт и nginx). Из внешней сети до api не добраться,
    # поэтому заголовок присылают только они. В нестандартной сети список меняется переменной TRUSTED_PROXIES.
    trusted_proxies: list[str] = [
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "127.0.0.0/8",
        "::1/128",
    ]

    # Заявки на ремонт: не больше N с одного IP за окно (защита от спама).
    repair_ip_limit: int = 5
    repair_window_seconds: int = 3600

    # Трассировка (OpenTelemetry): адрес приёма OTLP по HTTP, например http://jaeger:4318. Пусто: трассировка выключена.
    otel_endpoint: str | None = None

    # Подтверждение почты кодом при регистрации. Выключают, если письма не доходят (сбой почтового сервиса, нагрузочный
    # тест): новые аккаунты тогда сразу считаются подтверждёнными.
    email_confirmation: bool = True
    email_code_ttl_minutes: int = 15
    email_code_attempts: int = 5
    email_code_pause_seconds: int = 60
    email_code_daily_limit: int = 10
    password_reset_ttl_minutes: int = 60
    password_reset_ip_limit: int = 10  # запросов в час с одного адреса
    password_reset_daily_limit: int = 5  # писем в сутки на одну почту

    # Rate limiting (Redis). Окна в секундах.
    register_ip_limit: int = 5
    register_window_seconds: int = 3600
    login_ip_limit: int = 30
    login_ip_window_seconds: int = 60
    # Считаются только неудачные попытки входа для конкретного email.
    login_email_fail_limit: int = 5
    login_email_window_seconds: int = 900

    @field_validator("jwt_secret")
    @classmethod
    def _jwt_secret_is_long_enough(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < 32:
            raise ValueError("jwt_secret должен быть не короче 32 символов")
        return value

    @model_validator(mode="after")
    def _smtp_login_needs_encryption(self) -> "Settings":
        # Логин и пароль без шифрования ушли бы по сети открытым текстом: лучше не стартовать.
        if self.smtp_username and self.smtp_security == "none":
            raise ValueError(
                "SMTP_USERNAME задан, но SMTP_SECURITY=none: включите starttls или tls"
            )
        return self

    def telegram_token(self, bot: str) -> str | None:
        """Токен бота или None, если он не настроен."""
        secret = self.telegram_bot_token if bot == "stats" else self.telegram_orders_bot_token
        return secret.get_secret_value().strip() or None

    @property
    def telegram_owner_chat(self) -> int | None:
        chat = self.telegram_chat_id.strip()
        return int(chat) if chat else None

    @property
    def smtp_password_value(self) -> str | None:
        """Пароль SMTP или None, если вход не нужен (файл секрета пуст)."""
        return self.smtp_password.get_secret_value().strip() or None

    # Пароли кодируем: спецсимволы в пароле иначе сломали бы разбор URL.
    @property
    def database_url(self) -> str:
        password = quote(self.postgres_password.get_secret_value(), safe="")
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def redis_url(self) -> str:
        password = quote(self.redis_password.get_secret_value(), safe="")
        return f"redis://:{password}@{self.redis_host}:{self.redis_port}/0"

    @property
    def stats_redis_url(self) -> str:
        """Redis сайта: туда `web` пишет счётчики просмотров (та же база, что у его сессий)."""
        password = quote(self.redis_password.get_secret_value(), safe="")
        return f"redis://:{password}@{self.redis_host}:{self.redis_port}/{self.stats_redis_db}"

    @property
    def rabbitmq_url(self) -> str:
        password = quote(self.rabbitmq_password.get_secret_value(), safe="")
        return f"amqp://{self.rabbitmq_user}:{password}@{self.rabbitmq_host}:{self.rabbitmq_port}/"
