"""Точка входа Notification Service: RabbitMQ -> WebSocket."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, status

from notifications_service.auth import user_id_from_token
from notifications_service.config import get_settings
from notifications_service.connections import ConnectionManager
from notifications_service.consumer import NotificationConsumer
from notifications_service.events import SeenEvents

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

connections = ConnectionManager()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    consumer = NotificationConsumer(
        settings.rabbitmq_connection_url, settings.rabbitmq_queue, connections, SeenEvents()
    )
    app.state.consumer = consumer
    task = asyncio.create_task(consumer.run())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        await consumer.close()


app = FastAPI(title="BookShelf Notification Service", lifespan=lifespan)


@app.get("/health")
async def health() -> dict[str, bool]:
    return {"rabbitmq": app.state.consumer.connected}


def _token(websocket: WebSocket) -> str | None:
    header = websocket.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    # Браузерный WebSocket не умеет задавать заголовки, поэтому есть и ?token=.
    return websocket.query_params.get("token")


@app.websocket("/ws")
async def notifications(websocket: WebSocket) -> None:
    token = _token(websocket)
    user_id = user_id_from_token(token) if token else None
    if user_id is None:
        # Закрытие до accept: рукопожатие отклоняется с HTTP 403.
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await websocket.accept()
    connections.add(user_id, websocket)
    try:
        await websocket.send_json({"type": "Connected", "user_id": user_id})
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        connections.remove(user_id, websocket)
