import asyncio
import logging

import aio_pika
from aio_pika.abc import AbstractIncomingMessage, AbstractRobustConnection

from notifications_service.connections import ConnectionManager
from notifications_service.events import InvalidEvent, SeenEvents, build_notification, parse_event

logger = logging.getLogger(__name__)
RETRY_SECONDS = 3
PREFETCH_COUNT = 10


class NotificationConsumer:
    def __init__(self, url: str, queue_name: str, connections: ConnectionManager, seen: SeenEvents) -> None:
        self._url = url
        self._queue_name = queue_name
        self._connections = connections
        self._seen = seen
        self._connection: AbstractRobustConnection | None = None

    @property
    def connected(self) -> bool:
        return self._connection is not None and not self._connection.is_closed

    async def run(self) -> None:
        while True:
            try:
                self._connection = await aio_pika.connect_robust(self._url)
                break
            except Exception as exc:
                logger.warning("RabbitMQ unavailable (%s), retry in %ss", type(exc).__name__, RETRY_SECONDS)
                await asyncio.sleep(RETRY_SECONDS)

        channel = await self._connection.channel()
        await channel.set_qos(prefetch_count=PREFETCH_COUNT)
        # Параметры очереди совпадают с NotificationPublisher в API.
        queue = await channel.declare_queue(self._queue_name, durable=True)
        await queue.consume(self.handle)
        logger.info("Consuming queue %s", self._queue_name)

    async def handle(self, message: AbstractIncomingMessage) -> None:
        try:
            event = parse_event(message.body)
        except InvalidEvent as exc:
            logger.warning("Rejected message %s: %s", message.message_id, exc)
            await message.reject(requeue=False)
            return

        if not self._seen.add(event["event_id"]):
            logger.info("Duplicate %s event_id=%s skipped", event["type"], event["event_id"])
            await message.ack()
            return

        delivered = await self._connections.send(event["recipient_ids"], build_notification(event))
        await message.ack()
        logger.info(
            "Delivered %s event_id=%s to %d connection(s)", event["type"], event["event_id"], delivered
        )

    async def close(self) -> None:
        if self._connection is not None:
            await self._connection.close()
