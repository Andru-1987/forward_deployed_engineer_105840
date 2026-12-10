"""Integración: servidor MCP real por stdio contra la API Go real (docker compose up -d --build)."""
import asyncio
import json
import os
import sys
from pathlib import Path

import httpx
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from agente.login import obtener_token

API_URL = os.getenv("API_URL", "http://localhost:8080")
RAIZ = Path(__file__).resolve().parent.parent


def _api_arriba() -> bool:
    try:
        return httpx.post(f"{API_URL}/oauth/token", timeout=2).status_code in (400, 401)
    except httpx.HTTPError:
        return False


pytestmark = pytest.mark.skipif(not _api_arriba(), reason="API legacy no disponible en " + API_URL)


async def _con_sesion(rol: str, usar):
    token = obtener_token(rol, API_URL)
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "mcp_server.server", "--transport", "stdio"],
        cwd=str(RAIZ), env={"API_URL": API_URL, "API_TOKEN": token},
    )
    async with stdio_client(params) as (leer, escribir):
        async with ClientSession(leer, escribir) as sesion:
            await sesion.initialize()
            return await usar(sesion)


def correr(rol, usar):
    return asyncio.run(_con_sesion(rol, usar))


def test_tools_list_expone_cinco_tools_y_marca_las_de_lectura():
    tools = correr("soporte", lambda s: s.list_tools())
    por_nombre = {t.name: t for t in tools.tools}
    assert set(por_nombre) == {"consultar_cliente", "listar_tickets", "consultar_ticket", "crear_ticket", "actualizar_ticket"}
    assert "delete" not in " ".join(por_nombre)
    for lectura in ("consultar_cliente", "listar_tickets", "consultar_ticket"):
        assert por_nombre[lectura].annotations.read_only_hint is True
    for escritura in ("crear_ticket", "actualizar_ticket"):
        assert por_nombre[escritura].annotations.read_only_hint is False
    assert por_nombre["crear_ticket"].annotations.destructive_hint is False
    assert por_nombre["actualizar_ticket"].annotations.destructive_hint is True
    # mcp 2.x: los atributos de Python van en snake_case (input_schema); en el JSON del protocolo siguen en camelCase.
    assert por_nombre["consultar_ticket"].input_schema["properties"]["ticket_id"]["type"] == "integer"


def test_tools_call_lectura_devuelve_datos_normalizados():
    async def usar(s):
        return await s.call_tool("consultar_ticket", {"ticket_id": 1})

    r = correr("soporte", usar)
    assert not r.is_error
    datos = json.loads(r.content[0].text)
    assert datos["estado"] == "abierto" and datos["cod_cliente"] == 2


def test_resource_reglas_api():
    async def usar(s):
        return await s.read_resource("reglas://api")

    r = correr("soporte", usar)
    assert "critica" in r.contents[0].text


def test_rrhh_recibe_error_de_permiso_traducido():
    async def usar(s):
        return await s.call_tool("listar_tickets", {})

    r = correr("rrhh", usar)
    assert r.is_error and "[E-103]" in r.content[0].text
