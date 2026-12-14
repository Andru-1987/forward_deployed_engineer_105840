"""Arma una sesión de la UI: el agente de un usuario con todas sus piezas envueltas por la traza.

Es la ÚNICA parte de la UI que conoce las piezas reales (login, MCP, Groq, RAG). Los tests de la UI
reemplazan `crear_sesion` por una versión con fakes: así no hace falta Docker, red ni claves.
"""
from dataclasses import dataclass
from functools import partial

from agente.app import Agente, agente_con_mcp, decisor_llm_para
from agente.config import Config
from agente.llm import llm_groq
from agente.login import obtener_token
from agente.mcp_cliente import HerramientasMCP, herramientas_para
from agente.tools_rag import buscar_documentos_con_traza
from agente.usuarios import rol_de

from .traza import Registro, con_traza_llm, con_traza_mcp, con_traza_rag


@dataclass
class Sesion:
    usuario: str
    agente: Agente
    mcp: HerramientasMCP
    registro: Registro
    thread_id: str
    rag: str  # descripción del RAG en uso (para mostrarla)


def rag_por_defecto(listo: bool) -> str:
    """RAG real solo si está listo (ver `servicios.estado_rag`); si no, el demo, para que la UI igual funcione."""
    return "real" if listo else "demo"


async def crear_sesion(usuario: str, decisor: str, transporte: str, rag: str, cfg: Config,
                       thread_id: str) -> Sesion:
    """`decisor`: "reglas" | "llm". `rag`: "real" (Semana 3: Cohere + Chroma) | "demo" (3 fragmentos fijos)."""
    rol = rol_de(usuario)  # usuario desconocido -> PermissionError
    registro = Registro()
    mcp = await herramientas_para(usuario, transporte, cfg.mcp_url, renovar_token=lambda: obtener_token(rol))
    decidir = None
    if decisor == "llm":  # cada llamada a Groq informa sus tokens al registro (ver ui/uso.py)
        llm = llm_groq(cfg.llm_modelo, al_usar=lambda u: registro.uso("groq", **u))
        decidir = decisor_llm_para(mcp, con_traza_llm(llm, registro))
    if rag == "real":  # cada embed de la consulta en Cohere informa sus tokens al registro
        buscar = partial(buscar_documentos_con_traza, al_usar=lambda u: registro.uso("cohere", **u))
    else:
        from escenarios import rag_demo  # raíz del proyecto: el RAG simulado de la clase

        buscar = rag_demo
    agente = agente_con_mcp(usuario, mcp, buscar_docs=con_traza_rag(buscar, registro), decidir=decidir,
                            max_pasos=cfg.max_pasos, envolver_mcp=lambda llamar: con_traza_mcp(llamar, registro))
    return Sesion(usuario, agente, mcp, registro, thread_id,
                  "RAG real (Cohere + Chroma)" if rag == "real" else "RAG demo (3 fragmentos fijos)")
