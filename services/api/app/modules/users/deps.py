from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clientip import networks_for, resolve_client_ip
from app.core.config import Settings
from app.core.deps import get_redis, get_session, get_settings
from app.core.errors import ForbiddenError, UnauthorizedError
from app.core.events import EventSink, get_event_sink
from app.core.ratelimit import RateLimiter
from app.core.security import AccessClaims, TokenError, decode_access_token
from app.modules.users.email_confirmation import EmailConfirmation
from app.modules.users.models import User, UserRole
from app.modules.users.password_reset import PasswordResetService
from app.modules.users.repository import UserRepository
from app.modules.users.service import AuthService

# auto_error=False: ошибку формируем сами в формате Problem Details.
_bearer = HTTPBearer(auto_error=False)


def get_client_ip(request: Request, settings: Settings = Depends(get_settings)) -> str:
    # Адрес соединения это ближайший прокси (сайт, nginx). Реальный адрес клиента берётся из X-Forwarded-For,
    # но только если соединение пришло от доверенного прокси: иначе заголовок подделывают (см. core/clientip.py).
    peer = request.client.host if request.client else None
    return resolve_client_ip(
        peer,
        request.headers.get("x-forwarded-for"),
        networks_for(tuple(settings.trusted_proxies)),
    )


def get_auth_service(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    redis: Redis = Depends(get_redis),
    events: EventSink = Depends(get_event_sink),
) -> AuthService:
    return AuthService(session, settings, RateLimiter(redis), events)


def _issued_before_reset(user: User, claims: AccessClaims) -> bool:
    """Токен выдан до восстановления пароля: вход на всех устройствах закрывается сразу, а не через 15 минут."""
    return user.password_changed_at is not None and claims.issued_at < user.password_changed_at


def get_password_reset(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    redis: Redis = Depends(get_redis),
    events: EventSink = Depends(get_event_sink),
) -> PasswordResetService:
    return PasswordResetService(session, settings, RateLimiter(redis), events)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> User:
    if credentials is None:
        raise UnauthorizedError()
    try:
        claims = decode_access_token(credentials.credentials, settings)
    except TokenError:
        raise UnauthorizedError("Недействительный или просроченный токен") from None
    # Пользователя берём из БД, а не доверяем роли из токена: блокировка и смена роли
    # действуют сразу, а не после истечения access-токена.
    user = await UserRepository(session).get_by_id(claims.user_id)
    if user is None or not user.is_active or _issued_before_reset(user, claims):
        raise UnauthorizedError("Недействительный или просроченный токен")
    return user


def get_email_confirmation(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    redis: Redis = Depends(get_redis),
    events: EventSink = Depends(get_event_sink),
) -> EmailConfirmation:
    return EmailConfirmation(session, settings, RateLimiter(redis), events)


async def require_verified_email(
    user: User = Depends(get_current_user), settings: Settings = Depends(get_settings)
) -> User:
    """Для оформления заказа: на эту почту приходят письма о нём."""
    if settings.email_confirmation and not user.email_verified:
        raise ForbiddenError("Подтвердите почту кодом из письма, чтобы оформить заказ")
    return user


async def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != UserRole.ADMIN:
        raise ForbiddenError()
    return user


async def require_staff(user: User = Depends(get_current_user)) -> User:
    """Сотрудник: администратор или мастер. Для разделов, где мастеру тоже нужен доступ (клиенты и ремонты).

    `require_admin` не меняется: мастер по-прежнему не проходит в админские разделы. Роль берётся из БД на каждый
    запрос (см. get_current_user), поэтому снятая роль перестаёт действовать сразу.
    """
    if user.role not in (UserRole.ADMIN, UserRole.MASTER):
        raise ForbiddenError()
    return user
