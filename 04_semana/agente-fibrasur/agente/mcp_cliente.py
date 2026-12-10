"""Cliente MCP del agente, con langchain-mcp-adapters: stdio o streamable HTTP por configuración.

Lo único que cambia entre transportes es el dict de conexión (ver `crear_cliente_mcp`).
El grafo solo recibe `llamar_tool(nombre, args)` y el conjunto `tools_lectura`:
nunca ve el token, que queda guardado dentro de la conexión.

    mcp = await herramientas_para("ana.soporte", "stdio")            # o "http" (servidor ya levantado)
    await mcp.llamar_tool("listar_tickets", {"cod_cliente": 2})       # -> dict con los datos
"""
import json
import re
import sys
from pathlib import Path
from typing import Literal

from langchain_core.tools import BaseTool, ToolException
from langchain_mcp_adapters.client import MultiServerMCPClient

from .login import API_URL, obtener_token
from .usuarios import rol_de

RAIZ = Path(__file__).resolve().parent.parent  # carpeta agente-fibrasur: desde acá se lanza mcp_server
URL_MCP = "http://127.0.0.1:8000/mcp"
SERVIDOR = "fibrasur"  # nombre de la conexión dentro de MultiServerMCPClient


class ErrorHerramienta(Exception):
    """La tool respondió con error (isError=true). `codigo` es el [E-xxx] que puso el servidor MCP."""

    def __init__(self, codigo: str, mensaje: str):
        self.codigo, self.mensaje = codigo, mensaje
        super().__init__(f"[{codigo}] {mensaje}")


def error_desde_texto(texto: str) -> ErrorHerramienta:
    """'Error executing tool x: [E-103] Permiso denegado...' -> ErrorHerramienta('E-103', 'Permiso denegado...')."""
    m = re.search(r"\[(E-[A-Z0-9]+)\]\s*(.*)", texto, re.DOTALL)
    if m is None:  # error sin código conocido: igual lo marcamos, nunca se pierde
        return ErrorHerramienta("E-MCP", texto.strip())
    return ErrorHerramienta(m.group(1), m.group(2).strip())


def crear_cliente_mcp(transporte: Literal["stdio", "http"], token: str, url: str | None = None) -> MultiServerMCPClient:
    if transporte == "stdio":
        # stdio: el adaptador LANZA el servidor como proceso hijo; el token viaja por variable de entorno.
        conexion = {
            "transport": "stdio",
            "command": sys.executable,
            "args": ["-m", "mcp_server.server", "--transport", "stdio"],
            "env": {"API_URL": API_URL, "API_TOKEN": token},
            "cwd": str(RAIZ),
        }
    elif transporte == "http":
        # streamable HTTP: el servidor ya está corriendo; el token viaja en el header de cada petición.
        conexion = {
            "transport": "streamable_http",
            "url": url or URL_MCP,
            "headers": {"Authorization": f"Bearer {token}"},
        }
    else:
        raise ValueError(f"Transporte desconocido: {transporte!r} (usá 'stdio' o 'http')")
    # handle_tool_errors=False: un isError=true llega como ToolException y lo convertimos en ErrorHerramienta.
    return MultiServerMCPClient({SERVIDOR: conexion}, handle_tool_errors=False)


class HerramientasMCP:
    """Las tools del servidor, cargadas UNA vez (tools/list). Cada llamada abre su propia sesión MCP."""

    def __init__(self, tools: list[BaseTool]):
        self._tools = {t.name: t for t in tools}
        # El adaptador copia las annotations MCP de cada tool a `tool.metadata` (readOnlyHint, destructiveHint...).
        self.tools_lectura = {n for n, t in self._tools.items() if (t.metadata or {}).get("readOnlyHint") is True}

    async def llamar_tool(self, nombre: str, args: dict) -> dict:
        if nombre not in self._tools:
            raise ErrorHerramienta("E-MCP", f"La herramienta '{nombre}' no existe en el servidor MCP.")
        try:
            bloques = await self._tools[nombre].ainvoke(args)  # [{"type": "text", "text": "<json>"}]
        except ToolException as e:  # isError=true: error de la API traducido por el servidor
            raise error_desde_texto(str(e)) from e
        except Exception as e:  # el servidor MCP no arrancó / no responde: el grafo no debe explotar
            raise ErrorHerramienta("E-MCP", f"No pude hablar con el servidor MCP ({type(e).__name__}).") from e
        texto = "".join(b["text"] for b in bloques if b.get("type") == "text")
        return json.loads(texto)


async def cargar_herramientas(cliente: MultiServerMCPClient) -> HerramientasMCP:
    return HerramientasMCP(await cliente.get_tools())


async def herramientas_para(usuario: str, transporte: Literal["stdio", "http"], url: str | None = None) -> HerramientasMCP:
    """Capa de la APLICACIÓN: usuario -> rol -> token (login) -> cliente MCP. El LLM no participa."""
    token = obtener_token(rol_de(usuario))
    return await cargar_herramientas(crear_cliente_mcp(transporte, token, url))
