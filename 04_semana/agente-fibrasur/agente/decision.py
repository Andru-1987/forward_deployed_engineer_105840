"""La decisión del agente: un contrato Pydantic con caminos cerrados (`Literal`).

Hoy decide un router por palabras clave y regex (determinístico, sin LLM). En T7 lo reemplaza un LLM
con salida estructurada que devuelve ESTE MISMO `Decision`: si el LLM inventa un camino,
Pydantic lo rechaza antes de que el grafo lo ejecute.

Para `mcp_leer` la decisión trae también la `accion` (qué tool y con qué argumentos): el nodo
del grafo solo la ejecuta (y se niega si la tool no es de lectura).
"""
import re
from typing import Literal

from pydantic import BaseModel

from .estado import EstadoAgente, ultima_pregunta

Camino = Literal["rag", "mcp_leer", "proponer_escritura", "responder", "derivar"]


class Accion(BaseModel):
    tool: str        # nombre de la tool MCP, p. ej. "listar_tickets"
    args: dict = {}  # argumentos tal como los espera la tool


class Decision(BaseModel):
    camino: Camino
    motivo: str = ""
    accion: Accion | None = None  # solo para caminos que llaman al MCP


PALABRAS_ESCRITURA = ("crear", "creá", "abrir", "abrí", "actualizar", "actualizá", "cerrar", "cerrá", "modificar", "cambiar")
PALABRAS_LECTURA = ("ticket", "cliente", "estado del", "mis reclamos")

# Lectura: (regex, tool, nombre del argumento). El orden importa: lo más específico primero.
REGLAS_LECTURA = (
    (re.compile(r"\bticket\s*(?:#|n[°º]|nro\.?|número)?\s*(\d+)"), "consultar_ticket", "ticket_id"),  # "ticket 1"
    (re.compile(r"\btickets\b.*\bcliente\s*#?(\d+)"), "listar_tickets", "cod_cliente"),  # "tickets del cliente 2"
    (re.compile(r"\bcliente\s*#?(\d+)"), "consultar_cliente", "cod_cliente"),  # "cliente 2"
)


def accion_de_lectura(pregunta: str) -> Accion | None:
    for patron, tool, argumento in REGLAS_LECTURA:
        m = patron.search(pregunta)
        if m:
            return Accion(tool=tool, args={argumento: int(m.group(1))})
    return None


def decidir_por_reglas(estado: EstadoAgente) -> Decision:
    """Router mínimo. El orden importa: primero lo que ya sabemos, después la pregunta."""
    if estado.get("evidencia"):
        return Decision(camino="responder", motivo="Ya hay evidencia (documentos o datos de la API).")
    if "rag" in estado.get("historial", []):
        return Decision(camino="derivar", motivo="Busqué en los documentos y no encontré nada para tu pregunta.")

    pregunta = ultima_pregunta(estado).lower()
    if not pregunta.strip():
        return Decision(camino="derivar", motivo="No hay pregunta.")
    if any(p in pregunta for p in PALABRAS_ESCRITURA):
        return Decision(camino="proponer_escritura", motivo="La pregunta pide modificar datos de la API.")
    if any(p in pregunta for p in PALABRAS_LECTURA):
        accion = accion_de_lectura(pregunta)
        if accion is None:  # sin número no hay a quién consultar: no adivinamos
            return Decision(camino="derivar", motivo="Para consultar la API necesito el número de ticket o de cliente.")
        return Decision(camino="mcp_leer", motivo=f"La pregunta pide datos vivos de la API: uso {accion.tool}.",
                        accion=accion)
    return Decision(camino="rag", motivo="Pregunta documental: busco en las políticas.")
