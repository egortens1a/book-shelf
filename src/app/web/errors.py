"""Ошибки для страниц веб-интерфейса: HTML вместо JSON.

Используются общими обработчиками из app.core.error_handlers: для путей
/web и / ответ рендерится страницей, для REST API остаётся JSON.
"""

from urllib.parse import quote

from fastapi import Request, status
from fastapi.responses import Response

from app.core.errors import Unauthorized
from app.web.deps import LoginRequired
from app.web.templating import WEB_PREFIX, redirect, render

_TITLES = {
    status.HTTP_400_BAD_REQUEST: "Запрос не выполнен",
    status.HTTP_403_FORBIDDEN: "Доступ запрещён",
    status.HTTP_404_NOT_FOUND: "Не найдено",
    status.HTTP_409_CONFLICT: "Действие сейчас невозможно",
    status.HTTP_422_UNPROCESSABLE_CONTENT: "Некорректные данные",
    status.HTTP_503_SERVICE_UNAVAILABLE: "Сервис временно недоступен",
    status.HTTP_500_INTERNAL_SERVER_ERROR: "Внутренняя ошибка",
}


def is_web_request(request: Request) -> bool:
    path = request.url.path
    return path == "/" or path == WEB_PREFIX or path.startswith(WEB_PREFIX + "/")


def login_redirect(request: Request) -> Response:
    target = request.url.path
    if request.url.query:
        target += "?" + request.url.query
    response = redirect(f"{WEB_PREFIX}/login?next={quote(target)}", "Войдите, чтобы продолжить")
    return response


def web_error_response(request: Request, status_code: int, exc: Exception) -> Response:
    if isinstance(exc, (LoginRequired, Unauthorized)):
        return login_redirect(request)
    if status_code >= 500 and status_code != status.HTTP_503_SERVICE_UNAVAILABLE:
        message = "Что-то пошло не так. Попробуйте ещё раз позже."
    else:
        message = str(exc) or _TITLES.get(status_code, "Ошибка")
    return render(
        request,
        "error.html",
        {
            "status_code": status_code,
            "title": _TITLES.get(status_code, "Ошибка"),
            "message": message,
        },
        status_code=status_code,
    )


async def login_required_handler(request: Request, exc: Exception) -> Response:
    return login_redirect(request)
