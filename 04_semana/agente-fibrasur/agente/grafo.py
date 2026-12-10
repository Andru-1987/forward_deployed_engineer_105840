"""Grafo mínimo del agente FibraSur (T4): decidir -> rag -> decidir -> responder, con freno de pasos.

Todavía SIN LLM y SIN MCP: decide un router por reglas (decision.py) y el RAG se inyecta
como función, así los tests usan uno falso y no gastan Cohere.

    uv run python -m agente.grafo        # imprime el diagrama Mermaid
"""
import os
from typing import Callable

from langgraph.graph import END, START, StateGraph

from .decision import Decision, decidir_por_reglas
from .estado import EstadoAgente, ultima_pregunta

MAX_PASOS = int(os.getenv("AGENTE_MAX_PASOS", "6"))
MAX_FRAGMENTOS = 4      # evidencia acotada: el prompt (en T7) no crece sin control
MAX_CARACTERES = 600
DERIVO = "Lo derivo a una persona."
CAMINOS_CONECTADOS = ("rag", "responder", "derivar")  # mcp_leer y proponer_escritura llegan con MCP

BuscarDocs = Callable[[str, str], list[dict]]


def _final(texto: str, nodo: str) -> dict:
    """Todo nodo terminal deja la respuesta en el estado y como mensaje del agente."""
    return {"respuesta": texto, "mensajes": [{"rol": "agente", "contenido": texto}], "historial": [nodo]}


def construir_grafo(buscar_docs: BuscarDocs, decidir: Callable = decidir_por_reglas,
                    max_pasos: int = MAX_PASOS, checkpointer=None):

    def nodo_decidir(estado: EstadoAgente) -> dict:
        d = Decision.model_validate(decidir(estado))  # LLM o reglas: el contrato se valida igual
        motivo = d.motivo
        if d.camino not in CAMINOS_CONECTADOS:
            motivo = f"El camino '{d.camino}' todavía no está conectado en esta versión del agente."
        return {"pasos": estado.get("pasos", 0) + 1, "camino": d.camino, "motivo": motivo, "historial": ["decidir"]}

    def nodo_rag(estado: EstadoAgente) -> dict:
        try:
            fragmentos = buscar_docs(ultima_pregunta(estado), estado["usuario"])  # el usuario viaja: ACL
        except (PermissionError, RuntimeError) as e:  # sin rol o RAG sin configurar: derivar, no explotar
            return {"evidencia": [], "camino": "derivar", "motivo": f"No pude consultar los documentos ({e}).",
                    "historial": ["rag"]}
        evidencia = [{"fragmento_id": f["fragmento_id"], "documento": f["documento"],
                      "seccion": f.get("seccion", ""), "texto": f["texto"][:MAX_CARACTERES]}
                     for f in fragmentos[:MAX_FRAGMENTOS]]
        return {"evidencia": evidencia, "historial": ["rag"]}

    def nodo_responder(estado: EstadoAgente) -> dict:
        evidencia = estado.get("evidencia", [])
        if not evidencia:  # sin evidencia no se inventa nada
            return _final(f"No encontré información en la documentación para responder. {DERIVO}", "responder")
        lineas = [f"- {f['texto']} [fuente: {f['documento']} #{f['fragmento_id']}]" for f in evidencia]
        return _final("Según la documentación:\n" + "\n".join(lineas), "responder")

    def nodo_derivar(estado: EstadoAgente) -> dict:
        return _final(f"{estado.get('motivo') or 'No puedo resolver esta consulta.'} {DERIVO}", "derivar")

    def nodo_limite(estado: EstadoAgente) -> dict:
        return _final(f"No pude resolverlo en {max_pasos} pasos. {DERIVO}", "limite")

    def despues_de_decidir(estado: EstadoAgente) -> str:
        camino = estado["camino"]
        if camino in ("responder", "derivar"):
            return camino
        if estado["pasos"] >= max_pasos:  # el bucle rag -> decidir no puede ser infinito
            return "limite"
        return camino if camino in CAMINOS_CONECTADOS else "derivar"

    def despues_de_rag(estado: EstadoAgente) -> str:
        return "derivar" if estado.get("camino") == "derivar" else "decidir"

    g = StateGraph(EstadoAgente)
    g.add_node("decidir", nodo_decidir)
    g.add_node("rag", nodo_rag)
    g.add_node("responder", nodo_responder)
    g.add_node("derivar", nodo_derivar)
    g.add_node("limite", nodo_limite)

    g.add_edge(START, "decidir")
    g.add_conditional_edges("decidir", despues_de_decidir, ["rag", "responder", "derivar", "limite"])
    g.add_conditional_edges("rag", despues_de_rag, ["decidir", "derivar"])
    for nodo in ("responder", "derivar", "limite"):
        g.add_edge(nodo, END)

    # recursion_limit de LangGraph (25 por defecto) como red de seguridad por encima de max_pasos
    return g.compile(checkpointer=checkpointer).with_config(recursion_limit=2 * max_pasos + 5)


def mermaid(grafo) -> str:
    return grafo.get_graph().draw_mermaid()


if __name__ == "__main__":
    from .tools_rag import buscar_documentos

    print(mermaid(construir_grafo(buscar_documentos)))
