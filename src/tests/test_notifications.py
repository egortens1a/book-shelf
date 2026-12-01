import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import aio_pika
import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import db
from app.core.config import Settings
from app.core.security import create_access_token
from app.main import create_app
from app.models import Book, BookCopy, BookStatus, CopyStatus, Reservation, ReservationStatus, User, UserStatus
from app.repositories import BookCopyRepository, BookRepository, FineRepository, ReservationRepository, UserRepository
from app.repositories.notification_repo import NotificationRepository
from app.services.fine_service import FineService
from app.services.notification_events import NOTIFICATION_EVENTS_KEY, NotificationEvent, NotificationEvents
from app.services.notification_publisher import NotificationPublisher, serialize_event
from app.services.reservation_service import ReservationService
from app.services.subscription_service import SubscriptionService


def test_compose_rabbitmq_settings_encode_credentials():
    settings = Settings(
        _env_file=None,
        rabbitmq_url=None,
        rabbitmq_host="rabbitmq",
        rabbitmq_user="bookshelf@dev",
        rabbitmq_password="pass:/#%",
    )

    assert settings.rabbitmq_connection_url == "amqp://bookshelf%40dev:pass%3A%2F%23%25@rabbitmq:5672/"


def test_local_rabbitmq_url_takes_precedence():
    local_url = "amqp://bookshelf:bookshelf-dev@127.0.0.1:5673/"
    settings = Settings(_env_file=None, rabbitmq_url=local_url, rabbitmq_host="rabbitmq")

    assert settings.rabbitmq_connection_url == local_url


@pytest.fixture
def session(monkeypatch):
    session = MagicMock(spec=AsyncSession)
    session.info = {}
    session.__aenter__.return_value = session
    monkeypatch.setattr(db, "session_factory", lambda: session)
    return session


@pytest.fixture
def booking(monkeypatch):
    user = User(id=1, role_id=1, status=UserStatus.ACTIVE)
    book = Book(id=42, title="Капитанская дочка", status=BookStatus.PUBLISHED)
    copy = BookCopy(id=3, book_id=42, inventory_number="INV-042", status=CopyStatus.AVAILABLE, book=book)
    now = datetime.now(timezone.utc)
    reservation = Reservation(
        id=4, user_id=1, copy_id=3, copy=copy, status=ReservationStatus.CREATED,
        created_at=now, pickup_deadline=now,
    )
    monkeypatch.setattr(UserRepository, "get_by_id", AsyncMock(return_value=user))
    monkeypatch.setattr(UserRepository, "get_for_update", AsyncMock(return_value=user))
    monkeypatch.setattr(BookRepository, "get_by_id", AsyncMock(return_value=book))
    monkeypatch.setattr(BookCopyRepository, "lock_free", AsyncMock(return_value=copy))
    monkeypatch.setattr(SubscriptionService, "has_active", AsyncMock(return_value=True))
    monkeypatch.setattr(FineRepository, "has_unpaid", AsyncMock(return_value=False))
    monkeypatch.setattr(ReservationRepository, "lock_stale_pickups", AsyncMock(return_value=[]))
    monkeypatch.setattr(ReservationRepository, "has_overdue", AsyncMock(return_value=False))
    monkeypatch.setattr(ReservationRepository, "count_active", AsyncMock(return_value=0))
    monkeypatch.setattr(ReservationRepository, "holds_book", AsyncMock(return_value=False))
    monkeypatch.setattr(ReservationRepository, "create", AsyncMock(return_value=reservation))
    monkeypatch.setattr(ReservationRepository, "get_card", AsyncMock(return_value=reservation))
    monkeypatch.setattr(NotificationRepository, "librarians", AsyncMock(return_value=[7, 12]))
    return book, copy, reservation


@pytest.mark.parametrize("broker_available", [True, False])
async def test_reservation_route_publishes_after_commit(session, booking, broker_available):
    app = create_app()
    commits_at_publication = []

    async def publish(event):
        commits_at_publication.append(session.commit.await_count)
        if not broker_available:
            raise ConnectionError("RabbitMQ недоступен")

    publisher = AsyncMock(spec=NotificationPublisher, publish=AsyncMock(side_effect=publish))
    app.state.notification_publisher = publisher
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/me/reservations", json={"book_id": 42},
            headers={"Authorization": "Bearer " + create_access_token(1, 1)},
        )

    assert response.status_code == 201
    publisher.publish.assert_awaited_once()
    assert commits_at_publication == [1]
    event, = publisher.publish.await_args.args
    assert event["type"] == "ReservationCreated"
    assert event["book_id"] == 42
    assert event["recipient_ids"] == [7, 12]
    assert event["payload"] == {
        "title": "Капитанская дочка",
        "inventory_number": "INV-042",
        "pickup_deadline": booking[2].pickup_deadline.isoformat(),
    }
    session.rollback.assert_not_awaited()


