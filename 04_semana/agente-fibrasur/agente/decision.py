"""La decisión del agente: un contrato Pydantic con caminos cerrados (`Literal`).

Hoy decide un router por palabras clave (determinístico, sin LLM). En T7 lo reemplaza un LLM
con salida estructurada que devuelve ESTE MISMO `Decision`: si el LLM inventa un camino,
Pydantic lo rechaza antes de que el grafo lo ejecute.
"""
from typing import Literal

from pydantic import BaseModel

from .estado import EstadoAgente, ultima_pregunta

Camino = Literal["rag", "mcp_leer", "proponer_escritura", "responder", "derivar"]


class Decision(BaseModel):
    camino: Camino
    motivo: str = ""


PALABRAS_ESCRITURA = ("crear", "creá", "abrir", "abrí", "actualizar", "actualizá", "cerrar", "cerrá", "modificar", "cambiar")
PALABRAS_LECTURA = ("ticket", "cliente", "estado del", "mis reclamos")


def decidir_por_reglas(estado: EstadoAgente) -> Decision:
    """Router mínimo. El orden importa: primero lo que ya sabemos, después la pregunta."""
    if estado.get("evidencia"):
        return Decision(camino="responder", motivo="Ya hay evidencia documental.")
    if "rag" in estado.get("historial", []):
        return Decision(camino="derivar", motivo="Busqué en los documentos y no encontré nada para tu pregunta.")

    pregunta = ultima_pregunta(estado).lower()
    if not pregunta.strip():
        return Decision(camino="derivar", motivo="No hay pregunta.")
    if any(p in pregunta for p in PALABRAS_ESCRITURA):
        return Decision(camino="proponer_escritura", motivo="La pregunta pide modificar datos de la API.")
    if any(p in pregunta for p in PALABRAS_LECTURA):
        return Decision(camino="mcp_leer", motivo="La pregunta pide datos vivos de la API (tickets/clientes).")
    return Decision(camino="rag", motivo="Pregunta documental: busco en las políticas.")
