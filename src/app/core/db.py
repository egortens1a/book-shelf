import logging
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.services.notification_events import NOTIFICATION_EVENTS_KEY, NotificationEvent

if TYPE_CHECKING:
    from app.services.notification_publisher import NotificationPublisher

logger = logging.getLogger(__name__)
settings = get_settings()

engine = create_async_engine(settings.database_url, echo=settings.sql_echo)
session_factory = async_sessionmaker(engine, expire_on_commit=False)

async def get_async_session(request: Request) -> AsyncIterator[AsyncSession]:
    publisher: NotificationPublisher | None = getattr(
        request.app.state, "notification_publisher", None
    )
    events: list[NotificationEvent] = []
    async with session_factory() as session:
        if publisher is not None:
            session.info[NOTIFICATION_EVENTS_KEY] = events
        try:
            yield session
            await session.commit()
        # TODO: обрабатывать бизнес исключения с commit (если это понадобится)
        except Exception:
            await session.rollback()
            raise

    if publisher is not None:
        for event in events:
            try:
                await publisher.publish(event)
            except Exception as exc:
                # Операция уже зафиксирована. Возвращаем её исходный результат.
                logger.error(
                    "Failed to publish %s event_id=%s (%s)",
                    event["type"], event["event_id"], type(exc).__name__,
                )
