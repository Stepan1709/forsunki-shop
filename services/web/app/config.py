"""Конфигурация сайта. Несекретное из переменных окружения, пароль Redis из файла секрета."""

from typing import Annotated, Literal
from urllib.parse import quote

from pydantic import BeforeValidator, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(secrets_dir="/run/secrets", extra="ignore")

    env: Literal["dev", "test", "prod"] = "dev"
    service_name: str = "web"
    log_level: str = "INFO"

    # Сколько изображений можно загрузить на один товар. Должно совпадать с настройкой api (там настоящая проверка);
    # здесь значение нужно только форме, чтобы скрыть загрузку, когда лимит достигнут.
    image_max_per_product: int = 5

    # Бэкенд. Сайт ходит в него по HTTP и не знает ничего про его БД.
    api_url: str = "http://api:8000"
    api_timeout_seconds: float = 10.0

    # Трассировка (OpenTelemetry): адрес приёма OTLP по HTTP, например http://jaeger:4318. Пусто: выключена.
    otel_endpoint: str | None = None

    redis_host: str = "redis"
    redis_port: int = 6379
    redis_password: SecretStr

    # Сессия: в cookie только случайный id, токены лежат в Redis. Срок продлевается при каждом запросе.
    session_cookie_name: str = "sid"
    session_ttl_seconds: int = 60 * 60 * 24 * 7
    anonymous_session_ttl_seconds: int = 60 * 60 * 2
    # В prod сайт отдаётся по HTTPS (nginx), тогда cookie помечается Secure.
    cookie_secure: bool = False
    # Прокси, которым верим в X-Forwarded-For (nginx и сеть docker): откуда берётся настоящий адрес клиента (см. clientip.py).
    trusted_proxies: list[str] = [
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "127.0.0.0/8",
        "::1/128",
    ]

    # Контакты и тексты (позже заменяются реальными).
    # Публичный адрес сайта (https://домен): из него строятся абсолютные ссылки в превью (Open Graph). Задаётся SITE_URL.
    site_url: str = "http://localhost:8000"
    # Пускать ли поисковики. По умолчанию нет: тестовый сервер не должен попасть в выдачу вместо настоящего сайта.
    site_indexing: bool = False
    # Коды подтверждения прав из Яндекс Вебмастера и Google Search Console (значение content из их мета-тегов).
    yandex_verification: str = ""
    google_verification: str = ""
    # Номер счётчика Яндекс Метрики. Пусто: ни счётчика, ни вопроса о согласии (dev, тесты).
    yandex_metrika_id: Annotated[
        Annotated[int, Field(gt=0)] | None, BeforeValidator(lambda v: v or None)
    ] = None
    shop_name: str = "Forsunki"
    shop_phone: str = "+7 000 000-00-00"
    shop_email: str = "repair@forsunki.local"
    shop_address: str = "г. Москва, ул. Примерная, 1 (мастерская)"
    shop_hours: str = "Пн-Сб, 9:00-19:00"

    @property
    def redis_url(self) -> str:
        password = quote(self.redis_password.get_secret_value(), safe="")
        return f"redis://:{password}@{self.redis_host}:{self.redis_port}/1"
