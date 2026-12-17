"""Точка входа API Service (BookShelf)"""

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
import logging


import uvicorn
from fastapi import FastAPI


from app.core.config import get_settings
from app.core.error_handlers import register_exception_handlers
from app.core.db import engine
from app.services.notification_publisher import NotificationPublisher
from app.web import register_web

from app.api.routers import (
    admin,
    auth,
    catalog,
    copies,
    directory,
    fines,
    me,
    ratings,
    reading,
    reservations,
    stats,
    subscriptions,
    wishlist,
)

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    url = settings.rabbitmq_connection_url
    publisher = NotificationPublisher(url, settings.rabbitmq_queue) if url else None
    app.state.notification_publisher = publisher
    try:
        yield
    finally:
        try:
            if publisher is not None:
                await publisher.close()
        finally:
            await engine.dispose()


def create_app() -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [pid=%(process)d] %(name)s: %(message)s")
    app = FastAPI(
        title="BookShelf API",
        version="0.1.0",
        lifespan=lifespan,
    )

    register_exception_handlers(app)

    app.include_router(auth.router) # /register, /login
    app.include_router(me.router) # /me, /me/interests, /me/recommendations
    app.include_router(admin.router)       # /admin/...

    app.include_router(catalog.reader_router)     # /books, /genres, /authors
    app.include_router(catalog.librarian_router)    # /librarian/books/...
    
    app.include_router(directory.router)
    app.include_router(directory.router_admin)

    app.include_router(ratings.router)     # /books/{id}/rating(s)

    # Блок Б. Читательская часть: подписка, брони, штрафы, чтение.
    app.include_router(subscriptions.router)           # /me/subscription(s)
    app.include_router(reservations.reader_router)     # /me/reservations
    app.include_router(fines.reader_router)            # /me/fines
    app.include_router(reading.router)                 # /books/{id}/read, /progress
    app.include_router(wishlist.router)                # /me/wishlist

    # Блок Б. Библиотекарская часть: роль проверяется на уровне роутеров.
    app.include_router(copies.router)                  # /books/{id}/copies, /copies/{id}/write-off
    app.include_router(reservations.librarian_router)  # /librarian/reservations/...
    app.include_router(fines.librarian_router)         # /librarian/fines/{id}/pay

    # Блок Б. Сводки для администратора.
    app.include_router(stats.router)                   # /admin/stats, /admin/stats/top

    @app.get("/health", tags=["service"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    # ЛР6. HTML-интерфейс поверх тех же обработчиков и сервисов: /, /web/...
    register_web(app)

    return app

app = create_app()

if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=8000,
        reload=True
    )
