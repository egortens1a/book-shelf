"""Проверки запущенного локального стека через реальные HTTPS, gRPC и AMQP.

PowerShell:
    $env:BOOKSHELF_LIVE_API_URL = 'https://127.0.0.1'
    python -m pytest src/tests/test_live_stack.py -q

Тестам нужна учебная БД с авторами и жанрами. Они создают тестовых читателей
и подписку, а тестовую книгу архивируют. Проверка AMQP использует очередь без
активных потребителей и подтверждает только свои события. Настройки можно
переопределить переменными BOOKSHELF_LIVE_AMQP_URL, BOOKSHELF_LIVE_AMQP_QUEUE,
BOOKSHELF_LIVE_LIBRARIAN_EMAIL и BOOKSHELF_LIVE_LIBRARIAN_PASSWORD.
"""

import asyncio
import json
import os
from datetime import datetime
from urllib.parse import urlsplit
from uuid import uuid4

import aio_pika
import httpx
import pytest
from aio_pika.abc import AbstractConnection, AbstractQueue
from aio_pika.exceptions import ChannelNotFoundEntity


API_URL = os.getenv("BOOKSHELF_LIVE_API_URL")
pytestmark = pytest.mark.skipif(not API_URL, reason="Set BOOKSHELF_LIVE_API_URL to run against a live stack")
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "bookshelf.localhost"}


def check_local_url(url: str, schemes: set[str]) -> None:
    address = urlsplit(url)
    if address.scheme not in schemes or address.hostname not in LOCAL_HOSTS:
        pytest.fail("Live tests require a URL on the local BookShelf stack")


def expect(response: httpx.Response, status: int) -> httpx.Response:
    assert response.status_code == status, (
        f"{response.request.method} {response.request.url.path}: "
        f"expected HTTP {status}, received {response.status_code}"
    )
    return response


async def login(client: httpx.AsyncClient, email: str, password: str) -> httpx.Headers:
    response = expect(await client.post("/login", data={"username": email, "password": password}), 200)
    return httpx.Headers({"Authorization": f"Bearer {response.json()['access_token']}"})


@pytest.fixture
async def api():
    check_local_url(API_URL, {"http", "https"})
    # Nginx на локальном учебном стенде использует самоподписанный сертификат.
    async with httpx.AsyncClient(base_url=API_URL, verify=False, trust_env=False, timeout=35) as client:
        yield client


@pytest.fixture
async def reader(api):
    run_id = uuid4().hex
    email = f"integration-{run_id}@example.com"
    password = uuid4().hex
    user = expect(await api.post("/register", json={
        "full_name": f"Integration {run_id}", "email": email, "password": password,
    }), 201).json()
    return user, await login(api, email, password)


@pytest.fixture
async def librarian(api):
    from app.scripts.seed_api import LIBRARIAN_EMAIL, LIBRARIAN_PASSWORD

    headers = await login(
        api,
        os.getenv("BOOKSHELF_LIVE_LIBRARIAN_EMAIL", LIBRARIAN_EMAIL),
        os.getenv("BOOKSHELF_LIVE_LIBRARIAN_PASSWORD", LIBRARIAN_PASSWORD),
    )
    me = expect(await api.get("/me", headers=headers), 200).json()
    assert me["role"] == "LIBRARIAN"
    return me["id"], headers


async def ensure_queue_has_no_consumers(connection: AbstractConnection, name: str) -> None:
    async with connection.channel() as channel:
        try:
            queue = await channel.declare_queue(name, passive=True)
        except ChannelNotFoundEntity:
            return
        if queue.declaration_result.consumer_count:
            pytest.skip("AMQP event test requires a notification queue without active consumers")


@pytest.fixture
async def notification_queue():
    url = os.getenv("BOOKSHELF_LIVE_AMQP_URL", "amqp://bookshelf:bookshelf-dev@127.0.0.1:5672/")
    name = os.getenv("BOOKSHELF_LIVE_AMQP_QUEUE", "bookshelf.notifications")
    check_local_url(url, {"amqp", "amqps"})
    async with await aio_pika.connect(url, timeout=5) as connection:
        await ensure_queue_has_no_consumers(connection, name)
        async with connection.channel() as channel:
            yield await channel.declare_queue(name, durable=True)


