from typing import Literal, TypedDict
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Book, BookCopy, Reservation
from app.repositories.notification_repo import NotificationRepository


NOTIFICATION_EVENTS_KEY = "notification_events"

EventType = Literal["BookPublished", "CopyReleased", "ReservationCreated"]


class NotificationEvent(TypedDict):
    event_id: str
    type: EventType
    book_id: int
    recipient_ids: list[int]
    payload: dict[str, str | int]


class NotificationEvents:
    """Собирает события для отправки после коммита запроса."""

    def __init__(self, session: AsyncSession) -> None:
        self.events: list[NotificationEvent] | None = session.info.get(NOTIFICATION_EVENTS_KEY)
        self.recipients = NotificationRepository(session)

    async def book_published(self, book: Book) -> None:
        if self.events is not None:
            self._add(
                self.events,
                "BookPublished",
                book.id,
                await self.recipients.interested_readers(book.id),
                {"title": book.title},
            )

    async def copy_released(self, copy: BookCopy) -> None:
        if self.events is None:
            return
        self._add(
            self.events,
            "CopyReleased",
            copy.book_id,
            await self.recipients.waiting_readers(copy.book_id),
            {"title": await self.recipients.book_title(copy.book_id), "copy_id": copy.id},
        )

    async def reservation_created(self, book: Book, copy: BookCopy, reservation: Reservation) -> None:
        if self.events is None:
            return
        # Экземпляр мог освободиться и снова забронироваться в одной транзакции.
        self.events[:] = [
            event for event in self.events
            if event["type"] != "CopyReleased" or event["payload"]["copy_id"] != copy.id
        ]
        self._add(
            self.events,
            "ReservationCreated",
            book.id,
            await self.recipients.librarians(),
            {
                "title": book.title,
                "inventory_number": copy.inventory_number,
                "pickup_deadline": reservation.pickup_deadline.isoformat(),
            },
        )

    @staticmethod
    def _add(
        events: list[NotificationEvent],
        event_type: EventType,
        book_id: int,
        recipient_ids: list[int],
        payload: dict[str, str | int],
    ) -> None:
        events.append({
            "event_id": str(uuid4()),
            "type": event_type,
            "book_id": book_id,
            "recipient_ids": recipient_ids,
            "payload": payload,
        })
