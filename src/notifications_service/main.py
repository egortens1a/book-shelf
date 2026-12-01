"""Notification Service: RabbitMQ -> WebSocket.

    python -m notifications_service.main
"""

import asyncio
import json
import logging
import signal
import weakref
from contextlib import suppress
from http import HTTPStatus
from urllib.parse import urlsplit

from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from notifications_service.auth import user_id_from_token
from notifications_service.config import get_settings
from notifications_service.connections import ConnectionManager
from notifications_service.consumer import NotificationConsumer
from notifications_service.events import SeenEvents

logger = logging.getLogger(__name__)
WS_PATH = "/ws"


class NotificationServer:
    def __init__(self, connections: ConnectionManager) -> None:
        self.connections = connections
        # Если рукопожатие сорвётся после проверки, запись исчезнет вместе с соединением.
        self._users: weakref.WeakKeyDictionary[ServerConnection, int] = weakref.WeakKeyDictionary()

    async def authenticate(self, connection: ServerConnection, request: Request) -> Response | None:
        """Проверка до рукопожатия: без валидного JWT соединение не открывается."""
        if urlsplit(request.path).path != WS_PATH:
            return connection.respond(HTTPStatus.NOT_FOUND, "Not found\n")
        scheme, _, token = request.headers.get("Authorization", "").partition(" ")
        user_id = user_id_from_token(token.strip()) if scheme.lower() == "bearer" and token else None
        if user_id is None:
            return connection.respond(HTTPStatus.FORBIDDEN, "Invalid or expired token\n")
        self._users[connection] = user_id
        return None

    async def handler(self, websocket: ServerConnection) -> None:
        user_id = self._users.pop(websocket)
        self.connections.add(user_id, websocket)
        try:
            await websocket.send(json.dumps({"type": "Connected", "user_id": user_id}))
            async for _ in websocket:
                pass
        except ConnectionClosed:
            pass
        finally:
            self.connections.remove(user_id, websocket)


async def main() -> None:
    settings = get_settings()
    connections = ConnectionManager()
    server = NotificationServer(connections)
    consumer = NotificationConsumer(
        settings.rabbitmq_connection_url, settings.rabbitmq_queue, connections, SeenEvents()
    )

    stop = asyncio.get_running_loop().create_future()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with suppress(NotImplementedError):  # на Windows остановка через Ctrl+C
            asyncio.get_running_loop().add_signal_handler(sig, stop.cancel)

    consumer_task = asyncio.create_task(consumer.run())
    try:
        async with serve(
            server.handler,
            settings.notifications_host,
            settings.notifications_port,
            process_request=server.authenticate,
        ):
            logger.info("Listening on ws://%s:%s%s", settings.notifications_host, settings.notifications_port, WS_PATH)
            await asyncio.wait([stop, consumer_task], return_when=asyncio.FIRST_COMPLETED)
            if consumer_task.done():
                consumer_task.result()
    finally:
        consumer_task.cancel()
        with suppress(asyncio.CancelledError):
            await consumer_task
        await consumer.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    with suppress(KeyboardInterrupt):
        asyncio.run(main())
