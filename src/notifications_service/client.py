"""Консольный клиент уведомлений BookShelf.

    python -m notifications_service.client --email librarian@bookshelf.local --password Librarian-Pass-123
    python -m notifications_service.client --token <JWT>
"""

import argparse
import asyncio
import json
import os
import ssl
import sys
import urllib.parse
import urllib.request
from datetime import datetime

import websockets
from websockets.exceptions import ConnectionClosed, InvalidStatus


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Консольный клиент уведомлений BookShelf")
    parser.add_argument("--url", default=os.getenv("NOTIFICATIONS_WS_URL", "ws://127.0.0.1:8001/ws"))
    parser.add_argument("--api", default=os.getenv("BOOKSHELF_API_URL", "https://127.0.0.1"))
    parser.add_argument("--token", default=os.getenv("BOOKSHELF_TOKEN"))
    parser.add_argument("--email")
    parser.add_argument("--password")
    args = parser.parse_args()
    if not args.token and not (args.email and args.password):
        parser.error("укажите --token или --email и --password")
    return args


def login(api_url: str, email: str, password: str) -> str:
    data = urllib.parse.urlencode({"username": email, "password": password}).encode()
    # У Nginx учебного стенда самоподписанный сертификат.
    context = ssl._create_unverified_context()
    with urllib.request.urlopen(f"{api_url.rstrip('/')}/login", data, timeout=10, context=context) as response:
        return json.load(response)["access_token"]


def show(raw: str) -> None:
    message = json.loads(raw)
    if message["type"] == "Connected":
        print(f"Подключено как пользователь {message['user_id']}. Ожидание уведомлений (Ctrl+C - выход)")
        return
    print(f"[{datetime.now():%H:%M:%S}] {message['type']}: {message['message']}", flush=True)


async def listen(url: str, token: str) -> None:
    headers = {"Authorization": f"Bearer {token}"}
    async for websocket in websockets.connect(url, additional_headers=headers):
        try:
            async for raw in websocket:
                show(raw)
        except ConnectionClosed:
            print("Соединение потеряно, переподключение...")


def main() -> None:
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    args = parse_args()
    try:
        token = args.token or login(args.api, args.email, args.password)
        asyncio.run(listen(args.url, token))
    except InvalidStatus as exc:
        sys.exit(f"Сервер отклонил подключение (HTTP {exc.response.status_code}): неверный или истёкший токен")
    except OSError as exc:
        sys.exit(f"Ошибка подключения: {exc}")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
