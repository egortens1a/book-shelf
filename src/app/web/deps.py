"""Аутентификация веб-интерфейса.

Браузер не умеет сам подставлять заголовок Authorization, поэтому JWT,
выданный тем же UserService и create_access_token, что и в REST API, хранится
в HttpOnly-cookie. Проверка токена общая с API: user_from_token.
"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request

from app.api.deps import SessionDep, user_from_token
from app.core.errors import Forbidden, Unauthorized
from app.models import RoleTypes, User
from app.services.user_service import UserService

TOKEN_COOKIE = "bookshelf_token"


@dataclass(frozen=True)
class Viewer:
    """Кто открыл страницу: пользователь и его роль из БД."""

    user: User
    role: RoleTypes
    # Копия для шапки: после rollback атрибуты user просрочены, и страница ошибки
    # не смогла бы прочитать их без обращения к БД.
    full_name: str

    @property
    def is_reader(self) -> bool:
        return self.role == RoleTypes.READER

    @property
    def is_librarian(self) -> bool:
        return self.role == RoleTypes.LIBRARIAN

    @property
    def is_admin(self) -> bool:
        return self.role == RoleTypes.ADMIN


class LoginRequired(Exception):
    """Страница требует входа: обработчик перенаправит на /web/login."""


async def get_optional_viewer(request: Request, session: SessionDep) -> Viewer | None:
    viewer = None
    token = request.cookies.get(TOKEN_COOKIE)
    if token:
        try:
            user = await user_from_token(token, session)
        except (Unauthorized, Forbidden):
            # Истёкший токен или заблокированный пользователь: как будто не входил.
            user = None
        if user is not None:
            role = await UserService(session).get_role_name(user.id)
            viewer = Viewer(user=user, role=role, full_name=user.full_name)
    # Шаблоны (в том числе страница ошибки) берут viewer отсюда.
    request.state.viewer = viewer
    return viewer


OptionalViewer = Annotated[Viewer | None, Depends(get_optional_viewer)]


async def get_viewer(viewer: OptionalViewer) -> Viewer:
    if viewer is None:
        raise LoginRequired()
    return viewer


CurrentViewer = Annotated[Viewer, Depends(get_viewer)]


def require_web_role(*roles: RoleTypes):
    async def dependency(viewer: CurrentViewer) -> Viewer:
        if viewer.role not in roles:
            raise Forbidden("Эта страница недоступна для вашей роли")
        return viewer

    return dependency


ReaderViewer = Annotated[Viewer, Depends(require_web_role(RoleTypes.READER))]
LibrarianViewer = Annotated[Viewer, Depends(require_web_role(RoleTypes.LIBRARIAN))]
