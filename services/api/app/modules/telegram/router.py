"""Подключение своего Telegram к ботам: только для сотрудников, каждый управляет лишь своим подключением."""

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_redis, get_session
from app.core.errors import ConflictError, ForbiddenError
from app.modules.telegram.models import BOT_ROLES, TelegramBot
from app.modules.telegram.service import LINK_TTL_SECONDS, LinkCodes, TelegramLinks
from app.modules.users.deps import require_staff
from app.modules.users.models import User

router = APIRouter(prefix="/telegram", tags=["telegram"])


class BotOut(BaseModel):
    bot: TelegramBot
    username: str | None  # None: бот не настроен или сейчас не работает
    connected: bool
    alerts_enabled: bool


class LinkOut(BaseModel):
    username: str
    code: str
    url: str
    expires_in_seconds: int


def _check_access(bot: TelegramBot, user: User) -> None:
    if user.role not in BOT_ROLES[bot]:
        raise ForbiddenError()


@router.get("/bots", response_model=list[BotOut])
async def my_bots(
    user: User = Depends(require_staff),
    session: AsyncSession = Depends(get_session),
    redis: Redis = Depends(get_redis),
) -> list[BotOut]:
    """Боты, доступные роли сотрудника, и подключён ли он к ним."""
    result = []
    for bot in TelegramBot:
        if user.role not in BOT_ROLES[bot]:
            continue
        link = await TelegramLinks(session).of_user(bot, user.id)
        result.append(
            BotOut(
                bot=bot,
                username=await LinkCodes(redis).username(bot),
                connected=link is not None,
                alerts_enabled=link is not None and link.alerts_enabled,
            )
        )
    return result


@router.post("/{bot}/link", response_model=LinkOut)
async def create_link(
    bot: TelegramBot,
    user: User = Depends(require_staff),
    redis: Redis = Depends(get_redis),
) -> LinkOut:
    """Одноразовая ссылка: кто её откроет, тот и будет получать сообщения от имени этого сотрудника."""
    _check_access(bot, user)
    codes = LinkCodes(redis)
    username = await codes.username(bot)
    if username is None:
        raise ConflictError("Бот сейчас не работает, попробуйте позже")
    code = await codes.issue(bot, user.id)
    return LinkOut(
        username=username,
        code=code,
        url=f"https://t.me/{username}?start={code}",
        expires_in_seconds=LINK_TTL_SECONDS,
    )


@router.delete("/{bot}", status_code=204)
async def disconnect(
    bot: TelegramBot,
    user: User = Depends(require_staff),
    session: AsyncSession = Depends(get_session),
) -> Response:
    await TelegramLinks(session).disconnect(bot, user.id)
    await session.commit()
    return Response(status_code=204)
