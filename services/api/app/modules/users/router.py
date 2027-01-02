from fastapi import APIRouter, Depends, Response, status

from app.modules.users.deps import (
    get_auth_service,
    get_client_ip,
    get_current_user,
    get_email_confirmation,
    get_password_reset,
)
from app.modules.users.email_confirmation import EmailConfirmation
from app.modules.users.models import User
from app.modules.users.password_reset import PasswordResetService
from app.modules.users.schemas import (
    EmailChangeIn,
    EmailCodeIn,
    LoginRequest,
    PasswordForgotIn,
    PasswordResetIn,
    ProfileIn,
    RefreshRequest,
    RegisterRequest,
    TokenPair,
    UserOut,
)
from app.modules.users.service import AuthService

auth_router = APIRouter(prefix="/auth", tags=["auth"])
users_router = APIRouter(prefix="/users", tags=["users"])


@auth_router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def register(
    body: RegisterRequest,
    service: AuthService = Depends(get_auth_service),
    client_ip: str = Depends(get_client_ip),
) -> User:
    return await service.register(body.email, body.password, client_ip)


@auth_router.post("/login", response_model=TokenPair)
async def login(
    body: LoginRequest,
    service: AuthService = Depends(get_auth_service),
    client_ip: str = Depends(get_client_ip),
) -> TokenPair:
    return await service.login(body.email, body.password, client_ip)


@auth_router.post("/refresh", response_model=TokenPair)
async def refresh(
    body: RefreshRequest, service: AuthService = Depends(get_auth_service)
) -> TokenPair:
    return await service.refresh(body.refresh_token)


@auth_router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    body: RefreshRequest, service: AuthService = Depends(get_auth_service)
) -> Response:
    await service.logout(body.refresh_token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@auth_router.post("/email/verify", status_code=status.HTTP_204_NO_CONTENT)
async def verify_email(
    body: EmailCodeIn,
    user: User = Depends(get_current_user),
    service: EmailConfirmation = Depends(get_email_confirmation),
) -> None:
    """Код из письма. 422: неверный, 409: устарел или попытки закончились."""
    await service.verify(user, body.code)


@auth_router.post("/email/resend", status_code=status.HTTP_204_NO_CONTENT)
async def resend_email_code(
    user: User = Depends(get_current_user),
    service: EmailConfirmation = Depends(get_email_confirmation),
) -> None:
    await service.resend(user)


@auth_router.put("/email", status_code=status.HTTP_204_NO_CONTENT)
async def change_unconfirmed_email(
    body: EmailChangeIn,
    user: User = Depends(get_current_user),
    service: EmailConfirmation = Depends(get_email_confirmation),
) -> None:
    """Исправить почту до подтверждения; на новый адрес уходит новый код."""
    await service.change_email(user, body.email)


@auth_router.post("/password/forgot", status_code=status.HTTP_204_NO_CONTENT)
async def forgot_password(
    body: PasswordForgotIn,
    service: PasswordResetService = Depends(get_password_reset),
    client_ip: str = Depends(get_client_ip),
) -> None:
    """Письмо со ссылкой. Ответ не говорит, есть ли такой аккаунт."""
    await service.request(body.email, client_ip)


@auth_router.post("/password/reset", status_code=status.HTTP_204_NO_CONTENT)
async def reset_password(
    body: PasswordResetIn, service: PasswordResetService = Depends(get_password_reset)
) -> None:
    """Новый пароль по ключу из письма. 409: ссылка устарела или уже использована."""
    await service.reset(body.token, body.password)


@users_router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user)) -> User:
    return user


@users_router.patch("/me", response_model=UserOut)
async def update_me(
    body: ProfileIn,
    user: User = Depends(get_current_user),
    service: AuthService = Depends(get_auth_service),
) -> User:
    """Имя и телефон: подставляются в заявки."""
    return await service.update_profile(user, body)
