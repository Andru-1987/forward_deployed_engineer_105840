"""Cliente MCP "a mano": muestra el protocolo sin LangGraph ni LLM.

    uv run python -m agente.cliente_mcp_crudo --rol soporte                       # stdio
    uv run python -m mcp_server.server --transport http --port 8000               # (otra terminal)
    uv run python -m agente.cliente_mcp_crudo --rol soporte --transport http      # streamable HTTP

Pasos del protocolo: initialize -> tools/list -> tools/call (y resources/read).
"""
import argparse
import asyncio
import json
import sys
from contextlib import asynccontextmanager

import httpx2  # el cliente HTTP que usa mcp 2.x (viene instalado con el paquete mcp)
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

from .login import API_URL, obtener_token


def mostrar(r) -> None:
    """Un error de herramienta NO es una excepción: llega como resultado con isError=true."""
    texto = r.content[0].text  # mcp 2.x: atributos en snake_case (is_error); en el JSON viaja como "isError"
    print("  ERROR ->" if r.is_error else "  ok ->", texto if r.is_error else json.dumps(json.loads(texto), ensure_ascii=False)[:300])


@asynccontextmanager
async def abrir_sesion(transporte: str, token: str, url: str):
    """Lo UNICO que cambia entre transportes es como se abre el canal y como viaja el token."""
    if transporte == "stdio":
        # stdio: el cliente LANZA el servidor como proceso hijo; el token va por variable de entorno.
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "mcp_server.server", "--transport", "stdio"],
            env={"API_URL": API_URL, "API_TOKEN": token},
        )
        async with stdio_client(params) as (leer, escribir):
            async with ClientSession(leer, escribir) as sesion:
                yield sesion
    else:
        # streamable HTTP: el servidor ya esta corriendo; el token va en el header de cada peticion
        # (en mcp 2.x los headers se configuran en el cliente HTTP que se le pasa al transporte).
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=30) as http:
            async with streamable_http_client(url, http_client=http) as (leer, escribir):
                async with ClientSession(leer, escribir) as sesion:
                    yield sesion


async def demo(rol: str, transporte: str, url: str) -> None:
    token = obtener_token(rol)  # el LLM nunca ve este token
    async with abrir_sesion(transporte, token, url) as sesion:
        init = await sesion.initialize()                       # 1. handshake
        print(f"initialize -> servidor '{init.server_info.name}', protocolo {init.protocol_version}")

        tools = await sesion.list_tools()                      # 2. descubrir herramientas
        print("\ntools/list:")
        for t in tools.tools:
            modo = "lectura" if t.annotations and t.annotations.read_only_hint else "ESCRITURA"
            print(f"  - {t.name} [{modo}] args={list(t.input_schema['properties'])}")

        print("\ntools/call consultar_ticket(ticket_id=1):")  # 3. ejecutar
        r = await sesion.call_tool("consultar_ticket", {"ticket_id": 1})
        mostrar(r)

        print("\ntools/call listar_tickets():")
        r = await sesion.call_tool("listar_tickets", {})
        mostrar(r)

        try:
            regla = await sesion.read_resource("reglas://api")
            print("\nresources/read reglas://api ->", json.loads(regla.contents[0].text)["reglas"][0])
        except Exception as e:  # un resource fallido sí es un error de protocolo
            print("\nresources/read reglas://api -> ERROR:", e)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--rol", default="soporte", choices=["soporte", "rrhh", "admin"])
    p.add_argument("--transport", default="stdio", choices=["stdio", "http"])
    p.add_argument("--url", default="http://127.0.0.1:8000/mcp")
    a = p.parse_args()
    asyncio.run(demo(a.rol, a.transport, a.url))
