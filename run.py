"""Start the API using Render's PORT or the first free local port."""
import os
import socket

import uvicorn


HOST = "0.0.0.0"
PORTS = range(8000, 8010)


def find_available_port() -> int:
    for port in PORTS:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
            try:
                server.bind((HOST, port))
            except OSError:
                continue
            return port
    raise RuntimeError("Порты 8000–8009 заняты. Освободите один из них и повторите запуск.")


def resolve_port() -> int:
    configured_port = os.getenv("PORT")
    if configured_port is None:
        return find_available_port()

    try:
        port = int(configured_port)
    except ValueError as exc:
        raise RuntimeError("Переменная PORT должна содержать число от 1 до 65535.") from exc

    if not 1 <= port <= 65535:
        raise RuntimeError("Переменная PORT должна содержать число от 1 до 65535.")

    return port


if __name__ == "__main__":
    port = resolve_port()
    print(f"Habit Tracker API запущен: http://127.0.0.1:{port}")
    print(f"Интерфейс: http://127.0.0.1:{port}/app-ui/")
    print(f"Документация: http://127.0.0.1:{port}/docs")
    uvicorn.run("app:app", host=HOST, port=port)
