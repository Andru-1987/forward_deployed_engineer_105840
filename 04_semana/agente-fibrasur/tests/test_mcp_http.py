"""Integración: el MISMO servidor MCP por streamable HTTP; la identidad viaja en cada petición."""
import asyncio
import json
import os
from contextlib import asynccontextmanager

import httpx
import httpx2  # el cliente HTTP que usa mcp 2.x (viene con el paquete mcp)
import pytest
from mcp import ClientSession, MCPError
from mcp.client.streamable_http import streamable_http_client

from agente.login import obtener_token

# El fixture `url_mcp` (servidor MCP HTTP en un puerto libre) vive en conftest.py: lo comparten varios tests.

API_URL = os.getenv("API_URL", "http://localhost:8080")


def _api_arriba() -> bool:
    try:
        return httpx.post(f"{API_URL}/oauth/token", timeout=2).status_code in (400, 401)
    except httpx.HTTPError:
        return False


pytestmark = pytest.mark.skipif(not _api_arriba(), reason="API legacy no disponible en " + API_URL)


@asynccontextmanager
async def _sesion(url: str, token: str | None):
    """mcp 2.x: los headers se configuran en el cliente HTTP (httpx2) que se le pasa al transporte."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx2.AsyncClient(headers=headers) as http:
        async with streamable_http_client(url, http_client=http) as (leer, escribir):
            async with ClientSession(leer, escribir) as sesion:
                await sesion.initialize()
                yield sesion


async def _llamar(url: str, token: str | None, tool: str, args: dict):
    async with _sesion(url, token) as sesion:
        return await sesion.call_tool(tool, args)


def test_tools_list_y_lectura_con_bearer(url_mcp):
    async def todo():
        async with _sesion(url_mcp, obtener_token("soporte", API_URL)) as s:
            return await s.list_tools(), await s.call_tool("consultar_ticket", {"ticket_id": 1})

    tools, resp = asyncio.run(todo())
    assert len(tools.tools) == 5
    assert not resp.is_error and json.loads(resp.content[0].text)["estado"] == "abierto"


def test_la_identidad_es_por_peticion_dos_roles_un_mismo_servidor(url_mcp):
    async def ambos():
        return await asyncio.gather(
            _llamar(url_mcp, obtener_token("soporte", API_URL), "listar_tickets", {}),
            _llamar(url_mcp, obtener_token("rrhh", API_URL), "listar_tickets", {}),
        )

    soporte, rrhh = asyncio.run(ambos())
    assert not soporte.is_error
    assert rrhh.is_error and "[E-103]" in rrhh.content[0].text


def test_sin_header_falla_aunque_el_entorno_tenga_un_token(url_mcp):
    r = asyncio.run(_llamar(url_mcp, None, "consultar_ticket", {"ticket_id": 1}))
    assert r.is_error and "[E-AUTH]" in r.content[0].text


def test_token_basura_lo_rechaza_la_api_no_el_mcp(url_mcp):
    r = asyncio.run(_llamar(url_mcp, "no-es-un-jwt", "consultar_ticket", {"ticket_id": 1}))
    assert r.is_error and "[E-102]" in r.content[0].text


def test_resource_reglas_por_http_usa_el_token_del_header(url_mcp):
    async def leer_reglas(token):
        async with _sesion(url_mcp, token) as s:
            return await s.read_resource("reglas://api")

    resp = asyncio.run(leer_reglas(obtener_token("soporte", API_URL)))
    assert "critica" in resp.contents[0].text


def test_resource_reglas_por_http_sin_header_falla_aunque_el_entorno_tenga_un_token(url_mcp):
    """Un resource fallido es un error de PROTOCOLO (MCPError), no un resultado con isError."""
    async def leer_sin_token():
        async with _sesion(url_mcp, None) as s:
            try:
                await s.read_resource("reglas://api")
            except MCPError as e:  # se captura adentro de la sesión (afuera llegaría envuelto en un ExceptionGroup)
                return e

    error = asyncio.run(leer_sin_token())
    assert isinstance(error, MCPError) and "[E-AUTH]" in str(error)