async def receive_event(queue: AbstractQueue, event_type: str, book_id: int, recipient_id: int) -> dict:
    try:
        async with asyncio.timeout(8):
            while True:
                message = await queue.get(fail=False)
                if message is None:
                    await asyncio.sleep(0.1)
                    continue
                # Несвязанные сообщения RabbitMQ вернёт в очередь при закрытии канала.
                if message.content_type != "application/json":
                    continue
                try:
                    event = json.loads(message.body)
                except ValueError:
                    continue
                if not isinstance(event, dict) or (event.get("type"), event.get("book_id")) != (event_type, book_id):
                    continue
                assert recipient_id in event["recipient_ids"]
                assert message.message_id == event["event_id"]
                await message.ack()
                return event["payload"]
    except TimeoutError:
        pytest.fail(f"RabbitMQ did not receive {event_type} for book {book_id}", pytrace=False)


async def test_live_http_health(api):
    assert expect(await api.get("/health"), 200).json() == {"status": "ok"}
    expect(await api.get("/me"), 401)


async def test_live_reader_and_grpc_recommendations(api, reader):
    user, headers = reader
    me = expect(await api.get("/me", headers=headers), 200).json()
    assert (me["id"], me["email"], me["role"]) == (user["id"], user["email"], "READER")

    result = expect(await api.get("/me/recommendations", headers=headers, params={"limit": 2}), 200).json()
    assert isinstance(result["items"], list)
    assert len(result["items"]) <= 2
    assert all(0 <= item["score"] <= 1 for item in result["items"])


async def test_live_api_publishes_notification_events(api, notification_queue, librarian, reader):
    librarian_id, librarian_headers = librarian
    user, reader_headers = reader
    authors = expect(await api.get("/authors", headers=librarian_headers), 200).json()
    genres = expect(await api.get("/genres", headers=librarian_headers), 200).json()
    assert authors and genres, "Load the author and genre fixtures before running the live event test"
    genre_id = genres[0]["id"]
    expect(await api.put("/me/interests", headers=reader_headers, json={"genre_ids": [genre_id]}), 200)
    expect(await api.post("/me/subscription", headers=reader_headers), 201)

    unique = uuid4().hex
    title = f"BookShelf integration {unique}"
    inventory = f"test-{unique}"
    book_id = expect(await api.post("/librarian/books", headers=librarian_headers, json={
        "title": title, "description": "Live stack test", "author_ids": [authors[0]["id"]],
        "genre_ids": [genre_id],
    }), 201).json()["id"]
    copy_id = expect(await api.post(f"/books/{book_id}/copies", headers=librarian_headers, json={
        "inventory_number": inventory,
    }), 201).json()["id"]

    book_published = False
    reservation_id = None
    try:
        expect(await api.post(f"/librarian/books/{book_id}/publish", headers=librarian_headers), 200)
        book_published = True
        published = await receive_event(notification_queue, "BookPublished", book_id, user["id"])
        assert published["title"] == title
        expect(await api.put(f"/me/wishlist/{book_id}", headers=reader_headers), 204)
        reservation = expect(await api.post(
            "/me/reservations", headers=reader_headers, json={"book_id": book_id},
        ), 201).json()
        reservation_id = reservation["id"]
        created = await receive_event(notification_queue, "ReservationCreated", book_id, librarian_id)
        assert created["title"] == title
        assert created["inventory_number"] == inventory
        assert datetime.fromisoformat(created["pickup_deadline"]) == datetime.fromisoformat(reservation["pickup_deadline"])

        cancelled = expect(await api.post(
            f"/me/reservations/{reservation_id}/cancel", headers=reader_headers,
        ), 200).json()
        reservation_id = None
        assert cancelled["status"] == "CANCELLED"
        released = await receive_event(notification_queue, "CopyReleased", book_id, user["id"])
        assert released == {"title": title, "copy_id": copy_id}
    finally:
        if reservation_id is not None:
            expect(await api.post(f"/me/reservations/{reservation_id}/cancel", headers=reader_headers), 200)
        if book_published:
            archived = expect(await api.post(f"/librarian/books/{book_id}/archive", headers=librarian_headers), 200)
            assert archived.json()["status"] == "ARCHIVED"
