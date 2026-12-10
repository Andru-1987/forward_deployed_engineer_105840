"""Grafo del agente FibraSur: decidir -> (rag | mcp_leer) -> decidir -> responder, con freno de pasos.

Todavía SIN LLM: decide un router por reglas (decision.py). El RAG y el MCP se inyectan como
funciones, así los tests usan fakes y no gastan Cohere ni necesitan la API.

- T4: rag (documentos de la Semana 3, con ACL por usuario).
- T5: mcp_leer (datos vivos de la API legacy vía MCP, SOLO tools de lectura).

    uv run python -m agente.grafo        # imprime el diagrama Mermaid
"""
import os
from typing import Awaitable, Callable

from langgraph.graph import END, START, StateGraph

from .decision import Decision, decidir_por_reglas
from .estado import EstadoAgente, ultima_pregunta
from .mcp_cliente import ErrorHerramienta

MAX_PASOS = int(os.getenv("AGENTE_MAX_PASOS", "6"))
MAX_FRAGMENTOS = 4      # evidencia acotada: el prompt (en T7) no crece sin control
MAX_CARACTERES = 600
MAX_ITEMS = 10          # de una lista de la API (p. ej. tickets) se guardan como mucho 10
DERIVO = "Lo derivo a una persona."
CAMINOS_CONECTADOS = ("rag", "mcp_leer", "responder", "derivar")  # proponer_escritura llega en T6
# Lista por defecto (tests offline). Con el MCP real la app pasa `mcp.tools_lectura`, que sale de la
# annotation MCP `readOnlyHint` de cada tool (ver mcp_cliente.py): la fuente de verdad es el servidor.
TOOLS_LECTURA = frozenset({"consultar_cliente", "listar_tickets", "consultar_ticket"})

BuscarDocs = Callable[[str, str], list[dict]]
LlamarMcp = Callable[[str, dict], Awaitable[dict]]  # (nombre de la tool, args) -> datos; lanza ErrorHerramienta


def _final(texto: str, nodo: str) -> dict:
    """Todo nodo terminal deja la respuesta en el estado y como mensaje del agente."""
    return {"respuesta": texto, "mensajes": [{"rol": "agente", "contenido": texto}], "historial": [nodo]}


def _acotar(valor):
    """Datos de la API acotados: listas de hasta MAX_ITEMS y textos de hasta MAX_CARACTERES."""
    if isinstance(valor, str):
        return valor[:MAX_CARACTERES]
    if isinstance(valor, list):
        return [_acotar(v) for v in valor[:MAX_ITEMS]]
    if isinstance(valor, dict):
        return {k: _acotar(v) for k, v in valor.items()}
    return valor


def _linea_ticket(t: dict) -> str:
    return (f"Ticket #{t.get('id')} [{t.get('estado')}] prioridad {t.get('prioridad')}: {t.get('asunto')} "
            f"(cliente {t.get('cod_cliente')}, alta {t.get('fecha_alta')}, versión {t.get('version')})")


def _lineas_mcp(item: dict) -> list[str]:
    """Un resultado de la API, legible: tickets en una línea cada uno; el resto como `campo: valor`."""
    datos = item["datos"]
    lineas = [f"- Consulté {item['tool']}:"]
    if isinstance(datos.get("tickets"), list):
        tickets = datos["tickets"]
        total = datos.get("total", len(tickets))
        lineas.append(f"  {total} ticket(s)" + (f", muestro {len(tickets)}" if total > len(tickets) else ""))
        lineas += [f"  - {_linea_ticket(t)}" for t in tickets]
    elif "asunto" in datos:
        lineas.append(f"  - {_linea_ticket(datos)}")
    else:
        lineas += [f"  {campo}: {valor}" for campo, valor in datos.items()]
    return lineas


