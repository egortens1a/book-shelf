"""ЛР6: HTML-интерфейс на Jinja2 поверх REST API и сервисного слоя.

БД не нужна: сессия подменяется моком, данные отдают замоканные сервисы
и репозитории. Проверяется то, за что отвечает веб-слой: вход через cookie,
права, рендер, Post/Redirect/Get с коммитом или откатом, HTML вместо JSON.
"""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import unquote

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, make_transient_to_detached

from app.core import db
from app.core.errors import NoActiveSubscription, Unauthorized
from app.core.security import create_access_token
from app.main import create_app
from app.models import (
    AccessType,
    Book,
    BookCopy,
    BookStatus,
    CopyStatus,
    Reservation,
    ReservationStatus,
    RoleTypes,
    User,
    UserStatus,
)
from app.repositories import UserRepository
from app.services.catalog_service import CatalogService
from app.services.directory_service import DirectoryService
from app.services.reservation_service import ReservationService
from app.services.user_service import UserService
from app.web.deps import TOKEN_COOKIE
from app.web.templating import FLASH_COOKIE

READER = User(id=1, full_name="Анна Читатель", email="reader@example.com", role_id=1, status=UserStatus.ACTIVE)
LIBRARIAN = User(id=2, full_name="Ольга Библиотекарь", email="lib@example.com", role_id=2, status=UserStatus.ACTIVE)
ROLES = {READER.id: RoleTypes.READER, LIBRARIAN.id: RoleTypes.LIBRARIAN}


@pytest.fixture
def session(monkeypatch):
    session = MagicMock(spec=AsyncSession)
    session.info = {}
    session.__aenter__.return_value = session
    monkeypatch.setattr(db, "session_factory", lambda: session)
    return session


@pytest.fixture
def users(monkeypatch):
    by_id = {READER.id: READER, LIBRARIAN.id: LIBRARIAN}
    monkeypatch.setattr(UserRepository, "get_by_id", AsyncMock(side_effect=lambda user_id: by_id.get(user_id)))
    monkeypatch.setattr(UserService, "get_role_name", AsyncMock(side_effect=lambda user_id: ROLES.get(user_id)))


@pytest.fixture
async def client(session, users):
    app = create_app()
    app.state.notification_publisher = None
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client


def login_as(client: httpx.AsyncClient, user: User) -> None:
    client.cookies.set(TOKEN_COOKIE, create_access_token(user_id=user.id, role_id=user.role_id))


def flash_of(response: httpx.Response) -> dict:
    return json.loads(unquote(response.cookies[FLASH_COOKIE]))


def book(**overrides) -> Book:
    data = dict(
        id=42, title="Капитанская дочка", description="Повесть", publication_year=1836,
        status=BookStatus.PUBLISHED, access_type=AccessType.NONE, authors=[], genres=[],
    )
    return Book(**(data | overrides))


async def test_root_redirects_to_landing_for_guest(client):
    response = await client.get("/")
    assert response.status_code == 302
    assert response.headers["location"] == "/web"

    page = await client.get("/web")
    assert page.status_code == 200
    assert "text/html" in page.headers["content-type"]
    assert 'href="/web/login"' in page.text


async def test_protected_page_redirects_guest_to_login(client):
    response = await client.get("/web/books?title=abc")
    assert response.status_code == 303
    assert response.headers["location"] == "/web/login?next=/web/books%3Ftitle%3Dabc"


