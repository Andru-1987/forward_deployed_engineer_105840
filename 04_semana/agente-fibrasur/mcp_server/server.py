"""Servidor MCP de FibraSur: expone la API legacy como tools tipadas.

    python -m mcp_server.server --transport stdio
    python -m mcp_server.server --transport http --port 8000     # endpoint: http://127.0.0.1:8000/mcp

El servidor NO decide permisos ni flujo: solo traduce. La API valida el token y los scopes;
el agente (LangGraph) decide cuándo llamar y frena antes de escribir.
IMPORTANTE en stdio: stdout es el canal del protocolo. Nunca uses print(); logueá a stderr.
"""
from __future__ import annotations

import argparse
import functools
import json
import logging
import os
from typing import Any, Literal

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations

from .api import ApiError, ClienteApi

logging.getLogger("httpx").setLevel(logging.WARNING)  # menos ruido en la terminal de clase
api = ClienteApi(os.getenv("API_URL", "http://localhost:8080"))

mcp = FastMCP(
    "fibrasur-tickets",
    log_level="WARNING",
    instructions=(
        "Tickets y clientes de FibraSur (sistema legacy). Las herramientas de lectura son libres; "
        "las de escritura modifican datos reales: consultar antes el resource reglas://api."
    ),
)

Prioridad = Literal["baja", "media", "alta", "critica"]
Estado = Literal["abierto", "cerrado"]
LECTURA = ToolAnnotations(readOnlyHint=True)


def token_actual(ctx: Context) -> str:
    """Token OAuth2 del llamador, según el transporte.

    - streamable HTTP: header `Authorization: Bearer ...` de CADA petición (un servidor, muchas identidades).
      Nunca se cae al entorno: si falta el header, falla.
    - stdio: variable de entorno API_TOKEN (un proceso por sesión/usuario).
    """
    peticion = ctx.request_context.request  # None en stdio
    if peticion is not None:
        cabecera = peticion.headers.get("authorization", "")
        if not cabecera.lower().startswith("bearer "):
            raise ToolError("[E-AUTH] Falta el header 'Authorization: Bearer <token>' en la peticion MCP.")
        return cabecera[7:].strip()
    token = os.environ.get("API_TOKEN")
    if not token:
        raise ToolError("[E-AUTH] No hay token: el cliente MCP debe pasar API_TOKEN al lanzar el servidor.")
    return token


def traduce_errores(fn):
    """Convierte ApiError en ToolError: el cliente lo ve como resultado con isError=true."""
    @functools.wraps(fn)
    async def envoltorio(*args: Any, **kwargs: Any):
        try:
            return await fn(*args, **kwargs)
        except ApiError as e:
            raise ToolError(str(e)) from e
    return envoltorio


# --- Lectura -------------------------------------------------------------------
@mcp.tool(annotations=LECTURA)
@traduce_errores
async def consultar_cliente(cod_cliente: int, ctx: Context) -> dict[str, Any]:
    """Datos de un cliente: razon social, plan y nivel de SLA (Oro, Plata o ninguno)."""
    return await api.consultar_cliente(token_actual(ctx), cod_cliente)


@mcp.tool(annotations=LECTURA)
@traduce_errores
async def listar_tickets(ctx: Context, cod_cliente: int | None = None, estado: Estado | None = None) -> dict[str, Any]:
    """Lista tickets de soporte. Filtros opcionales: cod_cliente y estado (abierto o cerrado)."""
    tickets = await api.listar_tickets(token_actual(ctx), cod_cliente, estado)
    return {"total": len(tickets), "tickets": tickets}


@mcp.tool(annotations=LECTURA)
@traduce_errores
async def consultar_ticket(ticket_id: int, ctx: Context) -> dict[str, Any]:
    """Detalle de un ticket, incluida su 'version' (necesaria para actualizarlo)."""
    return await api.consultar_ticket(token_actual(ctx), ticket_id)


# --- Escritura (el agente debe pedir aprobación humana antes de llamarlas) -------
@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False))
@traduce_errores
async def crear_ticket(ctx: Context, cod_cliente: int, asunto: str, descripcion: str = "", prioridad: Prioridad = "media") -> dict[str, Any]:
    """ESCRIBE: crea un ticket abierto. La prioridad 'critica' solo aplica a clientes con SLA Oro o Plata."""
    return await api.crear_ticket(token_actual(ctx), cod_cliente, asunto, descripcion, prioridad)


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True))
@traduce_errores
async def actualizar_ticket(
    ctx: Context, ticket_id: int, version: int, asunto: str | None = None, descripcion: str | None = None,
    prioridad: Prioridad | None = None, estado: Estado | None = None, resolucion: str | None = None,
) -> dict[str, Any]:
    """ESCRIBE: modifica un ticket. 'version' debe ser la version actual (si no, hay conflicto).
    Para cerrarlo (estado='cerrado') se exige una resolucion."""
    return await api.actualizar_ticket(
        token_actual(ctx), ticket_id, version, asunto=asunto, descripcion=descripcion,
        prioridad=prioridad, estado=estado, resolucion=resolucion,
    )


# --- Recurso: las reglas del sistema legacy ---------------------------------------
@mcp.resource("reglas://api", mime_type="application/json")
async def reglas_api() -> str:
    """Reglas de negocio, permisos por rol y codigos de error de la API legacy."""
    # Un resource con parametro ctx se registraria como "template"; get_context() evita eso.
    try:
        return json.dumps(await api.reglas(token_actual(mcp.get_context())), ensure_ascii=False, indent=2)
    except ApiError as e:
        raise ToolError(str(e)) from e


def main() -> None:
    parser = argparse.ArgumentParser(description="Servidor MCP de FibraSur")
    parser.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if args.transport == "http":
        mcp.settings.host, mcp.settings.port = args.host, args.port
        mcp.run(transport="streamable-http")
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
