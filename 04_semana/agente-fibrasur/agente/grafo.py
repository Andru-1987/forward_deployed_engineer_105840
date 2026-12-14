"""Grafo del agente FibraSur: decidir -> (rag | mcp_leer | pedir_aprobacion) -> ... -> responder, con freno de pasos.

Todavía SIN LLM: decide un router por reglas (decision.py). El RAG y el MCP se inyectan como
funciones, así los tests usan fakes y no gastan Cohere ni necesitan la API.

- T4: rag (documentos de la Semana 3, con ACL por usuario).
- T5: mcp_leer (datos vivos de la API legacy vía MCP, SOLO tools de lectura).
- T6: escritura con humano en el medio: pedir_aprobacion (`interrupt`) -> mcp_escribir. Necesita un
  checkpointer (MemorySaver) y correr con `config={"configurable": {"thread_id": ...}}` (ver app.py).

    uv run python -m agente.grafo        # imprime el diagrama Mermaid
"""
from typing import Awaitable, Callable

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .config import cargar_config
from .decision import Decision, decidir_por_reglas
from .estado import EstadoAgente, ultima_pregunta
from .mcp_cliente import ErrorHerramienta

MAX_PASOS = cargar_config().max_pasos  # config.toml; la variable AGENTE_MAX_PASOS lo pisa
MAX_FRAGMENTOS = 4      # fragmentos que aporta UNA búsqueda en el RAG
MAX_EVIDENCIA = 8       # evidencia total acumulada (RAG + API): el prompt (en T7) no crece sin control
MAX_CARACTERES = 600
MAX_ITEMS = 10          # de una lista de la API (p. ej. tickets) se guardan como mucho 10
DERIVO = "Lo derivo a una persona."
CAMINOS_CONECTADOS = ("rag", "mcp_leer", "proponer_escritura", "responder", "derivar")
CAMINOS_MCP = ("mcp_leer", "proponer_escritura")  # sin cliente MCP no están conectados
APROBAR = "aprobar"     # la ÚNICA respuesta humana que habilita una escritura (comparación exacta)
# Listas por defecto (tests offline). Con el MCP real la app pasa `mcp.tools_lectura` y `mcp.tools_escritura`,
# que salen de la annotation MCP `readOnlyHint` de cada tool (ver mcp_cliente.py): la fuente de verdad es el servidor.
TOOLS_LECTURA = frozenset({"consultar_cliente", "listar_tickets", "consultar_ticket"})
TOOLS_ESCRITURA = frozenset({"crear_ticket", "actualizar_ticket"})
# Qué hacer ante cada error de la API (el detalle exacto lo agrega el servidor MCP).
QUE_HACER = {
    "E-103": "Tu rol no tiene permiso para esta operación: no lo reintentes.",
    "E-104": "La API aplicó una regla de negocio: hay que corregir los datos (ver el detalle).",
    "E-105": "El ticket cambió mientras tanto: volvé a consultar el ticket y pedí la operación de nuevo "
             "con la versión actual.",
    "E-108": "El token venció y no se pudo renovar: hay que volver a iniciar sesión.",
}

BuscarDocs = Callable[[str, str], list[dict]]
LlamarMcp = Callable[[str, dict], Awaitable[dict]]  # (nombre de la tool, args) -> datos; lanza ErrorHerramienta


RESULTADO_INCIERTO = ("E-MCP", "E-NET")  # no sabemos si la API llegó a escribir antes del fallo


def _mensaje_incierto(tool: str) -> str:
    return (f"No pude confirmar si {tool} se ejecutó. Verificá en el sistema (por ejemplo listando los "
            f"tickets) antes de repetir la operación, para no duplicarla.")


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


def _explicar_error(tool: str, e: ErrorHerramienta) -> str:
    return f"La API respondió con un error al usar {tool}: {e} {QUE_HACER.get(e.codigo, '')}".strip()


