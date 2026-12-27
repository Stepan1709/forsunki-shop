"""Служебные команды.

python -m app.cli create-admin --email you@example.com
python -m app.cli create-user --email master@example.com --role master
python -m app.cli seed --count 5000 [--reset]
python -m app.cli set-setting online_payment_enabled on
python -m app.cli import-vehicles --dry-run - < forsunki-data.zip
python -m app.cli send-report week
"""

import argparse
import asyncio
import getpass
import sys
from datetime import datetime
from pathlib import Path

import httpx
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.cache import Cache
from app.core.config import Settings
from app.core.logging import configure_logging
from app.core.outbox import OutboxEventSink
from app.core.ratelimit import RateLimiter
from app.core.telegram import TelegramClient, TelegramError
from app.modules.catalog.models import Injector
from app.modules.site_settings.models import SiteSetting
from app.modules.site_settings.registry import SETTINGS
from app.modules.stats.service import MSK
from app.modules.stats.telegram_report import ReportKind, period_of
from app.modules.users.models import UserRole
from app.modules.users.service import AuthService
from app.modules.vehicles.importer import ImportDataError, TableReport, apply, parse_archive
from app.seed import reset_catalog, seed_catalog
from app.worker.reports import ReportSender


async def create_admin(settings: Settings, email: str, password: str) -> None:
    await create_user(settings, email, password, UserRole.ADMIN)


async def create_user(settings: Settings, email: str, password: str, role: UserRole) -> None:
    configure_logging(settings)  # те же JSON-логи, что у остальных процессов
    engine = create_async_engine(settings.database_url)
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    try:
        async with async_sessionmaker(engine)() as session:
            service = AuthService(session, settings, RateLimiter(redis), OutboxEventSink(session))
            await service.create_user(email.strip().lower(), password, role)
    finally:
        await redis.aclose()
        await engine.dispose()


async def seed(settings: Settings, count: int, reset: bool) -> int:
    configure_logging(settings)
    engine = create_async_engine(settings.database_url)
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            if reset:
                await reset_catalog(session)
            elif (await session.execute(select(func.count(Injector.id)))).scalar_one() > 0:
                raise SystemExit("Каталог не пуст. Добавьте --reset, чтобы пересоздать данные.")
            created = await seed_catalog(session, count)
        # Каталог изменился вне API: сбрасываем кэш, иначе он ещё минуты показывал бы старые данные.
        await Cache(redis).bump_version()
        return created
    finally:
        await redis.aclose()
        await engine.dispose()


async def set_setting(settings: Settings, key: str, value: bool) -> None:
    """Меняет настройку сайта без входа в админку: нужно скриптам (сквозные сценарии включают онлайн-оплату, которая
    на свежей базе выключена) и для первоначальной настройки сервера."""
    if key not in SETTINGS:
        raise SystemExit(f"Неизвестная настройка: {key}. Доступные: {', '.join(SETTINGS)}")
    configure_logging(settings)
    engine = create_async_engine(settings.database_url)
    try:
        async with async_sessionmaker(engine)() as session:
            await session.execute(
                insert(SiteSetting)
                .values(key=key, value=value)
                .on_conflict_do_update(index_elements=["key"], set_={"value": value})
            )
            await session.commit()
    finally:
        await engine.dispose()


async def import_vehicles(
    settings: Settings, content: bytes, *, dry_run: bool
) -> dict[str, TableReport]:
    """Загружает базу знаний по технике. Пробный прогон делает всё то же и откатывает транзакцию."""
    data = parse_archive(content)
    configure_logging(settings)
    engine = create_async_engine(settings.database_url)
    try:
        async with async_sessionmaker(engine)() as session:
            report = await apply(session, data)
            if dry_run:
                await session.rollback()
            else:
                await session.commit()
        if not dry_run:
            # Применимость товаров показывается из кэша каталога: сбрасываем его, как после правки товара.
            redis = Redis.from_url(settings.redis_url, decode_responses=True)
            try:
                await Cache(redis).bump_version()
            finally:
                await redis.aclose()
        return report
    finally:
        await engine.dispose()


def _print_import(report: dict[str, TableReport], *, dry_run: bool) -> None:
    for table, r in report.items():
        line = f"{table}: добавлено {r.created}, изменено {r.updated}, без изменений {r.unchanged}"
        if r.missing_in_file:
            line += f"; есть в базе, но не в файле: {r.missing_in_file} (оставлены)"
        print(line)
    print("Пробный прогон: в базу ничего не записано" if dry_run else "Готово")


