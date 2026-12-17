"""Сервисы для веб-обработчиков: те же фабрики, что у REST API (app.api.deps).

Отдельных сервисов у интерфейса нет: страницы работают с тем же сервисным
слоем и той же сессией БД на запрос.
"""

from typing import Annotated

from fastapi import Depends

from app.api.deps import (
    get_book_copy_service,
    get_catalog_service,
    get_directory_service,
    get_fine_service,
    get_rating_service,
    get_reading_service,
    get_recommendation_service,
    get_reservation_service,
    get_subscription_service,
    get_user_service,
    get_wishlist_service,
)
from app.services.book_copy_service import BookCopyService
from app.services.catalog_service import CatalogService
from app.services.directory_service import DirectoryService
from app.services.fine_service import FineService
from app.services.rating_service import RatingService
from app.services.reading_service import ReadingService
from app.services.recommendation_service import RecommendationService
from app.services.reservation_service import ReservationService
from app.services.subscription_service import SubscriptionService
from app.services.user_service import UserService
from app.services.wishlist_service import WishlistService

Catalog = Annotated[CatalogService, Depends(get_catalog_service)]
Copies = Annotated[BookCopyService, Depends(get_book_copy_service)]
Directory = Annotated[DirectoryService, Depends(get_directory_service)]
Fines = Annotated[FineService, Depends(get_fine_service)]
Ratings = Annotated[RatingService, Depends(get_rating_service)]
Reading = Annotated[ReadingService, Depends(get_reading_service)]
Recommendations = Annotated[RecommendationService, Depends(get_recommendation_service)]
Reservations = Annotated[ReservationService, Depends(get_reservation_service)]
Subscriptions = Annotated[SubscriptionService, Depends(get_subscription_service)]
Users = Annotated[UserService, Depends(get_user_service)]
Wishlist = Annotated[WishlistService, Depends(get_wishlist_service)]