async def test_commit_failure_discards_staged_events(session):
    publisher = AsyncMock(spec=NotificationPublisher)
    app = create_app()
    app.state.notification_publisher = publisher
    request = SimpleNamespace(app=app)
    session.commit.side_effect = RuntimeError("DB unavailable")

    with pytest.raises(RuntimeError, match="DB unavailable"):
        async with asynccontextmanager(db.get_async_session)(request) as db_session:
            db_session.info[NOTIFICATION_EVENTS_KEY].append({"event_id": "test-event"})

    publisher.publish.assert_not_awaited()
    session.rollback.assert_awaited_once()


async def test_rebooking_discards_only_its_own_release(session, booking, monkeypatch):
    book, rebooked, reservation = booking
    other = BookCopy(id=8, book_id=book.id)
    pending = []
    session.info[NOTIFICATION_EVENTS_KEY] = pending
    monkeypatch.setattr(NotificationRepository, "interested_readers", AsyncMock(return_value=[5]))
    monkeypatch.setattr(NotificationRepository, "waiting_readers", AsyncMock(return_value=[6]))
    monkeypatch.setattr(NotificationRepository, "book_title", AsyncMock(return_value=book.title))
    events = NotificationEvents(session)

    await events.book_published(book)
    await events.copy_released(rebooked)
    await events.copy_released(other)
    await events.reservation_created(book, rebooked, reservation)

    assert [event["type"] for event in pending] == ["BookPublished", "CopyReleased", "ReservationCreated"]
    assert pending[0]["recipient_ids"] == [5]
    assert pending[1]["recipient_ids"] == [6]
    assert pending[1]["payload"] == {"title": book.title, "copy_id": other.id}


@pytest.mark.parametrize("operation", ["cancel", "expire", "return"])
async def test_reservation_service_emits_copy_released(session, booking, monkeypatch, operation):
    book, copy, reservation = booking
    pending = []
    session.info[NOTIFICATION_EVENTS_KEY] = pending
    monkeypatch.setattr(BookCopyRepository, "get_for_update", AsyncMock(return_value=copy))
    monkeypatch.setattr(ReservationRepository, "get_for_update", AsyncMock(return_value=reservation))
    monkeypatch.setattr(ReservationRepository, "lock_stale_pickups", AsyncMock(return_value=[reservation]))
    monkeypatch.setattr(NotificationRepository, "waiting_readers", AsyncMock(return_value=[13]))
    monkeypatch.setattr(NotificationRepository, "book_title", AsyncMock(return_value=book.title))
    monkeypatch.setattr(FineService, "charge_late_return", AsyncMock(return_value=None))
    service = ReservationService(session)
    copy.status = CopyStatus.RESERVED

    if operation == "return":
        copy.status = CopyStatus.ISSUED
        reservation.status = ReservationStatus.ISSUED
        await service.return_book(reservation.id)
    elif operation == "cancel":
        await service.cancel(reservation.id, reservation.user_id)
    else:
        assert await service.expire_stale_pickups() == 1

    event, = pending
    assert copy.status is CopyStatus.AVAILABLE
    assert event["type"] == "CopyReleased"
    assert event["recipient_ids"] == [13]
    assert event["payload"] == {"title": book.title, "copy_id": copy.id}


async def test_publisher_sends_json_to_durable_queue_and_reuses_channel(monkeypatch):
    broker = MagicMock()
    broker.is_closed = False
    broker.channel = AsyncMock()
    broker.connect = AsyncMock()
    broker.close = AsyncMock()
    channel = broker.channel.return_value
    channel.is_closed = False
    connection = MagicMock(return_value=broker)
    monkeypatch.setattr(aio_pika, "RobustConnection", connection)
    publisher = NotificationPublisher("amqp://localhost/", "bookshelf.notifications")
    event: NotificationEvent = {
        "event_id": "test-event", "type": "BookPublished", "book_id": 42,
        "recipient_ids": [], "payload": {"title": "Капитанская дочка"},
    }

    await publisher.publish(event)
    await publisher.publish(event)
    await publisher.close()

    connection.assert_called_once()
    broker.connect.assert_awaited_once()
    broker.channel.assert_awaited_once_with(publisher_confirms=True, on_return_raises=True)
    channel.declare_queue.assert_awaited_once_with("bookshelf.notifications", durable=True)
    message, = channel.default_exchange.publish.await_args.args
    assert channel.default_exchange.publish.await_count == 2
    assert channel.default_exchange.publish.await_args.kwargs == {"routing_key": "bookshelf.notifications"}
    assert message.body == serialize_event(event)
    assert json.loads(message.body) == event
    assert message.content_type == "application/json"
    assert message.content_encoding == "utf-8"
    assert message.message_id == event["event_id"]
    assert message.delivery_mode == aio_pika.DeliveryMode.PERSISTENT
    broker.close.assert_awaited_once()
