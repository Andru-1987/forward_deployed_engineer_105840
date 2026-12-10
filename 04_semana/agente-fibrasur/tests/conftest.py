"""Fixtures compartidas por los tests de integración (necesitan la API Go: docker compose up -d --build)."""
import os
from pathlib import Path

import httpx
import pytest

from agente.apoyo_demo import servidor_mcp_http

API_URL = os.getenv("API_URL", "http://localhost:8080")
RAIZ = Path(__file__).resolve().parent.parent


def api_arriba() -> bool:
    try:
        return httpx.post(f"{API_URL}/oauth/token", timeout=2).status_code in (400, 401)
    except httpx.HTTPError:
        return False


@pytest.fixture(scope="session")
def url_mcp():
    """Levanta el servidor MCP por streamable HTTP en un puerto libre y devuelve su URL (ver agente/apoyo_demo.py)."""
    if not api_arriba():
        pytest.skip("API legacy no disponible en " + API_URL)
    with servidor_mcp_http() as url:
        yield url
