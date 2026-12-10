"""Integración: el MISMO servidor MCP por streamable HTTP; la identidad viaja en cada petición."""
import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client  # v1.30: renombrado streamable_http_client (deprecado, aun funciona)

from agente.login import obtener_token

API_URL = os.getenv("API_URL", "http://localhost:8080")
RAIZ = Path(__file__).resolve().parent.parent


def _api_arriba() -> bool:
    try:
        return httpx.post(f"{API_URL}/oauth/token", timeout=2).status_code in (400, 401)
    except httpx.HTTPError:
        return False


pytestmark = pytest.mark.skipif(not _api_arriba(), reason="API legacy no disponible en " + API_URL)


def _puerto_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def url_mcp():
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


async def _llamar(url: str, token: str | None, tool: str, args: dict):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with streamablehttp_client(url, headers=headers) as (leer, escribir, _):
        async with ClientSession(leer, escribir) as sesion:
            await sesion.initialize()
            return await sesion.call_tool(tool, args)


def test_tools_list_y_lectura_con_bearer(url_mcp):
    async def todo():
        token = obtener_token("soporte", API_URL)
        async with streamablehttp_client(url_mcp, headers={"Authorization": f"Bearer {token}"}) as (r, w, _):
            async with ClientSession(r, w) as s:
                await s.initialize()
                return await s.list_tools(), await s.call_tool("consultar_ticket", {"ticket_id": 1})

    tools, resp = asyncio.run(todo())
    assert len(tools.tools) == 5
    assert not resp.isError and json.loads(resp.content[0].text)["estado"] == "abierto"


def test_la_identidad_es_por_peticion_dos_roles_un_mismo_servidor(url_mcp):
    async def ambos():
        return await asyncio.gather(
            _llamar(url_mcp, obtener_token("soporte", API_URL), "listar_tickets", {}),
            _llamar(url_mcp, obtener_token("rrhh", API_URL), "listar_tickets", {}),
        )

    soporte, rrhh = asyncio.run(ambos())
    assert not soporte.isError
    assert rrhh.isError and "[E-103]" in rrhh.content[0].text


def test_sin_header_falla_aunque_el_entorno_tenga_un_token(url_mcp):
    r = asyncio.run(_llamar(url_mcp, None, "consultar_ticket", {"ticket_id": 1}))
    assert r.isError and "[E-AUTH]" in r.content[0].text


def test_token_basura_lo_rechaza_la_api_no_el_mcp(url_mcp):
    r = asyncio.run(_llamar(url_mcp, "no-es-un-jwt", "consultar_ticket", {"ticket_id": 1}))
    assert r.isError and "[E-102]" in r.content[0].text


def test_resource_reglas_por_http_usa_el_token_del_header(url_mcp):
    async def leer_reglas(token):
        async with streamablehttp_client(url_mcp, headers={"Authorization": f"Bearer {token}"}) as (r, w, _):
            async with ClientSession(r, w) as s:
                await s.initialize()
                return await s.read_resource("reglas://api")

    resp = asyncio.run(leer_reglas(obtener_token("soporte", API_URL)))
    assert "critica" in resp.contents[0].text
