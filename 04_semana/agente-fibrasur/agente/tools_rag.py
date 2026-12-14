"""Adaptador al RAG de la Semana 3 (03_semana/rag-tiendasur): se IMPORTA, no se copia.

El agente solo ve `buscar_documentos(consulta, usuario)`. El `usuario` viaja hasta el RAG,
que lo mapea a un rol y filtra con `where` (ACL): el agente nunca ve fragmentos de otro rol.

Requisitos (una sola vez):
    uv sync --group rag                                      # en 04_semana/agente-fibrasur
    cd ../../03_semana/rag-tiendasur && uv run python -m rag.ingesta   # crea chroma_db
"""
import importlib
import sys
from functools import cache
from pathlib import Path

from .config import RAIZ, cargar_config

RAIZ_RAG = (RAIZ / cargar_config().rag_ruta).resolve()  # config.toml [rag] ruta
RUTA_CHROMA = RAIZ_RAG / "chroma_db"  # ruta ABSOLUTA: la de config.toml es relativa a esa carpeta
MAX_CARACTERES = 600                  # fragmentos acotados, nunca documentos enteros

COMO_INGESTAR = f"Ingestá primero: cd {RAIZ_RAG} && uv run python -m rag.ingesta"


def _modulo_rag(nombre: str):
    """sys.path se toca recién acá (perezoso): importar este archivo no arrastra al RAG."""
    if str(RAIZ_RAG) not in sys.path:
        sys.path.insert(0, str(RAIZ_RAG))
    try:
        return importlib.import_module(f"rag.{nombre}")
    except ImportError as e:
        raise RuntimeError(f"Faltan dependencias del RAG ({e.name}). Corré: uv sync --group rag") from e


@cache
def _recursos(api_key: str):
    """Colección y embedder se abren una vez por proceso (no en cada pregunta)."""
    col = _modulo_rag("ingesta").abrir_coleccion(str(RUTA_CHROMA), _modulo_rag("config").cfg.coleccion)
    return col, _modulo_rag("embeddings").CohereEmbedder(api_key=api_key)


def buscar_documentos_con_traza(consulta: str, usuario: str, k: int = 4) -> tuple[list[dict], object]:
    """Lo mismo que `buscar_documentos`, y además la `Traza` del RAG (vectorial, léxica, RRF, filtro por rol)."""
    if not RUTA_CHROMA.exists():
        raise RuntimeError(f"No existe la colección del RAG en {RUTA_CHROMA}. {COMO_INGESTAR}")
    api_key = _modulo_rag("config").Secretos().cohere_api_key.get_secret_value()  # se lee al llamar, no al importar
    if not api_key:
        raise RuntimeError(f"COHERE_API_KEY vacía: el RAG la necesita para embeber la consulta. "
                           f"Configurala en {RAIZ_RAG / '.env'} o en el entorno.")
    col, embedder = _recursos(api_key)
    traza = _modulo_rag("recuperacion").buscar(consulta, usuario, k, col, embedder, modo="hibrida")  # PermissionError si no hay rol
    fragmentos = [
        {"fragmento_id": r.fragmento_id, "documento": r.documento, "seccion": r.seccion,
         "texto": r.texto[:MAX_CARACTERES]}
        for r in traza.resultados[:k]
    ]
    return fragmentos, traza


def buscar_documentos(consulta: str, usuario: str, k: int = 4) -> list[dict]:
    return buscar_documentos_con_traza(consulta, usuario, k)[0]
