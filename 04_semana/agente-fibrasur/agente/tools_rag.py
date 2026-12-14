"""Adaptador al RAG de la Semana 3 (03_semana/rag-tiendasur): se IMPORTA, no se copia.

El agente solo ve `buscar_documentos(consulta, usuario)`. El `usuario` viaja hasta el RAG,
que lo mapea a un rol y filtra con `where` (ACL): el agente nunca ve fragmentos de otro rol.

Requisitos (una sola vez), o simplemente `task rag`:
    uv sync --group rag                                      # en 04_semana/agente-fibrasur
    cd ../../03_semana/rag-tiendasur && uv run python -m rag.ingesta   # crea chroma_db

¿Está listo? (lo mismo que muestra la UI en la barra lateral):
    uv run --group rag python -m agente.tools_rag --verificar        # sale con 0 si está listo
"""
import argparse
import copy
import importlib
import importlib.util
import sys
from dataclasses import dataclass
from functools import cache
from typing import Callable
from pathlib import Path

from .config import RAIZ, cargar_config

RAIZ_RAG = (RAIZ / cargar_config().rag_ruta).resolve()  # config.toml [rag] ruta
RUTA_CHROMA = RAIZ_RAG / "chroma_db"  # ruta ABSOLUTA: la de config.toml es relativa a esa carpeta
MAX_CARACTERES = 600                  # fragmentos acotados, nunca documentos enteros

COMO_INGESTAR = f"Ingestá primero: cd {RAIZ_RAG} && uv run python -m rag.ingesta"
DEPENDENCIAS = ("chromadb", "cohere", "pydantic_settings", "rank_bm25")  # el grupo `rag` de pyproject.toml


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


class _ClienteMedido:
    """Envuelve el cliente de Cohere del embedder de la Semana 3 (sin tocarla): después de cada `embed`
    informa los tokens que facturó Cohere (`meta.billed_units.input_tokens`)."""

    def __init__(self, cliente, al_usar: Callable[[dict], None]):
        self._cliente, self._al_usar = cliente, al_usar

    def embed(self, **kwargs):
        r = self._cliente.embed(**kwargs)
        unidades = getattr(getattr(r, "meta", None), "billed_units", None)
        self._al_usar({"modelo": kwargs.get("model", ""), "tokens_entrada": int(getattr(unidades, "input_tokens", None) or 0)})
        return r


def buscar_documentos_con_traza(consulta: str, usuario: str, k: int = 4,
                                al_usar: Callable[[dict], None] | None = None) -> tuple[list[dict], object]:
    """Lo mismo que `buscar_documentos`, y además la `Traza` del RAG (vectorial, léxica, RRF, filtro por rol).
    `al_usar` (opcional): recibe `{"modelo", "tokens_entrada"}` por cada llamada a Cohere."""
    if not RUTA_CHROMA.exists():
        raise RuntimeError(f"No existe la colección del RAG en {RUTA_CHROMA}. {COMO_INGESTAR}")
    api_key = _modulo_rag("config").Secretos().cohere_api_key.get_secret_value()  # se lee al llamar, no al importar
    if not api_key:
        raise RuntimeError(f"COHERE_API_KEY vacía: el RAG la necesita para embeber la consulta. "
                           f"Configurala en {RAIZ_RAG / '.env'} o en el entorno.")
    col, embedder = _recursos(api_key)
    if al_usar is not None:  # una copia: el embedder cacheado (compartido) queda sin tocar
        embedder = copy.copy(embedder)
        embedder.cliente = _ClienteMedido(embedder.cliente, al_usar)
    traza = _modulo_rag("recuperacion").buscar(consulta, usuario, k, col, embedder, modo="hibrida")  # PermissionError si no hay rol
    fragmentos = [
        {"fragmento_id": r.fragmento_id, "documento": r.documento, "seccion": r.seccion,
         "texto": r.texto[:MAX_CARACTERES]}
        for r in traza.resultados[:k]
    ]
    return fragmentos, traza


def buscar_documentos(consulta: str, usuario: str, k: int = 4) -> list[dict]:
    return buscar_documentos_con_traza(consulta, usuario, k)[0]


# --- ¿El RAG real está listo? Lo usan la UI (barra lateral) y el Taskfile (`task rag`) -----------------
# Solo MIRA: no llama a Cohere (no gasta) ni muestra el valor de ninguna clave.

@dataclass
class Chequeo:
    nombre: str
    ok: bool
    detalle: str


def _contar_fragmentos() -> int:
    col = _modulo_rag("ingesta").abrir_coleccion(str(RUTA_CHROMA), _modulo_rag("config").cfg.coleccion)
    return col.count()


def _hay_clave_cohere() -> bool:
    return bool(_modulo_rag("config").Secretos().cohere_api_key.get_secret_value())  # entorno o .env de la S3


def verificar_rag() -> list[Chequeo]:
    """[dependencias, colección, clave]. Si faltan las dependencias, no se intenta nada más."""
    faltan = [m for m in DEPENDENCIAS if importlib.util.find_spec(m) is None]
    if faltan:
        sin_deps = "requiere las dependencias del RAG"
        return [Chequeo("Dependencias del RAG", False, f"faltan {', '.join(faltan)}: corré `task rag` "
                                                       f"(o uv sync --group rag)"),
                Chequeo("Colección Chroma", False, sin_deps),
                Chequeo("COHERE_API_KEY", False, sin_deps)]
    dependencias = Chequeo("Dependencias del RAG", True, "grupo `rag` instalado")
    if not RUTA_CHROMA.exists():
        coleccion = Chequeo("Colección Chroma", False, f"no existe {RUTA_CHROMA}: corré `task rag`")
    else:
        try:
            n = _contar_fragmentos()
            coleccion = Chequeo("Colección Chroma", n > 0, f"{n} fragmentos" if n else "vacía: corré `task rag`")
        except Exception as e:  # colección borrada, versión de Chroma incompatible, etc.
            coleccion = Chequeo("Colección Chroma", False, f"no se pudo abrir ({type(e).__name__}): corré `task rag`")
    try:
        hay = _hay_clave_cohere()
    except Exception:
        hay = False
    clave = Chequeo("COHERE_API_KEY", hay, "presente" if hay else f"falta COHERE_API_KEY: configurala en {RAIZ_RAG / '.env'} "
                                                                   f"o en el entorno")
    return [dependencias, coleccion, clave]


def rag_listo(chequeos: list[Chequeo] | None = None) -> bool:
    return all(c.ok for c in (chequeos if chequeos is not None else verificar_rag()))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Adaptador al RAG de la Semana 3.")
    p.add_argument("--verificar", action="store_true", help="chequea si el RAG real está listo (sale con 0 o 1)")
    a = p.parse_args(argv)
    if not a.verificar:
        p.print_help()
        return 0
    chequeos = verificar_rag()
    for c in chequeos:
        print(f"{'OK' if c.ok else 'NO'}  {c.nombre}: {c.detalle}")
    return 0 if rag_listo(chequeos) else 1


if __name__ == "__main__":
    sys.exit(main())
