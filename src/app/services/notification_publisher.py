import asyncio
import json
import logging

import aio_pika
from aio_pika.abc import AbstractChannel, AbstractRobustConnection
from aio_pika.connection import make_url

from app.services.notification_events import NotificationEvent


logger = logging.getLogger(__name__)
PUBLISH_TIMEOUT_SECONDS = 3


def serialize_event(event: NotificationEvent) -> bytes:
    """Кодирует словарь события в JSON для RabbitMQ."""
    return json.dumps(event, ensure_ascii=False).encode("utf-8")


class NotificationPublisher:
    def __init__(self, url: str, queue_name: str) -> None:
        self._url = url
        self._queue_name = queue_name
        self._connection: AbstractRobustConnection | None = None
        self._channel: AbstractChannel | None = None
        self._connect_lock = asyncio.Lock()

    async def _get_channel(self) -> AbstractChannel:
        async with self._connect_lock:
            if self._connection is None or self._connection.is_closed:
                connection = aio_pika.RobustConnection(make_url(self._url))
                try:
                    await connection.connect(timeout=PUBLISH_TIMEOUT_SECONDS)
                except BaseException:
                    await connection.close()
                    raise
                self._connection = connection
                self._channel = None

            if self._channel is None or self._channel.is_closed:
                channel = await self._connection.channel(
                    publisher_confirms=True, on_return_raises=True
                )
                try:
                    await channel.declare_queue(self._queue_name, durable=True)
                except BaseException:
                    await channel.close()
                    raise
                self._channel = channel

            return self._channel

    async def publish(self, event: NotificationEvent) -> None:
        message = aio_pika.Message(
            serialize_event(event),
            #content_type="application/octet-stream",
            content_type="application/json",
            content_encoding="utf-8",
            message_id=event["event_id"],
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
        )
        async with asyncio.timeout(PUBLISH_TIMEOUT_SECONDS):
            channel = await self._get_channel()
            await channel.default_exchange.publish(message, routing_key=self._queue_name)
        logger.info("Published %s event_id=%s", event["type"], event["event_id"])

    async def close(self) -> None:
        if self._connection is not None:
            await self._connection.close()
