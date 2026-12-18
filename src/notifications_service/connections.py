import asyncio
import json
from typing import Any

from websockets.asyncio.server import ServerConnection

SEND_TIMEOUT_SECONDS = 5


class ConnectionManager:
    """user_id -> открытые WebSocket-соединения (у пользователя их может быть несколько)."""

    def __init__(self) -> None:
        self._clients: dict[int, set[ServerConnection]] = {}

    def add(self, user_id: int, websocket: ServerConnection) -> None:
        self._clients.setdefault(user_id, set()).add(websocket)

    def remove(self, user_id: int, websocket: ServerConnection) -> None:
        sockets = self._clients.get(user_id)
        if sockets is None:
            return
        sockets.discard(websocket)
        if not sockets:
            del self._clients[user_id]

    async def send(self, user_ids: list[int], message: dict[str, Any]) -> int:
        data = json.dumps(message, ensure_ascii=False)
        targets = [
            (user_id, websocket)
            for user_id in set(user_ids)
            for websocket in list(self._clients.get(user_id, ()))
        ]
        results = await asyncio.gather(*(self._send(ws, data) for _, ws in targets))
        for (user_id, websocket), ok in zip(targets, results):
            if not ok:
                self.remove(user_id, websocket)
        return sum(results)

    @staticmethod
    async def _send(websocket: ServerConnection, data: str) -> bool:
        try:
            async with asyncio.timeout(SEND_TIMEOUT_SECONDS):
                await websocket.send(data)
            return True
        except Exception:
            return False
