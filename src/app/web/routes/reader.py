"""Личный кабинет: профиль, подписка, брони, штрафы, список «хочу прочитать»."""

from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from app.api.deps import SessionDep
from app.api.routers import directory as directory_api
from app.api.routers import fines as fines_api
from app.api.routers import me as me_api
from app.api.routers import reservations as reservations_api
from app.api.routers import subscriptions as subscriptions_api
from app.api.routers import wishlist as wishlist_api
from app.core.errors import RecommendationsUnavailable
from app.schemas.user import InterestsUpdate
from app.web.deps import CurrentViewer, ReaderViewer
from app.web.forms import perform
from app.web.services import (
    Directory,
    Fines,
    Recommendations,
    Reservations,
    Subscriptions,
    Users,
    Wishlist,
)
from app.web.templating import WEB_PREFIX, format_datetime, render

router = APIRouter(prefix=f"{WEB_PREFIX}/me", include_in_schema=False)
ME_URL = f"{WEB_PREFIX}/me"


@router.get("")
async def profile(
    request: Request,
    viewer: CurrentViewer,
    users: Users,
    directory: Directory,
    subscriptions: Subscriptions,
    reservations: Reservations,
    fines: Fines,
    wishlist: Wishlist,
) -> Response:
    me = await me_api.get_me(viewer.user, users)
    context = {"me": me}
    if viewer.is_reader:
        context |= {
            "genres": await directory_api.list_genres(directory),
            "subscription": await subscriptions_api.current_subscription(viewer.user, subscriptions),
            "reservations": await reservations_api.my_reservations(viewer.user, reservations, fines),
            "fines": await fines_api.my_fines(viewer.user, fines),
            "wishlist": await wishlist_api.my_wishlist(viewer.user, wishlist),
        }
    return render(request, "me/profile.html", context)


@router.get("/recommendations")
async def recommendations_page(
    request: Request, viewer: ReaderViewer, recommendations: Recommendations
) -> Response:
    # Рекомендации идут по gRPC в отдельный сервис: его отказ не ломает страницу.
    try:
        result = await me_api.get_recommendations(viewer.user, recommendations, limit=10)
        items, unavailable = result.items, False
    except RecommendationsUnavailable:
        items, unavailable = [], True
    return render(
        request, "me/recommendations.html", {"items": items, "unavailable": unavailable}
    )


@router.post("/subscription")
async def subscribe(viewer: ReaderViewer, session: SessionDep, subscriptions: Subscriptions) -> Response:
    return await perform(
        session,
        lambda: subscriptions_api.subscribe(viewer.user, subscriptions),
        success_url=f"{ME_URL}#subscription",
        success_message=lambda s: (
            f"Подписка оформлена: с {format_datetime(s.started_at)} по {format_datetime(s.expires_at)}"
        ),
        failure_url=f"{ME_URL}#subscription",
    )


@router.post("/reservations/{reservation_id}/cancel")
async def cancel_reservation(
    reservation_id: int,
    viewer: ReaderViewer,
    session: SessionDep,
    reservations: Reservations,
    fines: Fines,
) -> Response:
    return await perform(
        session,
        lambda: reservations_api.cancel_reservation(reservation_id, viewer.user, reservations, fines),
        success_url=f"{ME_URL}#reservations",
        success_message=lambda r: f"Бронь книги «{r.book_title}» отменена",
        failure_url=f"{ME_URL}#reservations",
    )


@router.post("/interests")
async def save_interests(
    viewer: ReaderViewer,
    session: SessionDep,
    users: Users,
    genre_ids: Annotated[list[int] | None, Form()] = None,
) -> Response:
    return await perform(
        session,
        lambda: me_api.put_interests(InterestsUpdate(genre_ids=genre_ids or []), viewer.user, users),
        success_url=f"{ME_URL}#interests",
        success_message="Интересы сохранены",
        failure_url=f"{ME_URL}#interests",
    )