async def send_report(settings: Settings, kind: ReportKind) -> None:
    """Пробная отправка отчёта за текущий период. В журнал отправок не пишется: вечерний отчёт придёт как обычно."""
    token = settings.telegram_token_value
    if token is None:
        sys.exit("Telegram не настроен: нет токена бота или чата (deploy/telegram-setup.sh)")
    engine = create_async_engine(settings.database_url)
    try:
        async with httpx.AsyncClient() as http:
            telegram = TelegramClient(
                http, settings.telegram_api_url, token, settings.telegram_chat_id.strip()
            )
            sender = ReportSender(async_sessionmaker(engine), telegram, settings.shop_base_url)
            period = period_of(kind, datetime.now(MSK).date())
            await sender.send_text(period)
            if kind is not ReportKind.DAY:
                await sender.send_charts(period)
    except TelegramError as exc:
        sys.exit(f"Не отправлено: {exc}")
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    admin = sub.add_parser("create-admin", help="создать пользователя с ролью admin")
    admin.add_argument("--email", required=True)
    user = sub.add_parser("create-user", help="создать пользователя с ролью admin или master")
    user.add_argument("--email", required=True)
    user.add_argument(
        "--role", required=True, choices=[UserRole.ADMIN.value, UserRole.MASTER.value]
    )
    seed_parser = sub.add_parser("seed", help="заполнить каталог демо-данными")
    seed_parser.add_argument("--count", type=int, default=5000, help="примерное число форсунок")
    seed_parser.add_argument("--reset", action="store_true", help="сначала очистить каталог")
    setting = sub.add_parser("set-setting", help="включить или выключить настройку сайта")
    setting.add_argument("key", choices=list(SETTINGS))
    setting.add_argument("value", choices=["on", "off"])
    vehicles = sub.add_parser("import-vehicles", help="загрузить базу знаний по технике")
    vehicles.add_argument("file", help="архив с таблицами; «-» читает его из стандартного ввода")
    vehicles.add_argument("--dry-run", action="store_true", help="проверить, ничего не записывая")
    report_parser = sub.add_parser(
        "send-report", help="прислать отчёт в Telegram сейчас (проверка)"
    )
    report_parser.add_argument("kind", choices=[k.value for k in ReportKind])
    args = parser.parse_args()

    if args.command == "create-admin":
        # Пароль вводится в терминале: в аргументах он попал бы в историю команд и список процессов.
        password = getpass.getpass("Пароль администратора: ")
        if len(password) < 8:
            sys.exit("Пароль должен быть не короче 8 символов")
        asyncio.run(create_admin(Settings(), args.email, password))  # type: ignore[call-arg]
        print("Администратор создан")
    elif args.command == "create-user":
        password = getpass.getpass(f"Пароль ({args.role}): ")
        if len(password) < 8:
            sys.exit("Пароль должен быть не короче 8 символов")
        asyncio.run(create_user(Settings(), args.email, password, UserRole(args.role)))  # type: ignore[call-arg]
        print(f"Пользователь создан, роль: {args.role}")
    elif args.command == "seed":
        created = asyncio.run(seed(Settings(), args.count, args.reset))  # type: ignore[call-arg]
        print(f"Создано форсунок: {created}")
    elif args.command == "set-setting":
        asyncio.run(set_setting(Settings(), args.key, args.value == "on"))  # type: ignore[call-arg]
        print(f"{args.key}: {args.value}")
    elif args.command == "send-report":
        asyncio.run(send_report(Settings(), ReportKind(args.kind)))  # type: ignore[call-arg]
        print("Отчёт отправлен")
    elif args.command == "import-vehicles":
        # Стандартный ввод нужен серверу: файл остаётся на диске хоста, в контейнер его копировать не надо.
        content = sys.stdin.buffer.read() if args.file == "-" else Path(args.file).read_bytes()
        try:
            report = asyncio.run(
                import_vehicles(Settings(), content, dry_run=args.dry_run)  # type: ignore[call-arg]
            )
        except ImportDataError as exc:
            shown = "\n".join(exc.problems[:50])
            sys.exit(f"{exc}. В базу ничего не записано.\n{shown}")
        _print_import(report, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
