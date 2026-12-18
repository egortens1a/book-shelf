import json
from collections import OrderedDict
from datetime import datetime
from typing import Any

EVENT_TYPES = {"BookPublished", "CopyReleased", "ReservationCreated"}


class InvalidEvent(ValueError):
    pass


def parse_event(body: bytes) -> dict[str, Any]:
    try:
        event = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InvalidEvent("body is not JSON") from exc

    if not (
        isinstance(event, dict)
        and isinstance(event.get("event_id"), str) and event["event_id"]
        and isinstance(event.get("type"), str) and event["type"] in EVENT_TYPES
        and isinstance(event.get("book_id"), int)
        and isinstance(event.get("recipient_ids"), list)
        and all(isinstance(i, int) for i in event["recipient_ids"])
        and isinstance(event.get("payload"), dict)
    ):
        raise InvalidEvent("unexpected event format")
    return event


def _format_deadline(value: Any) -> str:
    try:
        return datetime.fromisoformat(str(value)).strftime("%d.%m.%Y %H:%M %Z").strip()
    except ValueError:
        return str(value)


def build_notification(event: dict[str, Any]) -> dict[str, Any]:
    """Превращает событие брокера в сообщение для клиента (без списка получателей)."""
    payload = event["payload"]
    title = payload.get("title", f"#{event['book_id']}")

    if event["type"] == "BookPublished":
        text = f"Новая книга в каталоге: «{title}»"
    elif event["type"] == "CopyReleased":
        text = f"Освободился экземпляр книги «{title}» из вашего списка «Хочу прочитать»"
    else:
        text = (
            f"Новая бронь: «{title}», экземпляр {payload.get('inventory_number', '?')}, "
            f"получить до {_format_deadline(payload.get('pickup_deadline'))}"
        )

    return {
        "event_id": event["event_id"],
        "type": event["type"],
        "book_id": event["book_id"],
        "message": text,
        "payload": payload,
    }


class SeenEvents:
    """Последние обработанные event_id: повторная доставка из RabbitMQ отбрасывается."""

    def __init__(self, max_size: int = 10_000) -> None:
        self._ids: OrderedDict[str, None] = OrderedDict()
        self._max_size = max_size

    def add(self, event_id: str) -> bool:
        if event_id in self._ids:
            return False
        self._ids[event_id] = None
        if len(self._ids) > self._max_size:
            self._ids.popitem(last=False)
        return True
