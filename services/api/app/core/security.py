"""Пароли, JWT и refresh-токены. Только криптография и разбор токенов, без обращений к БД."""

import asyncio
import hashlib
import hmac
import secrets
import uuid
from base64 import urlsafe_b64decode, urlsafe_b64encode
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import Settings

JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_TYPE = "access"  # noqa: S105  (тип токена в claims, не пароль)

# Argon2id с параметрами по умолчанию библиотеки (рекомендации RFC 9106 для низкой памяти).
_hasher = PasswordHasher()
# Хэш от случайного пароля: при входе с неизвестным email проверяем пароль против него, чтобы
# время ответа не выдавало, существует ли такой аккаунт.
DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


# Хэширование занимает десятки миллисекунд CPU. В event loop оно заблокировало бы все запросы,
# поэтому выполняем в потоке (argon2-cffi отпускает GIL на время вычисления).
async def hash_password(password: str) -> str:
    return await asyncio.to_thread(_hasher.hash, password)


async def verify_password(password_hash: str, password: str) -> bool:
    try:
        return await asyncio.to_thread(_hasher.verify, password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    """True, если хэш создан со старыми параметрами: пересчитываем при удачном входе."""
    return _hasher.check_needs_rehash(password_hash)


class TokenError(Exception):
    """Токен подделан, просрочен или не того типа."""


@dataclass(frozen=True)
class AccessClaims:
    user_id: uuid.UUID
    role: str
    password_stamp: int


def password_stamp(changed_at: datetime | None) -> int:
    """Отметка о действующем пароле для access-токена: после восстановления пароля она другая. Точнее времени выпуска
    токена: то хранится в целых секундах, и вход в ту же секунду пережил бы смену пароля."""
    return int(changed_at.timestamp() * 1_000_000) if changed_at else 0


def create_access_token(
    user_id: uuid.UUID,
    role: str,
    settings: Settings,
    now: datetime | None = None,
    *,
    password_changed_at: datetime | None = None,
) -> str:
    issued_at = now or datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "role": role,
        "type": ACCESS_TOKEN_TYPE,
        "iat": issued_at,
        "exp": issued_at + timedelta(minutes=settings.access_token_ttl_minutes),
        "jti": uuid.uuid4().hex,
        "pwd": password_stamp(password_changed_at),
    }
    return jwt.encode(payload, settings.jwt_secret.get_secret_value(), algorithm=JWT_ALGORITHM)


def decode_access_token(token: str, settings: Settings) -> AccessClaims:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            # Алгоритм задаём явно: иначе токен с alg=none или чужим алгоритмом мог бы пройти.
            algorithms=[JWT_ALGORITHM],
            options={"require": ["exp", "iat", "sub"]},
        )
        if payload.get("type") != ACCESS_TOKEN_TYPE:
            raise TokenError("неверный тип токена")
        return AccessClaims(
            user_id=uuid.UUID(payload["sub"]),
            role=str(payload["role"]),
            password_stamp=int(payload.get("pwd", 0)),
        )
    except (jwt.PyJWTError, ValueError, KeyError) as exc:
        raise TokenError("недействительный токен") from exc


def email_code(nonce: uuid.UUID, settings: Settings) -> str:
    """Код подтверждения почты: 4 цифры, вычисленные из случайного числа и секрета (см. email_confirmation.py)."""
    key = settings.jwt_secret.get_secret_value().encode()
    # Префикс отделяет это применение секрета от подписи токенов.
    digest = hmac.new(key, b"email-code:" + nonce.bytes, hashlib.sha256).digest()
    return f"{int.from_bytes(digest[:8]) % 10_000:04d}"


def _reset_signature(nonce: uuid.UUID, settings: Settings) -> bytes:
    key = settings.jwt_secret.get_secret_value().encode()
    return hmac.new(key, b"password-reset:" + nonce.bytes, hashlib.sha256).digest()


def reset_token(nonce: uuid.UUID, settings: Settings) -> str:
    """Ключ для ссылки восстановления пароля: случайное число и его подпись."""
    return urlsafe_b64encode(nonce.bytes + _reset_signature(nonce, settings)).decode()


def read_reset_token(token: str, settings: Settings) -> uuid.UUID | None:
    """Число из ключа или None, если ключ испорчен или подделан."""
    try:
        raw = urlsafe_b64decode(token.encode("ascii"))
        nonce = uuid.UUID(bytes=raw[:16])
    except ValueError:
        return None
    return nonce if hmac.compare_digest(raw[16:], _reset_signature(nonce, settings)) else None


def new_refresh_token() -> tuple[str, str]:
    """Возвращает (токен для клиента, хэш для БД). В БД сырой токен не хранится."""
    raw = secrets.token_urlsafe(32)
    return raw, hash_refresh_token(raw)


def hash_refresh_token(raw: str) -> str:
    # У токена 256 бит энтропии, подбор невозможен, поэтому медленный Argon2 не нужен:
    # быстрый SHA-256 позволяет искать токен в БД по индексу.
    return hashlib.sha256(raw.encode()).hexdigest()