def construir_grafo(buscar_docs: BuscarDocs, llamar_mcp: LlamarMcp | None = None,
                    decidir: Callable = decidir_por_reglas, max_pasos: int = MAX_PASOS, checkpointer=None,
                    tools_lectura: set[str] | frozenset[str] = TOOLS_LECTURA):
    # Sin cliente MCP inyectado, el camino mcp_leer no está conectado: se deriva (como en T4).
    conectados = CAMINOS_CONECTADOS if llamar_mcp else tuple(c for c in CAMINOS_CONECTADOS if c != "mcp_leer")

    def nodo_decidir(estado: EstadoAgente) -> dict:
        d = Decision.model_validate(decidir(estado))  # LLM o reglas: el contrato se valida igual
        motivo = d.motivo
        if d.camino not in conectados:
            motivo = f"El camino '{d.camino}' todavía no está conectado en esta versión del agente."
        return {"pasos": estado.get("pasos", 0) + 1, "camino": d.camino, "motivo": motivo,
                "accion": d.accion.model_dump() if d.accion else None, "historial": ["decidir"]}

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

    async def nodo_mcp_leer(estado: EstadoAgente) -> dict:
        def derivar(motivo: str) -> dict:
            return {"camino": "derivar", "motivo": motivo, "historial": ["mcp_leer"]}

        accion = estado.get("accion") or {}
        tool = accion.get("tool")
        if not tool:
            return derivar("La decisión no indicó qué herramienta de la API usar.")
        if tool not in tools_lectura:  # defensa en capas: este nodo SOLO lee, aunque el LLM pida otra cosa
            return derivar(f"La herramienta '{tool}' no es de solo lectura: escribir requiere aprobación humana.")
        try:
            datos = await llamar_mcp(tool, accion.get("args", {}))  # el token NO pasa por acá: vive en el cliente MCP
        except ErrorHerramienta as e:  # error de la API ya traducido ("[E-103] ... no reintentar ...")
            return derivar(f"La API respondió con un error al usar {tool}: {e}")
        item = {"fuente": "mcp", "tool": tool, "datos": _acotar(datos)}
        return {"evidencia": (estado.get("evidencia", []) + [item])[-MAX_FRAGMENTOS:], "historial": ["mcp_leer"]}

    def nodo_responder(estado: EstadoAgente) -> dict:
        evidencia = estado.get("evidencia", [])
        if not evidencia:  # sin evidencia no se inventa nada
            return _final(f"No encontré información en la documentación para responder. {DERIVO}", "responder")
        partes = []
        de_la_api = [e for e in evidencia if e.get("fuente") == "mcp"]
        documentos = [e for e in evidencia if e.get("fuente") != "mcp"]
        if de_la_api:
            partes.append("Según la API de FibraSur:\n" + "\n".join(linea for e in de_la_api for linea in _lineas_mcp(e)))
        if documentos:
            lineas = [f"- {f['texto']} [fuente: {f['documento']} #{f['fragmento_id']}]" for f in documentos]
            partes.append("Según la documentación:\n" + "\n".join(lineas))
        return _final("\n\n".join(partes), "responder")

    def nodo_derivar(estado: EstadoAgente) -> dict:
        return _final(f"{estado.get('motivo') or 'No puedo resolver esta consulta.'} {DERIVO}", "derivar")

    def nodo_limite(estado: EstadoAgente) -> dict:
        return _final(f"No pude resolverlo en {max_pasos} pasos. {DERIVO}", "limite")

    def despues_de_decidir(estado: EstadoAgente) -> str:
        camino = estado["camino"]
        if camino in ("responder", "derivar"):
            return camino
        if estado["pasos"] >= max_pasos:  # los bucles rag/mcp_leer -> decidir no pueden ser infinitos
            return "limite"
        return camino if camino in conectados else "derivar"

    def despues_de_buscar(estado: EstadoAgente) -> str:
        """Tras rag o mcp_leer: si algo falló, derivar; si no, volver a decidir."""
        return "derivar" if estado.get("camino") == "derivar" else "decidir"

    g = StateGraph(EstadoAgente)
    g.add_node("decidir", nodo_decidir)
    g.add_node("rag", nodo_rag)
    g.add_node("mcp_leer", nodo_mcp_leer)  # async: el grafo se corre con `await grafo.ainvoke(...)`
    g.add_node("responder", nodo_responder)
    g.add_node("derivar", nodo_derivar)
    g.add_node("limite", nodo_limite)

    g.add_edge(START, "decidir")
    g.add_conditional_edges("decidir", despues_de_decidir, ["rag", "mcp_leer", "responder", "derivar", "limite"])
    g.add_conditional_edges("rag", despues_de_buscar, ["decidir", "derivar"])
    g.add_conditional_edges("mcp_leer", despues_de_buscar, ["decidir", "derivar"])
    for nodo in ("responder", "derivar", "limite"):
        g.add_edge(nodo, END)

    # recursion_limit de LangGraph (25 por defecto) como red de seguridad por encima de max_pasos
    return g.compile(checkpointer=checkpointer).with_config(recursion_limit=2 * max_pasos + 5)


def mermaid(grafo) -> str:
    return grafo.get_graph().draw_mermaid()


if __name__ == "__main__":
    from .tools_rag import buscar_documentos

    print(mermaid(construir_grafo(buscar_documentos)))
