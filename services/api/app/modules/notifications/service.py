"""Письма: сборка из шаблонов и отправка.

Каждое письмо - текстовая часть плюс HTML (клиенты, которые не показывают HTML, берут текст). Данные пользователя
вставляются в HTML только через автоэкранирование Jinja2: имя вроде `<script>` станет безопасным текстом.
"""

import uuid
from datetime import UTC, datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid, parseaddr
from pathlib import Path

import structlog
from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.mail import Mailer
from app.core.messaging.errors import PermanentError
from app.core.security import email_code, reset_token
from app.modules.orders.models import Order
from app.modules.orders.state import OrderStatus, PaymentMethod
from app.modules.repair.models import RepairRequest, RequestKind
from app.modules.repair_clients.models import RepairClient, RepairJob
from app.modules.site_settings.schemas import ShopProfile
from app.modules.site_settings.service import SiteSettingsService
from app.modules.users.models import EmailCode, PasswordReset, User
from app.modules.users.repository import UserRepository

log = structlog.get_logger("notifications")

_MSK = timezone(timedelta(hours=3))
_TEMPLATES = Path(__file__).parent / "templates"
# StrictUndefined: забытая в шаблоне переменная приводит к ошибке, а не к пустому месту в письме клиента.
_env = Environment(
    loader=FileSystemLoader(_TEMPLATES),
    # Только HTML: в текстовой части «О'Нил» должен остаться собой.
    autoescape=select_autoescape(("html.j2",)),
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
)


def format_money(kopecks: int) -> str:
    rubles, kop = divmod(kopecks, 100)
    return f"{rubles:,}".replace(",", " ") + f",{kop:02d} ₽"


def short_number(entity_id: uuid.UUID | str) -> str:
    """Короткий номер для людей: первые 8 символов id. Полный id остаётся в ссылках и в БД."""
    return str(entity_id).replace("-", "")[:8].upper()


def build_message(
    *, sender: str, to: str, subject: str, template: str, context: dict[str, object]
) -> EmailMessage:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = to
    message["Subject"] = subject
    # Без даты и своего номера письма почтовые сервисы чаще считают его спамом.
    message["Date"] = formatdate(localtime=False, usegmt=True)
    message["Message-ID"] = make_msgid(domain=parseaddr(sender)[1].rpartition("@")[2] or None)
    message["Auto-Submitted"] = "auto-generated"  # автоответчики на такие письма не отвечают
    text = "".join(
        _env.get_template(f"{t}.txt.j2").render(**context) for t in (template, "_footer")
    )
    message.set_content(text)
    message.add_alternative(
        _env.get_template(f"{template}.html.j2").render(**context), subtype="html"
    )
    return message


def _part_label(r: RepairRequest) -> str:
    """Как назвать товар из заявки в письме клиенту: производитель, артикул, название."""
    return " ".join(x for x in (r.part_manufacturer, r.part_article, r.part_name) if x)


