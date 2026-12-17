"""Выполнение действий из HTML-форм и разбор полей.

Действие - это вызов обработчика REST API или сервиса. Здесь только то,
что нужно браузеру: фиксация транзакции до редиректа и перевод ошибок
сервисного слоя в сообщение на странице.
"""

from collections.abc import Awaitable, Callable
from typing import TypeVar

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ServiceError
from app.web.templating import redirect

T = TypeVar("T")

FIELD_NAMES = {
    "full_name": "Имя",
    "email": "Email",
    "password": "Пароль",
    "title": "Название",
    "description": "Описание",
    "publication_year": "Год издания",
    "inventory_number": "Инвентарный номер",
    "score": "Оценка",
    "comment": "Комментарий",
    "access_type": "Тип доступа",
    "text_content": "Текст",
}

_PYDANTIC_MESSAGES = {
    "string_too_short": "слишком короткое значение (минимум {min_length})",
    "string_too_long": "слишком длинное значение (максимум {max_length})",
    "greater_than_equal": "должно быть не меньше {ge}",
    "less_than_equal": "должно быть не больше {le}",
    "missing": "обязательное поле",
    "int_parsing": "нужно целое число",
    "enum": "недопустимое значение",
}


def validation_message(exc: ValidationError) -> str:
    """Ошибки Pydantic по-русски: «Пароль: слишком короткое значение (минимум 8)»."""
    parts = []
    for error in exc.errors():
        field = str(error["loc"][-1]) if error["loc"] else ""
        template = _PYDANTIC_MESSAGES.get(error["type"])
        text = template.format(**(error.get("ctx") or {})) if template else error["msg"]
        parts.append(f"{FIELD_NAMES.get(field, field)}: {text}" if field else text)
    return "; ".join(parts)


def error_message(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        return validation_message(exc)
    return str(exc) or "Операция не выполнена"


def optional_int(value: str | None) -> int | None:
    """Пустое поле формы или фильтра -> None, иначе целое число."""
    value = (value or "").strip()
    if not value:
        return None
    try:
        return int(value)
    except ValueError:
        return None


async def perform(
    session: AsyncSession,
    action: Callable[[], Awaitable[T]],
    *,
    success_url: str | Callable[[T], str],
    success_message: str | Callable[[T], str],
    failure_url: str,
):
    """Выполняет действие пользователя и отвечает редиректом (Post/Redirect/Get).

    Успех: транзакция фиксируется до ответа, чтобы следующая страница уже видела
    изменения. События уведомлений публикуются после коммита, как и в REST API.
    Нарушение бизнес-правила: откат, как при ошибке в REST API, и сообщение
    на странице вместо JSON.
    """
    try:
        result = await action()
    except (ServiceError, ValidationError) as exc:
        await session.rollback()
        return redirect(failure_url, error_message(exc), error=True)
    await session.commit()
    url = success_url(result) if callable(success_url) else success_url
    message = success_message(result) if callable(success_message) else success_message
    return redirect(url, message)
