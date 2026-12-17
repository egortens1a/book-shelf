"""Раздел библиотекаря: книги (создание, редактирование, публикация),
экземпляры и выдача по броням."""

from typing import Annotated

from fastapi import APIRouter, Form, Request, status
from fastapi.responses import Response
from pydantic import ValidationError

from app.api.deps import SessionDep
from app.api.routers import catalog as catalog_api
from app.api.routers import copies as copies_api
from app.api.routers import directory as directory_api
from app.api.routers import reservations as reservations_api
from app.core.errors import ServiceError
from app.models import AccessType, ReservationStatus
from app.schemas.book_copy import BookCopyCreate
from app.schemas.catalog import BookDraftCreate, BookUpdate, ElectronicVersionUpdate
from app.web.deps import LibrarianViewer
from app.web.forms import error_message, optional_int, perform
from app.web.services import Catalog, Copies, Directory, Fines, Reservations
from app.web.templating import WEB_PREFIX, format_money, redirect, render

router = APIRouter(prefix=f"{WEB_PREFIX}/librarian", include_in_schema=False)

BOOKS_URL = f"{WEB_PREFIX}/librarian/books"
RESERVATIONS_URL = f"{WEB_PREFIX}/librarian/reservations"


def manage_url(book_id: int) -> str:
    return f"{BOOKS_URL}/{book_id}"


# ---------- книги ----------

@router.get("/books")
async def books(
    request: Request, viewer: LibrarianViewer, catalog: Catalog, title: str | None = None
) -> Response:
    title = (title or "").strip()
    items = await catalog_api.librarian_search(
        catalog, title=title or None, author_id=None, genre_id=None, limit=100, offset=0
    )
    return render(request, "librarian/books.html", {"books": items, "title": title})


async def _form_context(directory: Directory, **extra) -> dict:
    return {
        "genres": await directory_api.list_genres(directory),
        "authors": await directory_api.list_authors(directory),
        **extra,
    }


def _form_values(title, description, publication_year, author_ids, genre_ids) -> dict:
    return {
        "title": title,
        "description": description,
        "publication_year": publication_year or "",
        "author_ids": author_ids or [],
        "genre_ids": genre_ids or [],
    }


@router.get("/books/new")
async def new_book_page(request: Request, viewer: LibrarianViewer, directory: Directory) -> Response:
    context = await _form_context(directory, form=_form_values("", "", None, [], []), book=None)
    return render(request, "librarian/book_form.html", context)