class NotificationService:
    def __init__(self, session: AsyncSession, settings: Settings, mailer: Mailer) -> None:
        self._session = session
        self._settings = settings
        self._mailer = mailer
        self._shop: ShopProfile | None = None

    async def _profile(self) -> ShopProfile:
        """Данные сайта из настроек (Расширение → Настройки сайта); читаются один раз на экземпляр сервиса."""
        if self._shop is None:
            self._shop = await SiteSettingsService(self._session).shop_profile()
        return self._shop

    async def _message(
        self, to: str, subject: str, template: str, **context: object
    ) -> EmailMessage:
        shop = await self._profile()
        return build_message(
            sender=formataddr((shop.shop_name, parseaddr(self._settings.mail_from)[1])),
            to=to,
            subject=subject,
            template=template,
            context={
                "shop_url": self._settings.shop_base_url.rstrip("/"),
                "shop_name": shop.shop_name,
                # На письмо ответить нельзя, поэтому в подвале всегда есть, куда обратиться.
                "contacts": [c for c in (shop.shop_phone, shop.shop_address, shop.shop_hours) if c],
                **context,
            },
        )

    async def email_code(self, user_id: uuid.UUID, nonce: uuid.UUID) -> None:
        """Код подтверждения почты. Если его уже заменили новым, он истёк или почта подтверждена, писать незачем."""
        user = await self._session.get(User, user_id)
        code = await self._session.get(EmailCode, user_id)
        if user is None or user.email_verified or code is None or code.nonce != nonce:
            return
        if code.expires_at <= datetime.now(UTC):
            return
        value = email_code(nonce, self._settings)
        await self._mailer.send(
            await self._message(
                user.email,
                f"{value}: код подтверждения почты",
                "email_code",
                code=value,
                minutes=self._settings.email_code_ttl_minutes,
            )
        )

    async def password_reset(self, user_id: uuid.UUID, nonce: uuid.UUID) -> None:
        """Ссылка для нового пароля. Устаревшая или заменённая никому не нужна."""
        user = await self._session.get(User, user_id)
        reset = await self._session.get(PasswordReset, user_id)
        if user is None or reset is None or reset.nonce != nonce:
            return
        if reset.expires_at <= datetime.now(UTC):
            return
        base = self._settings.shop_base_url.rstrip("/")
        await self._mailer.send(
            await self._message(
                user.email,
                "Новый пароль",
                "password_reset",
                link=f"{base}/reset-password?token={reset_token(nonce, self._settings)}",
                minutes=self._settings.password_reset_ttl_minutes,
            )
        )

    # ----------------------------------------------------------------------------------- заказы
    async def order_accepted(self, order_id: uuid.UUID) -> None:
        order, email = await self._order(order_id)
        if email is None or order.status in (OrderStatus.CANCELLED, OrderStatus.EXPIRED):
            return  # письмо задержалось, а заказ уже закрыт: «принят» только запутает
        cash = order.payment_method is PaymentMethod.CASH
        await self._order_mail(
            order,
            email,
            "order_accepted",
            "Заказ № {number} принят",
            cash=cash,
            deadline=order.expires_at.astimezone(_MSK).strftime("%d.%m.%Y"),
            items=[
                {
                    "title": i.title,
                    "quantity": i.quantity,
                    "total": format_money(i.unit_price_kopecks * i.quantity),
                }
                for i in order.items
            ],
        )

    async def order_cancelled(self, order_id: uuid.UUID) -> None:
        order, email = await self._order(order_id)
        if email is not None:
            await self._order_mail(order, email, "order_cancelled", "Заказ № {number} отменён")

    async def _order(self, order_id: uuid.UUID) -> tuple[Order, str | None]:
        order = await self._session.get(Order, order_id)
        if order is None:
            raise PermanentError(f"Заказ {order_id} не найден")
        user = await UserRepository(self._session).get_by_id(order.user_id)
        return order, user.email if user else None

    async def _order_mail(
        self, order: Order, email: str, template: str, subject: str, **extra: object
    ) -> None:
        number = short_number(order.id)
        await self._mailer.send(
            await self._message(
                email,
                subject.format(number=number),
                template,
                number=number,
                order_id=str(order.id),
                total=format_money(order.total_kopecks),
                **extra,
            )
        )

    # ----------------------------------------------------------------------------------- ремонт и заявки
    async def repair_ready(self, job_id: uuid.UUID) -> None:
        """Ремонт завершён: можно забирать. Клиенту без почты позвонит мастер."""
        job = await self._session.get(RepairJob, job_id)
        client = await self._session.get(RepairClient, job.client_id) if job else None
        if job is None or client is None:
            raise PermanentError(f"Ремонт {job_id} не найден")
        if not client.email:
            return
        await self._mailer.send(
            await self._message(
                client.email,
                "Ремонт готов",
                "repair_ready",
                name=client.name,
                vehicle=job.vehicle,
                works=job.works_description,
                price=format_money(job.price_kopecks) if job.price_kopecks else None,
            )
        )

    async def _repair(self, request_id: uuid.UUID) -> RepairRequest:
        request = (
            await self._session.execute(select(RepairRequest).where(RepairRequest.id == request_id))
        ).scalar_one_or_none()
        if request is None:
            raise PermanentError(f"Заявка {request_id} не найдена")
        return request

    async def check(self, to: str) -> None:
        """Пробное письмо: проверить почту при настройке сервера."""
        await self._mailer.send(await self._message(to, "Почта магазина работает", "mail_check"))

    async def repair_to_master(self, request_id: uuid.UUID) -> None:
        if not self._settings.repair_notify_email:
            return
        r = await self._repair(request_id)
        number = short_number(r.id)
        if r.kind == RequestKind.PART:
            await self._mailer.send(
                await self._message(
                    self._settings.repair_notify_email,
                    f"Заявка на товар № {number}",
                    "part_master",
                    number=number,
                    name=r.name,
                    phone=r.phone,
                    email=r.email,
                    article=r.part_article,
                    manufacturer=r.part_manufacturer,
                    title=r.part_name,
                    quantity=r.quantity,
                    vehicle=r.vehicle,
                    comment=r.description,
                    in_catalog=r.injector_id is not None,
                )
            )
            return
        await self._mailer.send(
            await self._message(
                self._settings.repair_notify_email,
                f"Заявка на ремонт № {number}",
                "repair_master",
                number=number,
                name=r.name,
                phone=r.phone,
                email=r.email,
                vehicle=r.vehicle,
                injector=r.injector,
                description=r.description,
            )
        )

    async def repair_to_customer(self, request_id: uuid.UUID) -> None:
        r = await self._repair(request_id)
        if not r.email:
            return  # клиент оставил только телефон: подтверждать нечем
        number = short_number(r.id)
        if r.kind == RequestKind.PART:
            await self._mailer.send(
                await self._message(
                    r.email,
                    f"Заявка на товар № {number} принята",
                    "part_customer",
                    number=number,
                    name=r.name,
                    quantity=r.quantity,
                    item=_part_label(r),
                )
            )
            return
        await self._mailer.send(
            await self._message(
                r.email,
                f"Заявка на ремонт № {number} принята",
                "repair_customer",
                number=number,
                name=r.name,
                vehicle=r.vehicle,
            )
        )