def resumen_de(tool: str, args: dict) -> str:
    """Lo que lee el humano antes de aprobar: en castellano, con los datos que se van a mandar."""
    if tool == "crear_ticket":
        return (f"Crear un ticket para el cliente {args.get('cod_cliente')} con prioridad "
                f"{args.get('prioridad', 'media')}: '{args.get('asunto')}'.")
    if tool == "actualizar_ticket" and args.get("estado") == "cerrado":
        return (f"Cerrar el ticket {args.get('ticket_id')} (versión {args.get('version')}) "
                f"con resolución: '{args.get('resolucion')}'.")
    if tool == "actualizar_ticket":
        cambios = ", ".join(f"{k}={v!r}" for k, v in args.items() if k not in ("ticket_id", "version"))
        return f"Modificar el ticket {args.get('ticket_id')} (versión {args.get('version')}): {cambios}."
    return f"Ejecutar {tool} con {args}."


def _lineas_mcp(item: dict) -> list[str]:
    """Un resultado de la API, legible: tickets en una línea cada uno; el resto como `campo: valor`."""
    datos = item["datos"]
    verbo = "Ejecuté (con aprobación humana)" if item.get("escritura") else "Consulté"
    lineas = [f"- {verbo} {item['tool']}:"]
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
                    tools_lectura: set[str] | frozenset[str] = TOOLS_LECTURA,
                    tools_escritura: set[str] | frozenset[str] = TOOLS_ESCRITURA):
    # Sin cliente MCP inyectado, los caminos al MCP no están conectados: se deriva (como en T4).
    conectados = CAMINOS_CONECTADOS if llamar_mcp else tuple(c for c in CAMINOS_CONECTADOS if c not in CAMINOS_MCP)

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
        nuevos = [{"fragmento_id": f["fragmento_id"], "documento": f["documento"],
                   "seccion": f.get("seccion", ""), "texto": f["texto"][:MAX_CARACTERES]}
                  for f in fragmentos[:MAX_FRAGMENTOS]]
        # Se SUMA a lo que ya había (p. ej. datos de la API), conservando solo lo último.
        return {"evidencia": (estado.get("evidencia", []) + nuevos)[-MAX_EVIDENCIA:], "historial": ["rag"]}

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
            return derivar(_explicar_error(tool, e))
        item = {"fuente": "mcp", "tool": tool, "datos": _acotar(datos)}
        return {"evidencia": (estado.get("evidencia", []) + [item])[-MAX_EVIDENCIA:], "historial": ["mcp_leer"]}

    def nodo_pedir_aprobacion(estado: EstadoAgente) -> dict:
        """Pausa el grafo y espera a un humano. OJO: al reanudar, este nodo se vuelve a correr DESDE EL
        PRINCIPIO (y `interrupt` devuelve la respuesta humana). Por eso antes del `interrupt` no hay efectos."""
        accion = estado.get("accion") or {}
        tool, args = accion.get("tool"), accion.get("args", {})
        if tool not in tools_escritura:  # no se pide aprobación para algo que no es una escritura conocida
            return {"pendiente_aprobacion": None, "camino": "derivar", "historial": ["pedir_aprobacion"],
                    "motivo": f"La herramienta '{tool}' no es una escritura conocida: no la propongo."}
        propuesta = {"tool": tool, "args": args, "resumen": resumen_de(tool, args), "usuario": estado["usuario"]}
        decision_humana = interrupt(propuesta)  # <- acá se pausa; al reanudar devuelve "aprobar", "rechazar"...
        if decision_humana == APROBAR:
            return {"pendiente_aprobacion": {**propuesta, "aprobada": True}, "camino": "aprobada",
                    "historial": ["pedir_aprobacion"]}
        texto = (f"NO se ejecutó {tool}: la operación no fue aprobada, así que no se modificó nada. "
                 f"({propuesta['resumen']})")
        return {**_final(texto, "pedir_aprobacion"), "pendiente_aprobacion": None, "camino": "rechazada"}

    async def nodo_mcp_escribir(estado: EstadoAgente) -> dict:
        """El ÚNICO nodo que escribe. No confía en la topología del grafo: vuelve a chequear todo."""
        def derivar(motivo: str) -> dict:
            return {"pendiente_aprobacion": None, "camino": "derivar", "motivo": motivo, "historial": ["mcp_escribir"]}

        pendiente = estado.get("pendiente_aprobacion") or {}
        if pendiente.get("aprobada") is not True:  # `is True`: un "true" o un 1 no alcanzan
            return derivar("No hay una escritura aprobada por una persona: no ejecuto nada.")
        tool = pendiente.get("tool")
        if tool not in tools_escritura:
            return derivar(f"La herramienta '{tool}' no es una escritura conocida: no la ejecuto.")
        try:
            datos = await llamar_mcp(tool, pendiente.get("args", {}))  # exactamente lo que se aprobó
        except ErrorHerramienta as e:  # sin reintentos a ciegas (el E-108 ya lo resolvió el cliente MCP)
            if e.codigo in RESULTADO_INCIERTO:  # caída o respuesta ilegible: quizá la escritura SÍ ocurrió
                return derivar(_mensaje_incierto(tool))
            return derivar(f"NO se completó {tool}. " + _explicar_error(tool, e))
        except Exception:  # cualquier fallo inesperado: la aprobación se consume igual (no queda reutilizable)
            return derivar(_mensaje_incierto(tool))
        item = {"fuente": "mcp", "tool": tool, "datos": _acotar(datos), "escritura": True}
        return {"evidencia": (estado.get("evidencia", []) + [item])[-MAX_EVIDENCIA:],
                "pendiente_aprobacion": None,  # la aprobación se consume: no sirve para una segunda escritura
                "historial": ["mcp_escribir"]}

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
        if estado["pasos"] >= max_pasos:  # los bucles rag/mcp_leer/escritura -> decidir no pueden ser infinitos
            return "limite"
        if camino not in conectados:
            return "derivar"
        return "pedir_aprobacion" if camino == "proponer_escritura" else camino

    def despues_de_buscar(estado: EstadoAgente) -> str:
        """Tras rag, mcp_leer o mcp_escribir: si algo falló, derivar; si no, volver a decidir."""
        return "derivar" if estado.get("camino") == "derivar" else "decidir"

    def despues_de_aprobar(estado: EstadoAgente) -> str:
        """Solo "aprobada" lleva a escribir; rechazada ya dejó su respuesta y termina."""
        return {"aprobada": "mcp_escribir", "derivar": "derivar"}.get(estado.get("camino"), END)

    g = StateGraph(EstadoAgente)
    g.add_node("decidir", nodo_decidir)
    g.add_node("rag", nodo_rag)
    g.add_node("mcp_leer", nodo_mcp_leer)  # async: el grafo se corre con `await grafo.ainvoke(...)`
    g.add_node("pedir_aprobacion", nodo_pedir_aprobacion)
    g.add_node("mcp_escribir", nodo_mcp_escribir)
    g.add_node("responder", nodo_responder)
    g.add_node("derivar", nodo_derivar)
    g.add_node("limite", nodo_limite)

    g.add_edge(START, "decidir")
    g.add_conditional_edges("decidir", despues_de_decidir,
                            ["rag", "mcp_leer", "pedir_aprobacion", "responder", "derivar", "limite"])
    g.add_conditional_edges("rag", despues_de_buscar, ["decidir", "derivar"])
    g.add_conditional_edges("mcp_leer", despues_de_buscar, ["decidir", "derivar"])
    g.add_conditional_edges("pedir_aprobacion", despues_de_aprobar, ["mcp_escribir", "derivar", END])
    g.add_conditional_edges("mcp_escribir", despues_de_buscar, ["decidir", "derivar"])
    for nodo in ("responder", "derivar", "limite"):
        g.add_edge(nodo, END)

    # recursion_limit de LangGraph (25 por defecto) como red de seguridad por encima de max_pasos
    return g.compile(checkpointer=checkpointer).with_config(recursion_limit=2 * max_pasos + 5)


def mermaid(grafo) -> str:
    return grafo.get_graph().draw_mermaid()


if __name__ == "__main__":
    from .tools_rag import buscar_documentos

    print(mermaid(construir_grafo(buscar_documentos)))