async def test_login_sets_httponly_cookie(client, monkeypatch):
    monkeypatch.setattr(UserService, "authenticate", AsyncMock(return_value=READER))

    response = await client.post(
        "/web/login", data={"email": READER.email, "password": "secret-pass", "next": "/web/books"}
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/web/books"
    cookie = next(h for h in response.headers.get_list("set-cookie") if h.startswith(TOKEN_COOKIE))
    assert "HttpOnly" in cookie
    assert "samesite=lax" in cookie.lower()


async def test_login_does_not_redirect_outside_interface(client, monkeypatch):
    monkeypatch.setattr(UserService, "authenticate", AsyncMock(return_value=READER))

    response = await client.post(
        "/web/login", data={"email": READER.email, "password": "secret-pass", "next": "https://evil.example"}
    )

    assert response.headers["location"] == "/web"


async def test_wrong_password_shows_error_on_form(client, monkeypatch):
    monkeypatch.setattr(
        UserService, "authenticate", AsyncMock(side_effect=Unauthorized("Неверный email или пароль"))
    )

    response = await client.post("/web/login", data={"email": "x@example.com", "password": "wrong-pass"})

    assert response.status_code == 401
    assert "Неверный email или пароль" in response.text
    assert TOKEN_COOKIE not in response.cookies


async def test_catalog_renders_books_with_autoescape(client, monkeypatch):
    search = AsyncMock(return_value=[book(title="<script>alert(1)</script>")])
    monkeypatch.setattr(CatalogService, "search_books", search)
    monkeypatch.setattr(DirectoryService, "list_genres", AsyncMock(return_value=[]))
    monkeypatch.setattr(DirectoryService, "list_authors", AsyncMock(return_value=[]))
    login_as(client, READER)

    response = await client.get("/web/books?title=дочка&genre_id=")

    assert response.status_code == 200
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in response.text
    assert "<script>alert(1)</script>" not in response.text
    # Пустой фильтр жанра не ломает запрос, а в сервис уходит то же, что из REST API.
    assert search.await_args.kwargs["title"] == "дочка"
    assert search.await_args.kwargs["genre_id"] is None


def reservation() -> Reservation:
    now = datetime.now(timezone.utc)
    copy = BookCopy(id=3, book_id=42, inventory_number="INV-042", status=CopyStatus.RESERVED, book=book())
    return Reservation(
        id=4, user_id=READER.id, copy_id=3, copy=copy, status=ReservationStatus.CREATED,
        created_at=now, pickup_deadline=now + timedelta(hours=48),
    )


async def test_reserve_commits_and_redirects_with_message(client, session, monkeypatch):
    reserve = AsyncMock(return_value=reservation())
    monkeypatch.setattr(ReservationService, "reserve", reserve)
    monkeypatch.setattr(ReservationService, "get_card", AsyncMock(return_value=reservation()))
    login_as(client, READER)

    response = await client.post("/web/books/42/reserve")

    assert response.status_code == 303
    assert response.headers["location"] == "/web/me#reservations"
    reserve.assert_awaited_once_with(READER.id, 42)
    session.commit.assert_awaited()
    session.rollback.assert_not_awaited()
    flash = flash_of(response)
    assert flash["kind"] == "ok"
    assert "«Капитанская дочка» забронирована" in flash["text"]


async def test_business_rule_violation_rolls_back_and_shows_reason(client, session, monkeypatch):
    monkeypatch.setattr(
        ReservationService, "reserve",
        AsyncMock(side_effect=NoActiveSubscription("Для бронирования нужна активная подписка")),
    )
    login_as(client, READER)

    response = await client.post("/web/books/42/reserve")

    assert response.status_code == 303
    assert response.headers["location"] == "/web/books/42"
    session.rollback.assert_awaited_once()
    assert flash_of(response) == {"kind": "error", "text": "Для бронирования нужна активная подписка"}


async def test_flash_message_is_shown_once(client):
    client.cookies.set(FLASH_COOKIE, "%7B%22kind%22%3A%20%22ok%22%2C%20%22text%22%3A%20%22%D0%93%D0%BE%D1%82%D0%BE%D0%B2%D0%BE%22%7D")

    response = await client.get("/web")

    assert "Готово" in response.text
    assert any(h.startswith(f"{FLASH_COOKIE}=") and "Max-Age=0" in h for h in response.headers.get_list("set-cookie"))


async def test_reader_gets_html_403_on_librarian_page(client):
    login_as(client, READER)

    response = await client.get("/web/librarian/books")

    assert response.status_code == 403
    assert "text/html" in response.headers["content-type"]
    assert "Доступ запрещён" in response.text


async def test_error_page_survives_session_rollback(client, session, monkeypatch):
    """Rollback делает ORM-объекты просроченными: шапка страницы не должна их читать."""
    reader = User(id=1, full_name="Анна Читатель", email="reader@example.com", role_id=1, status=UserStatus.ACTIVE)
    monkeypatch.setattr(UserRepository, "get_by_id", AsyncMock(return_value=reader))

    def expire_user():
        make_transient_to_detached(reader)
        with Session() as orm_session:
            orm_session.add(reader)
            orm_session.expire(reader)
            orm_session.expunge(reader)

    session.rollback.side_effect = expire_user
    login_as(client, READER)

    response = await client.get("/web/librarian/books")

    session.rollback.assert_awaited_once()
    assert response.status_code == 403
    assert "Анна Читатель" in response.text


async def test_librarian_creates_draft_through_catalog_service(client, session, monkeypatch):
    create = AsyncMock(return_value=book(id=77, title="Новая книга", status=BookStatus.DRAFT))
    monkeypatch.setattr(CatalogService, "create_book_draft", create)
    login_as(client, LIBRARIAN)

    response = await client.post(
        "/web/librarian/books/new",
        data={"title": "Новая книга", "description": "Описание", "publication_year": "",
              "author_ids": ["1", "2"], "genre_ids": ["3"]},
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/web/librarian/books/77"
    create.assert_awaited_once_with(
        title="Новая книга", description="Описание", publication_year=None,
        author_ids=[1, 2], genre_ids=[3],
    )
    session.commit.assert_awaited()


async def test_invalid_book_form_is_rendered_again_with_errors(client, monkeypatch):
    monkeypatch.setattr(DirectoryService, "list_genres", AsyncMock(return_value=[]))
    monkeypatch.setattr(DirectoryService, "list_authors", AsyncMock(return_value=[]))
    login_as(client, LIBRARIAN)

    response = await client.post(
        "/web/librarian/books/new", data={"title": "Книга", "description": "Описание", "publication_year": "0"}
    )

    assert response.status_code == 422
    assert "Год издания: должно быть не меньше 1" in response.text
    assert 'value="Книга"' in response.text


async def test_rest_api_still_answers_json(client):
    response = await client.get("/books")

    assert response.status_code == 401
    assert response.json() == {"detail": "Not authenticated"}
