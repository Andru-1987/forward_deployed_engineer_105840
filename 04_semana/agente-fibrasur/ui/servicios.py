"""Datos de contexto para la barra lateral: quiénes son los usuarios y qué servicios están disponibles.

Solo MIRA (no arranca nada). Las claves nunca se leen en voz alta: solo se informa si existen o no.
"""
import os
import tomllib

import httpx
from dotenv import dotenv_values

from agente import tools_rag
from agente.config import RAIZ, Config
from agente.usuarios import RUTA_CONFIG


def usuarios_disponibles() -> dict[str, str]:
    """usuario -> rol, de la MISMA tabla `[usuarios]` que usa el RAG de la Semana 3."""
    with open(RUTA_CONFIG, "rb") as f:
        return tomllib.load(f)["usuarios"]


def _hay_clave(nombre: str) -> bool:
    if os.getenv(nombre):
        return True
    return any(dotenv_values(ruta).get(nombre) for ruta in (RAIZ / ".env", tools_rag.RAIZ_RAG / ".env"))


def _api_arriba(api_url: str) -> bool:
    try:  # sin credenciales, /oauth/token responde 400/401: alcanza para saber que la API está viva
        return httpx.post(f"{api_url}/oauth/token", timeout=1).status_code in (400, 401)
    except httpx.HTTPError:
        return False


def _mcp_http_arriba(url: str) -> bool:
    try:
        httpx.get(url, timeout=1)  # cualquier respuesta (aunque sea 4xx) significa que hay alguien escuchando
        return True
    except httpx.HTTPError:
        return False


def estado_servicios(cfg: Config, transporte: str) -> list[tuple[str, bool, str]]:
    """[(nombre, ok, detalle)] para mostrar en la barra lateral."""
    if transporte == "http":
        mcp = ("Servidor MCP (http)", _mcp_http_arriba(cfg.mcp_url), cfg.mcp_url)
    else:
        mcp = ("Servidor MCP (stdio)", True, "lo lanza la UI al conversar")
    return [
        ("API legacy", _api_arriba(cfg.api_url), cfg.api_url),
        mcp,
        ("GROQ_API_KEY", _hay_clave("GROQ_API_KEY"), "decisor con LLM"),
    ]


def estado_rag() -> list[tools_rag.Chequeo]:
    """¿El RAG real de la Semana 3 está listo? (dependencias, colección con fragmentos, COHERE_API_KEY).
    El mismo chequeo que `task rag` y `python -m agente.tools_rag --verificar`."""
    return tools_rag.verificar_rag()
