"""Cliente MCP del agente, con el SDK oficial `mcp` 2.x: stdio o streamable HTTP por configuración.

Lo único que cambia entre transportes es cómo se abre la sesión (ver `ConexionMCP._sesion`).
El grafo solo recibe `llamar_tool(nombre, args)` y los conjuntos `tools_lectura` / `tools_escritura`:
nunca ve el token, que queda guardado dentro de la conexión (y se renueva acá si vence).

    mcp = await herramientas_para("ana.soporte", "stdio")            # o "http" (servidor ya levantado)
    await mcp.llamar_tool("listar_tickets", {"cod_cliente": 2})       # -> dict con los datos
"""
import json
import re
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator, Awaitable, Callable, Literal

import httpx2  # el cliente HTTP que usa mcp 2.x (viene instalado con el paquete mcp)
from mcp import Client, StdioServerParameters, types
from mcp.client.streamable_http import streamable_http_client

from .login import API_URL, obtener_token
from .usuarios import rol_de

RAIZ = Path(__file__).resolve().parent.parent  # carpeta agente-fibrasur: desde acá se lanza mcp_server
URL_MCP = "http://127.0.0.1:8000/mcp"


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


class ConexionMCP:
    """Cómo llegar al servidor MCP y con qué token. Abre una sesión NUEVA por operación
    (stdio = un proceso por llamada: lento, pero simple y sin estado compartido)."""

    def __init__(self, transporte: Literal["stdio", "http"], token: str, url: str | None = None):
        if transporte not in ("stdio", "http"):
            raise ValueError(f"Transporte desconocido: {transporte!r} (usá 'stdio' o 'http')")
        self.transporte, self._token, self.url = transporte, token, url or URL_MCP

    @asynccontextmanager
    async def _sesion(self) -> AsyncIterator[Client]:
        if self.transporte == "stdio":
            # stdio: el cliente LANZA el servidor como proceso hijo; el token viaja por variable de entorno.
            servidor = StdioServerParameters(
                command=sys.executable, args=["-m", "mcp_server.server", "--transport", "stdio"],
                env={"API_URL": API_URL, "API_TOKEN": self._token}, cwd=str(RAIZ),
            )
            async with Client(servidor) as cliente:  # Client hace el handshake (initialize) al entrar
                yield cliente
        else:
            # streamable HTTP: el servidor ya está corriendo; el token viaja en el header de cada petición.
            # En mcp 2.x los headers se configuran en el cliente HTTP que se le pasa al transporte.
            async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {self._token}"}, timeout=30) as http:
                async with Client(streamable_http_client(self.url, http_client=http)) as cliente:
                    yield cliente

    async def listar_tools(self) -> list[types.Tool]:
        async with self._sesion() as cliente:
            return (await cliente.list_tools()).tools  # tools/list

    async def llamar(self, nombre: str, args: dict) -> types.CallToolResult:
        async with self._sesion() as cliente:
            return await cliente.call_tool(nombre, args)  # tools/call


def crear_cliente_mcp(transporte: Literal["stdio", "http"], token: str, url: str | None = None) -> ConexionMCP:
    return ConexionMCP(transporte, token, url)


Reconectar = Callable[[], Awaitable[ConexionMCP]]  # renueva el token y devuelve una conexión con el token nuevo


class HerramientasMCP:
    """Las tools del servidor, cargadas UNA vez (tools/list). Cada llamada abre su propia sesión MCP.

    `reconectar` (opcional): si la API responde E-108 (token vencido), se llama UNA vez para renovar
    el token y recargar las tools, y se reintenta la MISMA llamada una sola vez.
    """

    def __init__(self, tools: list[types.Tool], conexion: ConexionMCP | None = None,
                 reconectar: Reconectar | None = None):
        self._reconectar = reconectar
        self._cargar(tools, conexion)

    def _cargar(self, tools: list[types.Tool], conexion: ConexionMCP | None) -> None:
        self._conexion = conexion
        self._tools = {t.name: t for t in tools}
        # La fuente de verdad es la annotation MCP `readOnlyHint` que publica el servidor en tools/list.
        # Sin annotation clara una tool no entra en NINGUNA lista: ni se lee ni se escribe con ella.
        hint = {n: t.annotations.read_only_hint if t.annotations else None for n, t in self._tools.items()}
        self.tools_lectura = {n for n, h in hint.items() if h is True}
        self.tools_escritura = {n for n, h in hint.items() if h is False}

    def catalogo(self) -> list[dict]:
        """Lo que el LLM necesita saber de cada tool (ver decisor_llm.py): nombre, descripción, si es solo
        lectura y sus parámetros. Las tools sin annotation clara NO aparecen: el LLM ni se entera de ellas."""
        catalogo = []
        for nombre in sorted(self.tools_lectura | self.tools_escritura):
            t = self._tools[nombre]
            catalogo.append({"name": nombre, "description": t.description, "solo_lectura": nombre in self.tools_lectura,
                             "parametros": list(t.input_schema.get("properties", {}))})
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
            conexion = await self._reconectar()
            self._cargar(await conexion.listar_tools(), conexion)
        except Exception as e:
            raise ErrorHerramienta("E-108", f"El token venció y no pude renovarlo ({type(e).__name__}).") from e
        return await self._llamar(nombre, args)

    async def _llamar(self, nombre: str, args: dict) -> dict:
        if nombre not in self._tools:
            raise ErrorHerramienta("E-MCP", f"La herramienta '{nombre}' no existe en el servidor MCP.")
        try:
            resultado = await self._conexion.llamar(nombre, args)
        except Exception as e:  # el servidor MCP no arrancó / no responde: el grafo no debe explotar
            raise ErrorHerramienta("E-MCP", f"No pude hablar con el servidor MCP ({type(e).__name__}).") from e
        texto = "".join(b.text for b in resultado.content if b.type == "text")  # [TextContent(text="<json>")]
        if resultado.is_error:  # isError=true: error de la API traducido por el servidor (no es una excepción)
            raise error_desde_texto(texto)
        try:
            return json.loads(texto)
        except ValueError as e:  # la tool respondió, pero no con JSON: error controlado, no excepción suelta
            raise ErrorHerramienta("E-MCP", "La respuesta del servidor MCP no es JSON legible.") from e


async def cargar_herramientas(conexion: ConexionMCP, reconectar: Reconectar | None = None) -> HerramientasMCP:
    return HerramientasMCP(await conexion.listar_tools(), conexion, reconectar)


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
        async def reconectar() -> ConexionMCP:
            return crear_cliente_mcp(transporte, renovar_token(), url)
    return await cargar_herramientas(crear_cliente_mcp(transporte, token, url), reconectar)
