"""Estado del agente: lo único que viaja entre nodos del grafo.

Cada nodo devuelve SOLO las claves que cambia. Las claves con `Annotated[..., operator.add]`
se ACUMULAN (el nodo devuelve una lista y LangGraph la concatena); el resto se REEMPLAZA.
"""
import operator
from typing import Annotated, TypedDict


class EstadoAgente(TypedDict, total=False):
    mensajes: Annotated[list[dict], operator.add]  # [{"rol": "usuario"|"agente", "contenido": str}]
    usuario: str                       # quién pregunta: su rol filtra el RAG (ACL de la Semana 3)
    pasos: int                         # cuántas veces pasamos por "decidir" (freno de bucles)
    pendiente_aprobacion: dict | None  # escritura propuesta esperando a un humano (llega en T6)
    evidencia: list[dict]              # fragmentos [{fragmento_id, documento, seccion, texto}] o datos de la API
                                       # [{"fuente": "mcp", "tool", "datos"}]
    accion: dict | None                # tool MCP decidida: {"tool": ..., "args": {...}} (nunca el token)
    respuesta: str                     # texto final para el usuario
    historial: Annotated[list[str], operator.add]  # traza de nodos visitados
    camino: str                        # última decisión validada (ver decision.py)
    motivo: str                        # por qué se tomó esa decisión (o por qué se deriva)


def estado_inicial(pregunta: str, usuario: str) -> EstadoAgente:
    return {
        "mensajes": [{"rol": "usuario", "contenido": pregunta}],
        "usuario": usuario,
        "pasos": 0,
        "pendiente_aprobacion": None,
        "evidencia": [],
        "accion": None,
        "respuesta": "",
        "historial": [],
        "camino": "",
        "motivo": "",
    }


def ultima_pregunta(estado: EstadoAgente) -> str:
    for m in reversed(estado.get("mensajes", [])):
        if m["rol"] == "usuario":
            return m["contenido"]
    return ""