@router.post("/books/new")
async def create_book(
    request: Request,
    viewer: LibrarianViewer,
    session: SessionDep,
    catalog: Catalog,
    directory: Directory,
    title: Annotated[str, Form()],
    description: Annotated[str, Form()] = "",
    publication_year: Annotated[str | None, Form()] = None,
    author_ids: Annotated[list[int] | None, Form()] = None,
    genre_ids: Annotated[list[int] | None, Form()] = None,
) -> Response:
    try:
        data = BookDraftCreate(
            title=title,
            description=description,
            publication_year=optional_int(publication_year),
            author_ids=author_ids or [],
            genre_ids=genre_ids or [],
        )
        book = await catalog_api.create_draft(data, catalog)
    except (ServiceError, ValidationError) as exc:
        await session.rollback()
        values = _form_values(title, description, publication_year, author_ids, genre_ids)
        context = await _form_context(directory, form=values, book=None, error=error_message(exc))
        return render(
            request, "librarian/book_form.html", context,
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    await session.commit()
    return redirect(manage_url(book.id), f"Черновик «{book.title}» создан")


@router.get("/books/{book_id}")
async def manage_book(
    request: Request, book_id: int, viewer: LibrarianViewer, catalog: Catalog, copies: Copies
) -> Response:
    book = await catalog_api.librarian_get_book(book_id, catalog)
    return render(
        request,
        "librarian/book_manage.html",
        {
            "book": book,
            "copies": await copies_api.list_copies(book_id, copies),
            "access_types": list(AccessType),
        },
    )


@router.get("/books/{book_id}/edit")
async def edit_book_page(
    request: Request, book_id: int, viewer: LibrarianViewer, catalog: Catalog, directory: Directory
) -> Response:
    book = await catalog_api.librarian_get_book(book_id, catalog)
    values = _form_values(
        book.title,
        book.description,
        book.publication_year,
        [author.id for author in book.authors],
        [genre.id for genre in book.genres],
    )
    context = await _form_context(directory, form=values, book=book)
    return render(request, "librarian/book_form.html", context)


@router.post("/books/{book_id}/edit")
async def update_book(
    request: Request,
    book_id: int,
    viewer: LibrarianViewer,
    session: SessionDep,
    catalog: Catalog,
    directory: Directory,
    title: Annotated[str, Form()],
    description: Annotated[str, Form()] = "",
    publication_year: Annotated[str | None, Form()] = None,
    author_ids: Annotated[list[int] | None, Form()] = None,
    genre_ids: Annotated[list[int] | None, Form()] = None,
) -> Response:
    try:
        data = BookUpdate(
            title=title,
            description=description,
            publication_year=optional_int(publication_year),
            author_ids=author_ids or [],
            genre_ids=genre_ids or [],
        )
        book = await catalog_api.update_book(data, book_id, catalog)
    except (ServiceError, ValidationError) as exc:
        await session.rollback()
        book = await catalog_api.librarian_get_book(book_id, catalog)
        values = _form_values(title, description, publication_year, author_ids, genre_ids)
        context = await _form_context(directory, form=values, book=book, error=error_message(exc))
        return render(
            request, "librarian/book_form.html", context,
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    await session.commit()
    return redirect(manage_url(book.id), "Изменения сохранены")


@router.post("/books/{book_id}/publish")
async def publish_book(book_id: int, viewer: LibrarianViewer, session: SessionDep, catalog: Catalog) -> Response:
    return await perform(
        session,
        lambda: catalog_api.publish_book(book_id, catalog),
        success_url=manage_url(book_id),
        success_message="Книга опубликована и появилась в каталоге",
        failure_url=manage_url(book_id),
    )


@router.post("/books/{book_id}/archive")
async def archive_book(book_id: int, viewer: LibrarianViewer, session: SessionDep, catalog: Catalog) -> Response:
    return await perform(
        session,
        lambda: catalog_api.archive_book(book_id, catalog),
        success_url=manage_url(book_id),
        success_message="Книга перенесена в архив",
        failure_url=manage_url(book_id),
    )


@router.post("/books/{book_id}/delete")
async def delete_book(book_id: int, viewer: LibrarianViewer, session: SessionDep, catalog: Catalog) -> Response:
    return await perform(
        session,
        lambda: catalog_api.delete_draft(book_id, catalog),
        success_url=BOOKS_URL,
        success_message="Черновик удалён",
        failure_url=manage_url(book_id),
    )


@router.post("/books/{book_id}/electronic")
async def set_electronic(
    book_id: int,
    viewer: LibrarianViewer,
    session: SessionDep,
    catalog: Catalog,
    access_type: Annotated[str, Form()],
    text_content: Annotated[str | None, Form()] = None,
) -> Response:
    return await perform(
        session,
        lambda: catalog_api.set_electronic(
            book_id,
            ElectronicVersionUpdate(access_type=access_type, text_content=(text_content or None)),
            catalog,
        ),
        success_url=manage_url(book_id),
        success_message="Электронная версия сохранена",
        failure_url=manage_url(book_id),
    )


# ---------- экземпляры ----------

@router.post("/books/{book_id}/copies")
async def register_copy(
    book_id: int,
    viewer: LibrarianViewer,
    session: SessionDep,
    copies: Copies,
    inventory_number: Annotated[str, Form()],
) -> Response:
    return await perform(
        session,
        lambda: copies_api.register_copy(
            book_id, BookCopyCreate(inventory_number=inventory_number.strip()), copies
        ),
        success_url=manage_url(book_id),
        success_message=lambda c: f"Экземпляр {c.inventory_number} поставлен на учёт",
        failure_url=manage_url(book_id),
    )


@router.post("/books/{book_id}/copies/{copy_id}/write-off")
async def write_off_copy(
    book_id: int, copy_id: int, viewer: LibrarianViewer, session: SessionDep, copies: Copies
) -> Response:
    return await perform(
        session,
        lambda: copies_api.write_off_copy(copy_id, copies),
        success_url=manage_url(book_id),
        success_message=lambda c: f"Экземпляр {c.inventory_number} списан",
        failure_url=manage_url(book_id),
    )


# ---------- брони и выдача ----------

@router.get("/reservations")
async def reservations_page(
    request: Request,
    viewer: LibrarianViewer,
    reservations: Reservations,
    fines: Fines,
    status: str | None = None,
    inventory_number: str | None = None,
) -> Response:
    status_filter = ReservationStatus(status) if status in ReservationStatus.__members__ else None
    inventory_number = (inventory_number or "").strip()
    items = await reservations_api.list_reservations(
        reservations,
        fines,
        status_filter=status_filter,
        user_id=None,
        inventory_number=inventory_number or None,
        limit=100,
        offset=0,
    )
    return render(
        request,
        "librarian/reservations.html",
        {
            "reservations": items,
            "statuses": list(ReservationStatus),
            "filters": {"status": status_filter, "inventory_number": inventory_number},
            # После выдачи или приёма вернуться к тому же отфильтрованному списку.
            "back": request.url.path + (f"?{request.url.query}" if request.url.query else ""),
        },
    )


def _back(back: str | None) -> str:
    """Возврат к тому же отфильтрованному списку."""
    return back if back and back.startswith(RESERVATIONS_URL) else RESERVATIONS_URL


@router.post("/reservations/{reservation_id}/issue")
async def issue(
    reservation_id: int,
    viewer: LibrarianViewer,
    session: SessionDep,
    reservations: Reservations,
    fines: Fines,
    back: Annotated[str | None, Form()] = None,
) -> Response:
    return await perform(
        session,
        lambda: reservations_api.issue(reservation_id, reservations, fines),
        success_url=_back(back),
        success_message=lambda r: f"Книга «{r.book_title}» выдана, экземпляр {r.inventory_number}",
        failure_url=_back(back),
    )


def _fine_note(result) -> str:
    if result.fine is None:
        return ""
    return f". Начислен штраф {format_money(result.fine.amount)}"


@router.post("/reservations/{reservation_id}/return")
async def return_book(
    reservation_id: int,
    viewer: LibrarianViewer,
    session: SessionDep,
    reservations: Reservations,
    fines: Fines,
    back: Annotated[str | None, Form()] = None,
) -> Response:
    return await perform(
        session,
        lambda: reservations_api.return_book(reservation_id, reservations, fines),
        success_url=_back(back),
        success_message=lambda r: f"Книга «{r.reservation.book_title}» принята{_fine_note(r)}",
        failure_url=_back(back),
    )


@router.post("/reservations/{reservation_id}/lost")
async def mark_lost(
    reservation_id: int,
    viewer: LibrarianViewer,
    session: SessionDep,
    reservations: Reservations,
    fines: Fines,
    back: Annotated[str | None, Form()] = None,
) -> Response:
    return await perform(
        session,
        lambda: reservations_api.mark_lost(reservation_id, reservations, fines),
        success_url=_back(back),
        success_message=lambda r: f"Экземпляр {r.reservation.inventory_number} отмечен утерянным{_fine_note(r)}",
        failure_url=_back(back),
    )
