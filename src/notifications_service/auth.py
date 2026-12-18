import jwt

from notifications_service.config import get_settings


def user_id_from_token(token: str) -> int | None:
    """Проверяет подпись и срок JWT, выданного API Service."""
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["exp", "sub"]},
        )
        return int(payload["sub"])
    except (jwt.InvalidTokenError, ValueError):
        return None
