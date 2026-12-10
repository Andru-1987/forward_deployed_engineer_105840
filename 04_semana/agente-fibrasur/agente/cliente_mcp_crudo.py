"""Cliente MCP "a mano": muestra el protocolo sin LangGraph ni LLM.

    uv run python -m agente.cliente_mcp_crudo --rol soporte

Pasos del protocolo: initialize -> tools/list -> tools/call (y resources/read).
"""
import argparse
import asyncio
import json
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .login import API_URL, obtener_token


def mostrar(r) -> None:
    """Un error de herramienta NO es una excepción: llega como resultado con isError=true."""
    texto = r.content[0].text
    print("  ERROR ->" if r.isError else "  ok ->", texto if r.isError else json.dumps(json.loads(texto), ensure_ascii=False)[:300])


async def demo(rol: str) -> None:
    token = obtener_token(rol)  # el LLM nunca ve este token
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "mcp_server.server", "--transport", "stdio"],
        env={"API_URL": API_URL, "API_TOKEN": token},
    )
    async with stdio_client(params) as (leer, escribir):
        async with ClientSession(leer, escribir) as sesion:
            init = await sesion.initialize()                       # 1. handshake
            print(f"initialize -> servidor '{init.serverInfo.name}', protocolo {init.protocolVersion}")

            tools = await sesion.list_tools()                      # 2. descubrir herramientas
            print("\ntools/list:")
            for t in tools.tools:
                modo = "lectura" if t.annotations and t.annotations.readOnlyHint else "ESCRITURA"
                print(f"  - {t.name} [{modo}] args={list(t.inputSchema['properties'])}")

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
    asyncio.run(demo(p.parse_args().rol))
