"""Ponto de entrada local do GCP Circuit Breaker (http://127.0.0.1:8787)."""

from __future__ import annotations

import uvicorn

from app.server import app
from app.storage import init_db


def main() -> None:
    init_db()
    host = "127.0.0.1"
    port = 8787
    print(f"\nGCP Circuit Breaker rodando em: http://{host}:{port}\n")
    uvicorn.run("app.server:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    main()
