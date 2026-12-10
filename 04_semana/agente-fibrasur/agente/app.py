"""Capa de la APLICACIÓN: arma el agente de un usuario y lo corre por conversación (thread_id).

Acá vive lo que el LLM nunca ve: el login (token), la renovación del token y la memoria (MemorySaver).

    agente = await nuevo_agente("ana.soporte")                       # stdio; o "http" + url
    r = await iniciar(agente, "conv-1", "Creá un ticket para el cliente 2: Router reinicia solo")
    r["pausado"], r["interrupcion"]          # True, {"tool": "crear_ticket", "args": {...}, "resumen": ...}
    r = await reanudar(agente, "conv-1", "aprobar")                  # o "rechazar"
    print(r["respuesta"])

Por defecto decide el router por reglas. Con un LLM (T7): `await nuevo_agente("ana.soporte", llm=llm_groq())`.
"""
import asyncio
from dataclasses import dataclass, field

from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from .decision import decidir_por_reglas
from .decisor_llm import crear_decisor_llm
from .estado import estado_inicial
from .grafo import MAX_PASOS, construir_grafo
from .login import obtener_token
from .mcp_cliente import HerramientasMCP, herramientas_para
from .usuarios import rol_de


@dataclass
class Agente:
    usuario: str  # quién conversa: define el rol, el token y el filtro del RAG
    grafo: object  # grafo compilado CON checkpointer (sin memoria no se puede pausar y reanudar)
    # Un cerrojo por conversación: dos "aprobar" simultáneos (doble clic) no pueden escribir dos veces.
    _cerrojos: dict = field(default_factory=dict, repr=False)

    def cerrojo(self, thread_id: str) -> asyncio.Lock:
        return self._cerrojos.setdefault(thread_id, asyncio.Lock())


def buscar_docs_por_defecto(consulta: str, usuario: str) -> list[dict]:
    """RAG de la Semana 3 si está configurado; si no, RuntimeError con un mensaje claro (el grafo deriva)."""
    from .tools_rag import buscar_documentos  # import perezoso: sin RAG configurado igual se puede escribir/leer

    return buscar_documentos(consulta, usuario)


def decisor_llm_para(mcp: HerramientasMCP, llm):
    """El decisor con LLM conoce SOLO las tools que publica el servidor MCP (con su readOnlyHint)."""
    return crear_decisor_llm(llm, mcp.catalogo())


def agente_con_mcp(usuario: str, mcp: HerramientasMCP, buscar_docs=None, decidir=None,
                   max_pasos: int = MAX_PASOS) -> Agente:
    """Arma el grafo con un cliente MCP ya conectado. `decidir`: por defecto, el router por reglas."""
    grafo = construir_grafo(buscar_docs or buscar_docs_por_defecto, llamar_mcp=mcp.llamar_tool,
                            decidir=decidir or decidir_por_reglas, max_pasos=max_pasos,
                            checkpointer=MemorySaver(), tools_lectura=mcp.tools_lectura,
                            tools_escritura=mcp.tools_escritura)
    return Agente(usuario=usuario, grafo=grafo)


async def nuevo_agente(usuario: str, transporte: str = "stdio", url: str | None = None, buscar_docs=None,
                       decidir=None, llm=None, max_pasos: int = MAX_PASOS) -> Agente:
    """`decidir` (estado -> Decision) o `llm` (mensajes -> texto). Sin ninguno: router por reglas."""
    rol = rol_de(usuario)  # usuario desconocido -> PermissionError: sin rol no hay agente
    # Si el token vence (E-108), el cliente MCP vuelve a hacer login UNA vez con este callable.
    mcp = await herramientas_para(usuario, transporte, url, renovar_token=lambda: obtener_token(rol))
    if decidir is None and llm is not None:
        decidir = decisor_llm_para(mcp, llm)
    return agente_con_mcp(usuario, mcp, buscar_docs, decidir, max_pasos)


def _config(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}}


async def _resultado(agente: Agente, thread_id: str) -> dict:
    """Foto de la conversación: si quedó en pausa, qué espera aprobación; si no, la respuesta final."""
    foto = await agente.grafo.aget_state(_config(thread_id))
    interrupciones = [i.value for tarea in foto.tasks for i in tarea.interrupts]
    valores = foto.values
    return {
        "pausado": bool(interrupciones),
        "interrupcion": interrupciones[0] if interrupciones else None,
        "respuesta": "" if interrupciones else valores.get("respuesta", ""),
        "historial": valores.get("historial", []),
        "pasos": valores.get("pasos", 0),
    }


async def iniciar(agente: Agente, thread_id: str, consulta: str) -> dict:
    async with agente.cerrojo(thread_id):
        await agente.grafo.ainvoke(estado_inicial(consulta, agente.usuario), _config(thread_id))
        return await _resultado(agente, thread_id)


async def reanudar(agente: Agente, thread_id: str, decision) -> dict:
    """`decision` es lo que contestó el humano: SOLO "aprobar" ejecuta; cualquier otra cosa, no."""
    async with agente.cerrojo(thread_id):  # chequear "¿pausado?" y reanudar es UNA sola operación
        antes = await _resultado(agente, thread_id)
        if not antes["pausado"]:  # thread equivocado o ya resuelto: no hay nada que aprobar
            return dict(antes, respuesta=f"No hay ninguna operación esperando aprobación en la conversación "
                                         f"'{thread_id}'. No se ejecutó nada.")
        await agente.grafo.ainvoke(Command(resume=decision), _config(thread_id))
        return await _resultado(agente, thread_id)
