"""HTML-интерфейс BookShelf (ЛР6): серверный рендеринг на Jinja2.

Часть API Service, отдельного фронтенд-сервиса нет. Страницы вызывают
обработчики REST API и сервисный слой, шаблоны только выводят данные.
"""

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.web.deps import LoginRequired
from app.web.errors import login_required_handler
from app.web.routes import auth, catalog, librarian, reader

# В Docker статику отдаёт Nginx из docker/nginx/static. При локальном запуске
# без Nginx ту же папку раздаёт приложение.
_LOCAL_STATIC = Path(__file__).resolve().parents[3] / "docker" / "nginx" / "static"


def register_web(app: FastAPI) -> None:
    app.include_router(auth.root_router)
    app.include_router(auth.router)
    app.include_router(catalog.router)
    app.include_router(reader.router)
    app.include_router(librarian.router)
    app.add_exception_handler(LoginRequired, login_required_handler)
    if _LOCAL_STATIC.is_dir():
        app.mount("/static", StaticFiles(directory=_LOCAL_STATIC), name="static")
