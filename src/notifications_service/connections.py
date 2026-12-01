import asyncio
from typing import Any

from fastapi import WebSocket

SEND_TIMEOUT_SECONDS = 5


class ConnectionManager:
    """user_id -> открытые WebSocket-соединения (у пользователя их может быть несколько)."""

    def __init__(self) -> None:
        self._clients: dict[int, set[WebSocket]] = {}

    def add(self, user_id: int, websocket: WebSocket) -> None:
        self._clients.setdefault(user_id, set()).add(websocket)

    def remove(self, user_id: int, websocket: WebSocket) -> None:
        sockets = self._clients.get(user_id)
        if sockets is None:
            return
        sockets.discard(websocket)
        if not sockets:
            del self._clients[user_id]

    async def send(self, user_ids: list[int], message: dict[str, Any]) -> int:
        targets = [
            (user_id, websocket)
            for user_id in set(user_ids)
            for websocket in list(self._clients.get(user_id, ()))
        ]
        results = await asyncio.gather(*(self._send(ws, message) for _, ws in targets))
        for (user_id, websocket), ok in zip(targets, results):
            if not ok:
                self.remove(user_id, websocket)
        return sum(results)

    @staticmethod
    async def _send(websocket: WebSocket, message: dict[str, Any]) -> bool:
        try:
            async with asyncio.timeout(SEND_TIMEOUT_SECONDS):
                await websocket.send_json(message)
            return True
        except Exception:
            return False
