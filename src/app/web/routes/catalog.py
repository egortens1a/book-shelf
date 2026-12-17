"""Каталог: список книг, карточка, чтение и действия читателя с книгой.

Данные берутся вызовом обработчиков REST API (app.api.routers.*): страница
получает те же DTO, что и JSON-клиент, а изменения проходят через тот же
сервисный слой.
"""

from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from app.api.deps import SessionDep
from app.api.routers import catalog as catalog_api
from app.api.routers import directory as directory_api
from app.api.routers import ratings as ratings_api
from app.api.routers import reading as reading_api
from app.api.routers import reservations as reservations_api
from app.api.routers import wishlist as wishlist_api
from app.core.errors import BookNotFound
from app.models import ReservationStatus
from app.schemas.rating import RatingIn
from app.schemas.reservation import ReservationCreate
from app.web.deps import CurrentViewer, ReaderViewer
from app.web.forms import optional_int, perform
from app.web.services import Catalog, Copies, Directory, Fines, Ratings, Reading, Reservations, Wishlist
from app.web.templating import WEB_PREFIX, format_datetime, redirect, render

router = APIRouter(prefix=f"{WEB_PREFIX}/books", include_in_schema=False)

PAGE_SIZE = 12
ACTIVE_STATUSES = (ReservationStatus.CREATED, ReservationStatus.ISSUED)


def card_url(book_id: int) -> str:
    return f"{WEB_PREFIX}/books/{book_id}"


@router.get("")
async def book_list(
    request: Request,
    viewer: CurrentViewer,
    catalog: Catalog,
    directory: Directory,
    title: str | None = None,
    genre_id: str | None = None,
    author_id: str | None = None,
    page: int = 1,
) -> Response:
    page = max(page, 1)
    filters = {
        "title": (title or "").strip(),
        "genre_id": optional_int(genre_id),
        "author_id": optional_int(author_id),
    }
    # Берём на одну книгу больше страницы, чтобы понять, есть ли следующая.
    books = await catalog_api.search_books(
        catalog,
        title=filters["title"] or None,
        author_id=filters["author_id"],
        genre_id=filters["genre_id"],
        limit=PAGE_SIZE + 1,
        offset=(page - 1) * PAGE_SIZE,
    )
    return render(
        request,
        "books/list.html",
        {
            "books": books[:PAGE_SIZE],
            "has_next": len(books) > PAGE_SIZE,
            "page": page,
            "filters": filters,
            "genres": await directory_api.list_genres(directory),
            "authors": await directory_api.list_authors(directory),
        },
    )


@router.get("/{book_id}")
async def book_card(
    request: Request,
    book_id: int,
    viewer: CurrentViewer,
    catalog: Catalog,
    copies: Copies,
    ratings: Ratings,
    reservations: Reservations,
    fines: Fines,
    wishlist: Wishlist,
) -> Response:
    try:
        card = await catalog_api.get_book_card(book_id, catalog, copies, ratings)
    except BookNotFound:
        # Черновик или архив читатель не видит, а библиотекарь работает с ним в своём разделе.
        if viewer.is_librarian:
            return redirect(f"{WEB_PREFIX}/librarian/books/{book_id}")
        raise

    context = {
        "book": card,
        "reviews": await ratings_api.list_book_ratings(book_id, ratings),
        "in_wishlist": False,
        "my_rating": None,
        "active_reservation": None,
    }
    if viewer.is_reader:
        my_books = await wishlist_api.my_wishlist(viewer.user, wishlist)
        my_reservations = await reservations_api.my_reservations(viewer.user, reservations, fines)
        context["in_wishlist"] = any(book.id == book_id for book in my_books)
        context["my_rating"] = await ratings.get_user_rating(viewer.user.id, book_id)
        context["active_reservation"] = next(
            (r for r in my_reservations if r.book_id == book_id and r.status in ACTIVE_STATUSES),
            None,
        )
    return render(request, "books/card.html", context)


@router.get("/{book_id}/read")
async def read_book(
    request: Request,
    book_id: int,
    viewer: ReaderViewer,
    catalog: Catalog,
    reading: Reading,
) -> Response:
    content = await reading_api.read_book(book_id, viewer.user, reading)
    book = await catalog.get_published_book(book_id)
    return render(request, "books/read.html", {"book": book, "content": content})


# ---------- действия читателя ----------

@router.post("/{book_id}/reserve")
async def reserve(
    book_id: int,
    viewer: ReaderViewer,
    session: SessionDep,
    reservations: Reservations,
    fines: Fines,
) -> Response:
    return await perform(
        session,
        lambda: reservations_api.reserve(ReservationCreate(book_id=book_id), viewer.user, reservations, fines),
        success_url=f"{WEB_PREFIX}/me#reservations",
        success_message=lambda r: (
            f"Книга «{r.book_title}» забронирована, экземпляр {r.inventory_number}. "
            f"Заберите её до {format_datetime(r.pickup_deadline)}"
        ),
        failure_url=card_url(book_id),
    )


@router.post("/{book_id}/wishlist")
async def add_to_wishlist(
    book_id: int, viewer: ReaderViewer, session: SessionDep, wishlist: Wishlist
) -> Response:
    return await perform(
        session,
        lambda: wishlist_api.add_to_wishlist(book_id, viewer.user, wishlist),
        success_url=card_url(book_id),
        success_message="Книга добавлена в список «Хочу прочитать»",
        failure_url=card_url(book_id),
    )


@router.post("/{book_id}/wishlist/remove")
async def remove_from_wishlist(
    book_id: int,
    viewer: ReaderViewer,
    session: SessionDep,
    wishlist: Wishlist,
    back: Annotated[str | None, Form()] = None,
) -> Response:
    target = f"{WEB_PREFIX}/me#wishlist" if back == "me" else card_url(book_id)
    return await perform(
        session,
        lambda: wishlist_api.remove_from_wishlist(book_id, viewer.user, wishlist),
        success_url=target,
        success_message="Книга убрана из списка «Хочу прочитать»",
        failure_url=target,
    )


@router.post("/{book_id}/rating")
async def rate_book(
    book_id: int,
    viewer: ReaderViewer,
    session: SessionDep,
    ratings: Ratings,
    score: Annotated[int, Form()],
    comment: Annotated[str | None, Form()] = None,
) -> Response:
    return await perform(
        session,
        lambda: ratings_api.rate_book(book_id, RatingIn(score=score, comment=comment), viewer.user, ratings),
        success_url=card_url(book_id),
        success_message="Оценка сохранена",
        failure_url=card_url(book_id),
    )


@router.post("/{book_id}/rating/delete")
async def delete_rating(
    book_id: int, viewer: ReaderViewer, session: SessionDep, ratings: Ratings
) -> Response:
    return await perform(
        session,
        lambda: ratings_api.delete_rating(book_id, viewer.user, ratings),
        success_url=card_url(book_id),
        success_message="Оценка удалена",
        failure_url=card_url(book_id),
    )
