"""Piezas falsas del cliente MCP para tests OFFLINE (sin servidor, sin API).

Usan los tipos REALES del SDK `mcp` (Tool, CallToolResult): son exactamente lo que devuelve
tools/list y tools/call. Solo se reemplaza `ConexionMCP` (la que abre sesiones de verdad).
"""
import json

from mcp import types


def tool_mcp(nombre: str, solo_lectura: bool | None = True, descripcion: str = "",
             parametros: tuple[str, ...] = ("cod_cliente",)) -> types.Tool:
    """Una tool tal como llega en tools/list, con su annotation readOnlyHint (None = sin annotation clara)."""
    return types.Tool(name=nombre, description=descripcion,
                      input_schema={"type": "object", "properties": {p: {"type": "integer"} for p in parametros}},
                      annotations=types.ToolAnnotations(read_only_hint=solo_lectura))


def ok(datos) -> types.CallToolResult:
    """Respuesta correcta de tools/call: un bloque de texto con el JSON."""
    return types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps(datos))])


def error_mcp(texto: str) -> types.CallToolResult:
    """Error de la tool: NO es una excepción, es un resultado con isError=true."""
    return types.CallToolResult(content=[types.TextContent(type="text", text=texto)], is_error=True)


class ConexionFalsa:
    """Imita `ConexionMCP`: tools/list fijo y tools/call que devuelve (o lanza), en orden, lo que se le dio."""

    def __init__(self, respuestas=(), tools=None):
        self.tools = tools if tools is not None else [tool_mcp("listar_tickets")]
        self.respuestas = list(respuestas)
        self.llamadas = []

    async def listar_tools(self) -> list[types.Tool]:
        return self.tools

    async def llamar(self, nombre: str, args: dict) -> types.CallToolResult:
        self.llamadas.append((nombre, args))
        r = self.respuestas.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
