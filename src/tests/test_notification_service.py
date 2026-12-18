import asyncio
import json
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import jwt
import pytest
import websockets
from packaging.requirements import Requirement
from websockets.asyncio.server import serve
from websockets.exceptions import InvalidStatus

from notifications_service import consumer as consumer_module
from notifications_service.config import get_settings
from notifications_service.connections import ConnectionManager
from notifications_service.consumer import NotificationConsumer
from notifications_service.events import InvalidEvent, SeenEvents, build_notification, parse_event
from notifications_service.main import NotificationServer

SECRET = "test-secret-key-for-notifications-0123456789"


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", SECRET)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def token(user_id: int, minutes: int = 5) -> str:
    exp = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    return jwt.encode({"sub": str(user_id), "role_id": 2, "exp": exp}, SECRET, algorithm="HS256")


def bearer(user_id: int, minutes: int = 5) -> dict[str, str]:
    return {"Authorization": f"Bearer {token(user_id, minutes)}"}


def event(**overrides) -> dict:
    data = {
        "event_id": "e-1",
        "type": "ReservationCreated",
        "book_id": 42,
        "recipient_ids": [7],
        "payload": {"title": "Капитанская дочка", "inventory_number": "INV-042",
                    "pickup_deadline": "2026-12-03T10:00:00+00:00"},
    }
    return data | overrides


def message(body: dict | bytes) -> MagicMock:
    msg = MagicMock()
    msg.body = body if isinstance(body, bytes) else json.dumps(body).encode()
    msg.ack, msg.reject = AsyncMock(), AsyncMock()
    return msg


@pytest.fixture
async def server():
    ns = NotificationServer(ConnectionManager())
    async with serve(ns.handler, "127.0.0.1", 0, process_request=ns.authenticate) as ws_server:
        port = ws_server.sockets[0].getsockname()[1]
        yield ns, f"ws://127.0.0.1:{port}/ws"


def test_notification_image_matches_project_dependency_constraints():
    root = Path(__file__).resolve().parents[2]
    with (root / "pyproject.toml").open("rb") as project_file:
        project = tomllib.load(project_file)
    project_requirements = {
        requirement.name.lower(): requirement
        for requirement in map(Requirement, project["project"]["dependencies"])
    }

    image_requirements = (root / "docker/notifications/requirements.txt").read_text(encoding="utf-8").splitlines()
    assert image_requirements
    for requirement in map(Requirement, image_requirements):
        assert requirement == project_requirements[requirement.name.lower()]


def test_parse_and_format_reservation():
    note = build_notification(parse_event(json.dumps(event()).encode()))
    assert "recipient_ids" not in note
    assert note["message"] == "Новая бронь: «Капитанская дочка», экземпляр INV-042, получить до 03.12.2026 10:00 UTC"


@pytest.mark.parametrize("body", [
    b"not json",
    json.dumps(event(type="Other")).encode(),
    json.dumps(event(type=["BookPublished"])).encode(),
    json.dumps(event(type={"a": 1})).encode(),
    json.dumps(event(recipient_ids="7")).encode(),
])
def test_parse_rejects_bad_messages(body):
    with pytest.raises(InvalidEvent):
        parse_event(body)


def test_seen_events_is_bounded():
    seen = SeenEvents(max_size=2)
    assert seen.add("a") and not seen.add("a")
    seen.add("b"), seen.add("c")
    assert seen.add("a")


async def test_consumer_delivers_once_and_acks_duplicates():
    connections = MagicMock(spec=ConnectionManager)
    connections.send = AsyncMock(return_value=1)
    consumer = NotificationConsumer("amqp://", "q", connections, SeenEvents())

    first, again = message(event()), message(event())
    await consumer.handle(first)
    await consumer.handle(again)

    connections.send.assert_awaited_once()
    assert connections.send.await_args.args[0] == [7]
    first.ack.assert_awaited_once()
    again.ack.assert_awaited_once()


@pytest.mark.parametrize("body", [b"{}", json.dumps(event(type=[1])).encode()])
async def test_consumer_rejects_invalid_without_requeue(body):
    consumer = NotificationConsumer("amqp://", "q", ConnectionManager(), SeenEvents())
    msg = message(body)
    await consumer.handle(msg)
    msg.reject.assert_awaited_once_with(requeue=False)


async def test_cancel_during_connect_closes_connection(monkeypatch):
    async def hang():
        await asyncio.Event().wait()

    connection = MagicMock()
    connection.connect = AsyncMock(side_effect=hang)
    connection.close = AsyncMock()
    monkeypatch.setattr(consumer_module.aio_pika, "RobustConnection", lambda url: connection)

    task = asyncio.create_task(NotificationConsumer("amqp://h/", "q", ConnectionManager(), SeenEvents()).run())
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    connection.close.assert_awaited_once()


@pytest.mark.parametrize("url_suffix, headers", [
    ("", {}),
    ("", {"Authorization": "Bearer bad"}),
    ("", None),
    ("?token={valid}", {}),
])
async def test_websocket_requires_bearer_jwt(server, url_suffix, headers):
    _, url = server
    headers = bearer(7, minutes=-1) if headers is None else headers
    with pytest.raises(InvalidStatus) as exc:
        await websockets.connect(url + url_suffix.format(valid=token(7)), additional_headers=headers)
    assert exc.value.response.status_code == 403


async def test_websocket_receives_only_own_notifications(server):
    ns, url = server
    consumer = NotificationConsumer("amqp://", "q", ns.connections, SeenEvents())
    async with websockets.connect(url, additional_headers=bearer(7)) as librarian, \
               websockets.connect(url, additional_headers=bearer(8)) as reader:
        assert json.loads(await librarian.recv()) == {"type": "Connected", "user_id": 7}
        assert json.loads(await reader.recv())["user_id"] == 8

        await consumer.handle(message(event()))
        await consumer.handle(message(event(event_id="e-2", type="BookPublished",
                                            recipient_ids=[8], payload={"title": "Дюна"})))

        assert json.loads(await librarian.recv())["type"] == "ReservationCreated"
        assert json.loads(await reader.recv())["message"] == "Новая книга в каталоге: «Дюна»"
