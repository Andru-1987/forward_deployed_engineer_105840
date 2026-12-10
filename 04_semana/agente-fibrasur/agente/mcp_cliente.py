"""Cliente MCP del agente, con langchain-mcp-adapters: stdio o streamable HTTP por configuración.

Lo único que cambia entre transportes es el dict de conexión (ver `crear_cliente_mcp`).
El grafo solo recibe `llamar_tool(nombre, args)` y los conjuntos `tools_lectura` / `tools_escritura`:
nunca ve el token, que queda guardado dentro de la conexión (y se renueva acá si vence).

    mcp = await herramientas_para("ana.soporte", "stdio")            # o "http" (servidor ya levantado)
    await mcp.llamar_tool("listar_tickets", {"cod_cliente": 2})       # -> dict con los datos
"""
import json
import re
import sys
from pathlib import Path
from typing import Awaitable, Callable, Literal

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


Reconectar = Callable[[], Awaitable[list[BaseTool]]]  # renueva el token y devuelve las tools con el token nuevo


class HerramientasMCP:
    """Las tools del servidor, cargadas UNA vez (tools/list). Cada llamada abre su propia sesión MCP.

    `reconectar` (opcional): si la API responde E-108 (token vencido), se llama UNA vez para renovar
    el token y rearmar las tools, y se reintenta la MISMA llamada una sola vez.
    """

    def __init__(self, tools: list[BaseTool], reconectar: Reconectar | None = None):
        self._reconectar = reconectar
        self._cargar(tools)

    def _cargar(self, tools: list[BaseTool]) -> None:
        self._tools = {t.name: t for t in tools}
        # El adaptador copia las annotations MCP de cada tool a `tool.metadata` (readOnlyHint, destructiveHint...).
        # Sin annotation clara una tool no entra en NINGUNA lista: ni se lee ni se escribe con ella.
        hint = {n: (t.metadata or {}).get("readOnlyHint") for n, t in self._tools.items()}
        self.tools_lectura = {n for n, h in hint.items() if h is True}
        self.tools_escritura = {n for n, h in hint.items() if h is False}

    def catalogo(self) -> list[dict]:
        """Lo que el LLM necesita saber de cada tool (ver decisor_llm.py): nombre, descripción, si es solo
        lectura y sus parámetros. Las tools sin annotation clara NO aparecen: el LLM ni se entera de ellas."""
        catalogo = []
        for nombre in sorted(self.tools_lectura | self.tools_escritura):
            t = self._tools[nombre]
            esquema = t.args_schema or {}  # con MCP es el inputSchema (dict); en tools de LangChain, un modelo Pydantic
            if not isinstance(esquema, dict):
                esquema = esquema.model_json_schema()
            catalogo.append({"name": nombre, "description": t.description, "solo_lectura": nombre in self.tools_lectura,
                             "parametros": list(esquema.get("properties", {}))})
        return catalogo

    async def llamar_tool(self, nombre: str, args: dict) -> dict:
        try:
            return await self._llamar(nombre, args)
        except ErrorHerramienta as e:
            if e.codigo != "E-108" or self._reconectar is None:
                raise
        # Token vencido: la API lo rechazó ANTES de hacer nada, así que reintentar (incluso una escritura
        # ya aprobada) es seguro. Una sola vez: si vuelve a fallar, el error sigue su curso normal.
        try:
            self._cargar(await self._reconectar())
        except Exception as e:
            raise ErrorHerramienta("E-108", f"El token venció y no pude renovarlo ({type(e).__name__}).") from e
        return await self._llamar(nombre, args)

    async def _llamar(self, nombre: str, args: dict) -> dict:
        if nombre not in self._tools:
            raise ErrorHerramienta("E-MCP", f"La herramienta '{nombre}' no existe en el servidor MCP.")
        try:
            bloques = await self._tools[nombre].ainvoke(args)  # [{"type": "text", "text": "<json>"}]
        except ToolException as e:  # isError=true: error de la API traducido por el servidor
            raise error_desde_texto(str(e)) from e
        except Exception as e:  # el servidor MCP no arrancó / no responde: el grafo no debe explotar
            raise ErrorHerramienta("E-MCP", f"No pude hablar con el servidor MCP ({type(e).__name__}).") from e
        texto = "".join(b["text"] for b in bloques if b.get("type") == "text")
        try:
            return json.loads(texto)
        except ValueError as e:  # la tool respondió, pero no con JSON: error controlado, no excepción suelta
            raise ErrorHerramienta("E-MCP", "La respuesta del servidor MCP no es JSON legible.") from e


async def cargar_herramientas(cliente: MultiServerMCPClient, reconectar: Reconectar | None = None) -> HerramientasMCP:
    return HerramientasMCP(await cliente.get_tools(), reconectar)


async def herramientas_para(usuario: str, transporte: Literal["stdio", "http"], url: str | None = None,
                            renovar_token: Callable[[], str] | None = None,
                            token: str | None = None) -> HerramientasMCP:
    """Capa de la APLICACIÓN: usuario -> rol -> token (login) -> cliente MCP. El LLM no participa.

    `renovar_token`: callable que hace login de nuevo (p. ej. `lambda: obtener_token(rol)`); se usa ante E-108.
    `token`: para demos/tests (p. ej. un token ya vencido); por defecto se hace login.
    """
    rol = rol_de(usuario)
    token = token or obtener_token(rol)
    reconectar = None
    if renovar_token is not None:
        async def reconectar() -> list[BaseTool]:
            return await crear_cliente_mcp(transporte, renovar_token(), url).get_tools()
    return await cargar_herramientas(crear_cliente_mcp(transporte, token, url), reconectar)
