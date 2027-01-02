"""Служебные команды.

python -m app.cli create-admin --email you@example.com
python -m app.cli create-user --email master@example.com --role master
python -m app.cli seed --count 5000 [--reset]
python -m app.cli set-setting online_payment_enabled on
python -m app.cli import-vehicles --dry-run - < forsunki-data.zip
python -m app.cli send-report week
python -m app.cli check-mail --to you@example.com
"""

import argparse
import asyncio
import getpass
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from aiogram.exceptions import TelegramAPIError
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.cache import Cache
from app.core.config import Settings
from app.core.logging import configure_logging
from app.core.mail import build_mailer
from app.core.messaging.errors import PermanentError, TemporaryError
from app.core.outbox import OutboxEventSink
from app.core.ratelimit import RateLimiter
from app.modules.catalog.models import Injector
from app.modules.notifications.service import NotificationService
from app.modules.site_settings.models import SiteSetting
from app.modules.site_settings.registry import SETTINGS
from app.modules.stats.service import MSK
from app.modules.stats.telegram_report import ReportKind, period_of
from app.modules.telegram.client import create_bot
from app.modules.telegram.models import TelegramBot
from app.modules.users.models import UserRole
from app.modules.users.service import AuthService
from app.modules.vehicles.importer import ImportDataError, TableReport, apply, parse_archive
from app.seed import reset_catalog, seed_catalog
from app.worker.reports import ReportSender


@asynccontextmanager
async def _resources(settings: Settings) -> AsyncIterator[tuple[AsyncSession, Redis]]:
    """Сессия БД и Redis на время одной команды."""
    configure_logging(settings)  # те же JSON-логи, что у остальных процессов
    engine = create_async_engine(settings.database_url)
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            yield session, redis
    finally:
        await redis.aclose()
        await engine.dispose()


async def create_user(settings: Settings, email: str, password: str, role: UserRole) -> None:
    async with _resources(settings) as (session, redis):
        service = AuthService(session, settings, RateLimiter(redis), OutboxEventSink(session))
        await service.create_user(email.strip().lower(), password, role)


async def seed(settings: Settings, count: int, reset: bool) -> int:
    async with _resources(settings) as (session, redis):
        if reset:
            await reset_catalog(session)
        elif (await session.execute(select(func.count(Injector.id)))).scalar_one() > 0:
            raise SystemExit("Каталог не пуст. Добавьте --reset, чтобы пересоздать данные.")
        created = await seed_catalog(session, count)
        # Каталог изменился вне API: сбрасываем кэш, иначе он ещё минуты показывал бы старые данные.
        await Cache(redis).bump_version()
        return created


async def set_setting(settings: Settings, key: str, value: bool) -> None:
    """Меняет настройку сайта без входа в админку: нужно скриптам (сквозные сценарии включают онлайн-оплату, которая
    на свежей базе выключена) и для первоначальной настройки сервера."""
    if key not in SETTINGS:
        raise SystemExit(f"Неизвестная настройка: {key}. Доступные: {', '.join(SETTINGS)}")
    async with _resources(settings) as (session, _redis):
        await session.execute(
            insert(SiteSetting)
            .values(key=key, value=value)
            .on_conflict_do_update(
                index_elements=["key"], set_={"value": value, "updated_at": func.now()}
            )
        )
        await session.commit()


async def import_vehicles(
    settings: Settings, content: bytes, *, dry_run: bool
) -> dict[str, TableReport]:
    """Загружает базу знаний по технике. Пробный прогон делает всё то же и откатывает транзакцию."""
    data = parse_archive(content)
    async with _resources(settings) as (session, redis):
        report = await apply(session, data)
        if dry_run:
            await session.rollback()
            return report
        await session.commit()
        # Применимость товаров показывается из кэша каталога: сбрасываем его, как после правки товара.
        await Cache(redis).bump_version()
        return report


def _print_import(report: dict[str, TableReport], *, dry_run: bool) -> None:
    for table, r in report.items():
        line = f"{table}: добавлено {r.created}, изменено {r.updated}, без изменений {r.unchanged}"
        if r.missing_in_file:
            line += f"; есть в базе, но не в файле: {r.missing_in_file} (оставлены)"
        print(line)
    print("Пробный прогон: в базу ничего не записано" if dry_run else "Готово")


async def send_report(settings: Settings, kind: ReportKind) -> None:
    """Пробная отправка отчёта за текущий период. В журнал отправок не пишется: вечерний отчёт придёт как обычно."""
    bot = create_bot(settings, TelegramBot.STATS)
    if bot is None:
        sys.exit("Telegram не настроен: нет токена бота (deploy/telegram-setup.sh)")
    engine = create_async_engine(settings.database_url)
    try:
        sender = ReportSender(async_sessionmaker(engine), bot, settings)
        if not await sender.send_now(period_of(kind, datetime.now(MSK).date())):
            sys.exit("Некому отправлять: ни один администратор не подключил бота")
    except TelegramAPIError as exc:
        sys.exit(f"Не отправлено: {exc}")
    finally:
        await bot.session.close()
        await engine.dispose()


async def check_mail(settings: Settings, to: str) -> None:
    """Пробное письмо с текущими настройками SMTP (его отправляет deploy/mail-setup.sh до сохранения настроек)."""
    async with _resources(settings) as (session, _redis):
        try:
            await NotificationService(session, settings, build_mailer(settings)).check(to)
        except (PermanentError, TemporaryError) as exc:
            sys.exit(f"Письмо не отправлено. {exc}")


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
    mail = sub.add_parser("check-mail", help="отправить пробное письмо")
    mail.add_argument("--to", required=True)
    args = parser.parse_args()

    if args.command == "create-admin":
        # Пароль вводится в терминале: в аргументах он попал бы в историю команд и список процессов.
        password = getpass.getpass("Пароль администратора: ")
        if len(password) < 8:
            sys.exit("Пароль должен быть не короче 8 символов")
        asyncio.run(create_user(Settings(), args.email, password, UserRole.ADMIN))  # type: ignore[call-arg]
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
    elif args.command == "check-mail":
        asyncio.run(check_mail(Settings(), args.to))  # type: ignore[call-arg]
        print(f"Почтовый сервер принял письмо для {args.to}")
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
