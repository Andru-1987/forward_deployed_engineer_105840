"""Fixtures compartidas por los tests de integración (necesitan la API Go: docker compose up -d --build)."""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from agente.login import obtener_token

API_URL = os.getenv("API_URL", "http://localhost:8080")
RAIZ = Path(__file__).resolve().parent.parent


def api_arriba() -> bool:
    try:
        return httpx.post(f"{API_URL}/oauth/token", timeout=2).status_code in (400, 401)
    except httpx.HTTPError:
        return False


def _puerto_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def url_mcp():
    """Levanta el servidor MCP por streamable HTTP en un puerto libre y devuelve su URL."""
    if not api_arriba():
        pytest.skip("API legacy no disponible en " + API_URL)
    puerto = _puerto_libre()
    # Se deja un API_TOKEN válido en el entorno a propósito: en HTTP NO debe usarse.
    env = {**os.environ, "API_URL": API_URL, "API_TOKEN": obtener_token("admin", API_URL)}
    proc = subprocess.Popen(
        [sys.executable, "-m", "mcp_server.server", "--transport", "http", "--port", str(puerto)],
        cwd=RAIZ, env=env, stderr=subprocess.DEVNULL,
    )
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", puerto), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    else:
        proc.kill()
        pytest.fail("el servidor MCP HTTP no arrancó")
    yield f"http://127.0.0.1:{puerto}/mcp"
    proc.terminate()
    proc.wait(timeout=5)
