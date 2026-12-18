"""Шаблонизатор Jinja2, фильтры отображения и flash-сообщения.

Здесь только представление: форматирование дат и сумм, подписи статусов.
Данные для шаблонов готовят обработчики в app.web.routes.
"""

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

WEB_PREFIX = "/web"
FLASH_COOKIE = "bookshelf_flash"

# Время в базе хранится в UTC, пользователю показываем московское.
MSK = timezone(timedelta(hours=3), "МСК")

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

LABELS: dict[str, dict[str, str]] = {
    "book": {"DRAFT": "Черновик", "PUBLISHED": "Опубликована", "ARCHIVED": "В архиве"},
    "access": {
        "FREE": "Свободный доступ",
        "SUBSCRIPTION": "По подписке",
        "NONE": "Только бумажная",
    },
    "copy": {
        "AVAILABLE": "Свободен",
        "RESERVED": "Забронирован",
        "ISSUED": "Выдан",
        "LOST": "Утерян",
        "WRITTEN_OFF": "Списан",
    },
    "reservation": {
        "CREATED": "Ожидает выдачи",
        "ISSUED": "На руках",
        "RETURNED": "Возвращена",
        "CANCELLED": "Отменена",
        "EXPIRED": "Истекла",
        "LOST": "Утеряна",
    },
    "fine": {"UNPAID": "Не оплачен", "PAID": "Оплачен"},
    "fine_reason": {"LATE_RETURN": "Просрочка возврата", "LOST": "Утеря экземпляра"},
    "subscription": {"PENDING": "В очереди", "ACTIVE": "Действует", "EXPIRED": "Истекла"},
    "role": {"READER": "Читатель", "LIBRARIAN": "Библиотекарь", "ADMIN": "Администратор"},
}


def label(kind: str, value: Any) -> str:
    """Подпись значения перечисления: label('book', BookStatus.DRAFT) -> 'Черновик'."""
    key = getattr(value, "value", value)
    return LABELS.get(kind, {}).get(str(key), str(key))


def format_datetime(value: datetime | None) -> str:
    if value is None:
        return "—"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(MSK).strftime("%d.%m.%Y %H:%M")


def format_money(value: Decimal | int | float | None) -> str:
    return f"{Decimal(value or 0):.2f} ₽"


templates.env.filters["dt"] = format_datetime
templates.env.filters["money"] = format_money
templates.env.globals["label"] = label


def render(
    request: Request,
    name: str,
    context: dict[str, Any] | None = None,
    *,
    status_code: int = 200,
) -> HTMLResponse:
    """Рендер страницы. viewer и flash подставляются во все шаблоны."""
    flash = _read_flash(request)
    response = templates.TemplateResponse(
        request,
        name,
        {
            "viewer": getattr(request.state, "viewer", None),
            "flash": flash,
            **(context or {}),
        },
        status_code=status_code,
    )
    if flash is not None:
        response.delete_cookie(FLASH_COOKIE, path="/")
    return response


def redirect(url: str, message: str | None = None, *, error: bool = False) -> RedirectResponse:
    """303 See Other после POST (шаблон Post/Redirect/Get) с сообщением на следующей странице."""
    response = RedirectResponse(url, status_code=303)
    if message:
        payload = json.dumps({"kind": "error" if error else "ok", "text": message}, ensure_ascii=False)
        response.set_cookie(
            FLASH_COOKIE, quote(payload), max_age=60, httponly=True, samesite="lax", path="/"
        )
    return response


def _read_flash(request: Request) -> dict[str, str] | None:
    raw = request.cookies.get(FLASH_COOKIE)
    if not raw:
        return None
    try:
        data = json.loads(unquote(raw))
        return {"kind": str(data["kind"]), "text": str(data["text"])}
    except (ValueError, KeyError, TypeError):
        return None
