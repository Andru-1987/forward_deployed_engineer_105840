"""La decisión del agente: un contrato Pydantic con caminos cerrados (`Literal`).

Hoy decide un router por palabras clave y regex (determinístico, sin LLM). En T7 lo reemplaza un LLM
con salida estructurada que devuelve ESTE MISMO `Decision`: si el LLM inventa un camino,
Pydantic lo rechaza antes de que el grafo lo ejecute.

Para `mcp_leer` y `proponer_escritura` la decisión trae también la `accion` (qué tool y con qué
argumentos). Decidir NO es ejecutar: una escritura propuesta siempre pasa por la aprobación humana.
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


# Escritura. Se busca en la pregunta ORIGINAL (no en minúsculas) para respetar el asunto tal cual.
# "Creá un ticket para el cliente 2 [con prioridad alta]: Router reinicia solo"
CREAR_TICKET = re.compile(
    r"\b(?:cre[aá]r?|abr[ií]r?|abre)\s+un\s+ticket\s+(?:para|al)\s+(?:el\s+)?cliente\s*#?(\d+)"
    r"(?:\s+(?:con\s+)?prioridad\s+(baja|media|alta|cr[ií]tica))?\s*:\s*(.+)", re.IGNORECASE | re.DOTALL)
# "Cerrá el ticket 5 con resolución Se cambió el router"
CERRAR_TICKET = re.compile(
    r"\bcerr(?:ar|á|a)\s+(?:el\s+)?ticket\s*#?(\d+)\s+con\s+(?:la\s+)?resoluci[oó]n\s*:?\s*(.+)",
    re.IGNORECASE | re.DOTALL)
COMO_PEDIR_ESCRITURA = ("Para modificar datos escribí, por ejemplo: 'Creá un ticket para el cliente 2: <asunto>' "
                        "o 'Cerrá el ticket 5 con resolución <texto>'.")


def ticket_leido(estado: EstadoAgente, ticket_id: int) -> dict | None:
    """El ticket tal como lo devolvió `consultar_ticket` (si ya se leyó en esta conversación)."""
    for e in reversed(estado.get("evidencia", [])):
        if e.get("tool") == "consultar_ticket" and e.get("datos", {}).get("id") == ticket_id:
            return e["datos"]
    return None


def decidir_escritura(pregunta: str, estado: EstadoAgente) -> Decision:
    m = CREAR_TICKET.search(pregunta)
    if m:
        prioridad = (m.group(2) or "media").lower().replace("í", "i")
        accion = Accion(tool="crear_ticket", args={"cod_cliente": int(m.group(1)), "asunto": m.group(3).strip(),
                                                   "prioridad": prioridad})
        return Decision(camino="proponer_escritura", motivo="Propongo crear un ticket.", accion=accion)

    m = CERRAR_TICKET.search(pregunta)
    if m:
        ticket_id, resolucion = int(m.group(1)), m.group(2).strip()
        ticket = ticket_leido(estado, ticket_id)
        ya_leyo = any(e.get("tool") == "consultar_ticket" for e in estado.get("evidencia", []))
        if ticket is None and not ya_leyo:
            # Para actualizar hace falta la versión ACTUAL: primero se lee el ticket (bucle de dos pasos).
            return Decision(camino="mcp_leer", motivo="Antes de cerrar el ticket leo su versión actual.",
                            accion=Accion(tool="consultar_ticket", args={"ticket_id": ticket_id}))
        if ticket is None or not isinstance(ticket.get("version"), int):  # nunca se inventa una versión
            return Decision(camino="derivar", motivo=f"No pude leer la versión actual del ticket {ticket_id}.")
        accion = Accion(tool="actualizar_ticket", args={"ticket_id": ticket_id, "version": ticket["version"],
                                                        "estado": "cerrado", "resolucion": resolucion})
        return Decision(camino="proponer_escritura", motivo="Propongo cerrar el ticket.", accion=accion)

    return Decision(camino="derivar", motivo=f"No entendí qué modificar. {COMO_PEDIR_ESCRITURA}")


def decidir_por_reglas(estado: EstadoAgente) -> Decision:
    """Router mínimo. El orden importa: primero lo que ya sabemos, después la pregunta."""
    if any(e.get("escritura") for e in estado.get("evidencia", [])):
        return Decision(camino="responder", motivo="La escritura aprobada ya se ejecutó: informo el resultado.")
    pregunta_original = ultima_pregunta(estado)
    if any(p in pregunta_original.lower() for p in PALABRAS_ESCRITURA):
        return decidir_escritura(pregunta_original, estado)  # antes que "hay evidencia": leer puede ser el paso 1
    if estado.get("evidencia"):
        return Decision(camino="responder", motivo="Ya hay evidencia (documentos o datos de la API).")
    if "rag" in estado.get("historial", []):
        return Decision(camino="derivar", motivo="Busqué en los documentos y no encontré nada para tu pregunta.")

    pregunta = pregunta_original.lower()
    if not pregunta.strip():
        return Decision(camino="derivar", motivo="No hay pregunta.")
    if any(p in pregunta for p in PALABRAS_LECTURA):
        accion = accion_de_lectura(pregunta)
        if accion is None:  # sin número no hay a quién consultar: no adivinamos
            return Decision(camino="derivar", motivo="Para consultar la API necesito el número de ticket o de cliente.")
        return Decision(camino="mcp_leer", motivo=f"La pregunta pide datos vivos de la API: uso {accion.tool}.",
                        accion=accion)
    return Decision(camino="rag", motivo="Pregunta documental: busco en las políticas.")
