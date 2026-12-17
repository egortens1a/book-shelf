"""Главная страница, вход, регистрация и выход."""

from typing import Annotated

from fastapi import APIRouter, Form, Request, status
from fastapi.responses import RedirectResponse, Response
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import ValidationError

from app.api.deps import SessionDep
from app.api.routers import auth as auth_api
from app.api.routers import catalog as catalog_api
from app.core.config import get_settings
from app.core.errors import Forbidden, ServiceError, Unauthorized
from app.core.security import create_access_token
from app.schemas.user import UserRegister
from app.web.deps import TOKEN_COOKIE, OptionalViewer
from app.web.forms import error_message
from app.web.services import Catalog, Users
from app.web.templating import WEB_PREFIX, redirect, render

root_router = APIRouter(include_in_schema=False)
router = APIRouter(prefix=WEB_PREFIX, include_in_schema=False)


@root_router.get("/")
async def root() -> RedirectResponse:
    return RedirectResponse(WEB_PREFIX, status_code=status.HTTP_302_FOUND)


@router.get("")
async def index(request: Request, viewer: OptionalViewer, catalog: Catalog) -> Response:
    books = []
    if viewer is not None:
        books = await catalog_api.search_books(
            catalog, title=None, author_id=None, genre_id=None, limit=6, offset=0
        )
    return render(request, "index.html", {"books": books})


def safe_next(target: str | None) -> str:
    """Возврат только на страницы интерфейса: защита от открытого редиректа."""
    if target and target.startswith(WEB_PREFIX) and not target.startswith("//"):
        return target
    return WEB_PREFIX


def set_token_cookie(request: Request, response: Response, token: str) -> None:
    response.set_cookie(
        TOKEN_COOKIE,
        token,
        max_age=get_settings().access_token_expire_minutes * 60,
        httponly=True,  # недоступен JavaScript
        samesite="lax",  # не уходит с POST-запросами чужих сайтов
        secure=request.url.scheme == "https",
        path="/",
    )


# ---------- вход ----------

@router.get("/login")
async def login_page(request: Request, viewer: OptionalViewer, next: str | None = None) -> Response:
    if viewer is not None:
        return redirect(safe_next(next))
    return render(request, "auth/login.html", {"next": safe_next(next), "email": ""})


@router.post("/login")
async def login(
    request: Request,
    users: Users,
    email: Annotated[str, Form()],
    password: Annotated[str, Form()],
    next: Annotated[str, Form()] = WEB_PREFIX,
) -> Response:
    try:
        # Тот же обработчик, что и POST /login в REST API.
        token = await auth_api.login(OAuth2PasswordRequestForm(username=email, password=password), users)
    except (Unauthorized, Forbidden) as exc:
        code = status.HTTP_403_FORBIDDEN if isinstance(exc, Forbidden) else status.HTTP_401_UNAUTHORIZED
        return render(
            request,
            "auth/login.html",
            {"next": safe_next(next), "email": email, "error": str(exc)},
            status_code=code,
        )
    response = redirect(safe_next(next), "Вы вошли в систему")
    set_token_cookie(request, response, token.access_token)
    return response


# ---------- регистрация ----------

@router.get("/register")
async def register_page(request: Request, viewer: OptionalViewer) -> Response:
    if viewer is not None:
        return redirect(WEB_PREFIX)
    return render(request, "auth/register.html", {"form": {}})


@router.post("/register")
async def register(
    request: Request,
    session: SessionDep,
    users: Users,
    full_name: Annotated[str, Form()],
    email: Annotated[str, Form()],
    password: Annotated[str, Form()],
) -> Response:
    try:
        data = UserRegister(full_name=full_name, email=email, password=password)
        user = await auth_api.register(data, users)
    except (ServiceError, ValidationError) as exc:
        await session.rollback()
        return render(
            request,
            "auth/register.html",
            {"form": {"full_name": full_name, "email": email}, "error": error_message(exc)},
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    await session.commit()
    response = redirect(f"{WEB_PREFIX}/me", "Аккаунт создан. Добро пожаловать!")
    set_token_cookie(request, response, create_access_token(user_id=user.id, role_id=user.role_id))
    return response


@router.post("/logout")
async def logout() -> Response:
    response = redirect(WEB_PREFIX, "Вы вышли из системы")
    response.delete_cookie(TOKEN_COOKIE, path="/")
    return response
