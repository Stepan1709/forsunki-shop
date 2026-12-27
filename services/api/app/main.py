from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.types import Lifespan

from app.core import debug, health
from app.core.config import Settings
from app.core.correlation import CorrelationIdMiddleware
from app.core.errors import install_error_handlers
from app.core.lifespan import resources_lifespan
from app.core.logging import configure_logging
from app.core.metrics import MetricsMiddleware, metrics_endpoint
from app.core.tracing import instrument_app, setup_tracing
from app.modules.cart.router import router as cart_router
from app.modules.catalog.admin_router import router as catalog_admin_router
from app.modules.catalog.router import router as catalog_router
from app.modules.content.router import admin_router as content_admin_router
from app.modules.content.router import router as content_router
from app.modules.garage.router import router as garage_router
from app.modules.orders.router import admin_router as orders_admin_router
from app.modules.orders.router import router as orders_router
from app.modules.payments.router import router as payments_router
from app.modules.repair.router import part_router
from app.modules.repair.router import router as repair_router
from app.modules.repair_clients.router import admin_router as repair_admin_router
from app.modules.repair_clients.router import staff_router as repair_staff_router
from app.modules.repair_services.router import admin_router as repair_services_admin_router
from app.modules.repair_services.router import router as repair_services_router
from app.modules.site_settings.router import admin_router as settings_admin_router
from app.modules.site_settings.router import router as settings_router
from app.modules.stats.router import router as stats_router
from app.modules.telegram.router import router as telegram_router
from app.modules.users.router import auth_router, users_router
from app.modules.vehicles.admin import router as vehicles_admin_router
from app.modules.vehicles.router import router as vehicles_router


def create_app(
    settings: Settings | None = None, lifespan: Lifespan[FastAPI] | None = None
) -> FastAPI:
    """Фабрика приложения. Настройки и lifespan можно подменить в тестах."""
    settings = settings or Settings()  # type: ignore[call-arg]  # пароли читаются из секретов
    configure_logging(settings)
    setup_tracing(settings)

    app = FastAPI(
        title="ForsunkiShop API",
        version="0.1.0",
        lifespan=lifespan or resources_lifespan,
    )
    app.state.settings = settings

    # Порядок: добавленный последним выполняется первым, поэтому correlation_id уже есть, когда middleware метрик пишет логи.
    app.add_middleware(MetricsMiddleware)
    app.add_middleware(CorrelationIdMiddleware)
    install_error_handlers(app)

    # Логотип и иконка админки каталога (SQLAdmin): ссылки на них задаются в setup_admin.
    app.mount(
        "/brand",
        StaticFiles(directory=Path(__file__).parent / "static" / "brand", check_dir=False),
        name="brand",
    )
    app.include_router(health.router)
    # Метрики забирает Prometheus внутри сети; наружу (nginx) этот путь не публикуется.
    app.add_route("/metrics", metrics_endpoint, include_in_schema=False)
    app.include_router(auth_router)
    app.include_router(users_router)
    app.include_router(catalog_router)
    app.include_router(catalog_admin_router)
    app.include_router(content_router)
    app.include_router(content_admin_router)
    app.include_router(stats_router)
    app.include_router(repair_staff_router)
    app.include_router(repair_admin_router)
    app.include_router(cart_router)
    app.include_router(orders_router)
    app.include_router(garage_router)
    app.include_router(vehicles_router)
    app.include_router(vehicles_admin_router)
    app.include_router(telegram_router)
    app.include_router(orders_admin_router)
    app.include_router(payments_router)
    app.include_router(repair_router)
    app.include_router(part_router)
    app.include_router(repair_services_router)
    app.include_router(repair_services_admin_router)
    app.include_router(settings_router)
    app.include_router(settings_admin_router)
    if settings.env != "prod":
        app.include_router(debug.router)
    instrument_app(app)  # после всех роутеров и middleware: трасса охватывает весь запрос
    return app
