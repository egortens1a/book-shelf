from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Book, BookGenre, Role, RoleTypes, User, UserGenre, UserStatus, WishlistItem


class NotificationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def interested_readers(self, book_id: int) -> list[int]:
        recipients = await self.session.scalars(
            select(User.id)
            .join(Role, Role.id == User.role_id)
            .join(UserGenre, UserGenre.user_id == User.id)
            .join(BookGenre, BookGenre.genre_id == UserGenre.genre_id)
            .where(
                BookGenre.book_id == book_id,
                Role.name == RoleTypes.READER,
                User.status == UserStatus.ACTIVE,
            )
            .distinct()
            .order_by(User.id)
        )
        return list(recipients)

    async def waiting_readers(self, book_id: int) -> list[int]:
        recipients = await self.session.scalars(
            select(User.id)
            .join(Role, Role.id == User.role_id)
            .join(WishlistItem, WishlistItem.user_id == User.id)
            .where(
                WishlistItem.book_id == book_id,
                Role.name == RoleTypes.READER,
                User.status == UserStatus.ACTIVE,
            )
            .order_by(User.id)
        )
        return list(recipients)

    async def librarians(self) -> list[int]:
        recipients = await self.session.scalars(
            select(User.id)
            .join(Role, Role.id == User.role_id)
            .where(Role.name == RoleTypes.LIBRARIAN, User.status == UserStatus.ACTIVE)
            .order_by(User.id)
        )
        return list(recipients)

    async def book_title(self, book_id: int) -> str:
        result = await self.session.execute(select(Book.title).where(Book.id == book_id))
        return result.scalar_one()
