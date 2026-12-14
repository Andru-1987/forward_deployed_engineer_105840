"""Tokens y llamadas de cada respuesta, y totales por usuario, guardados en `datos/uso.jsonl`.

Una línea JSON por respuesta (cuando el agente termina, no mientras espera una aprobación):
    {"fecha", "usuario", "thread_id", "pregunta", "decisor", "rag", "llamadas_llm", "tokens_llm_entrada",
     "tokens_llm_salida", "llamadas_embeddings", "tokens_embeddings", "llamadas_mcp", "tools_mcp", "tokens_totales"}

De dónde salen los números: Groq informa `usage` en cada respuesta (decisor LLM) y Cohere `billed_units`
al embeber la consulta (RAG real). El MCP no usa tokens: se cuentan sus llamadas. Con el decisor por
reglas y el RAG demo, los tokens son 0. El archivo es local y está en .gitignore.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

from agente.config import RAIZ

RUTA_USO = RAIZ / "datos" / "uso.jsonl"


def resumen_turno(eventos) -> dict:
    r = {"llamadas_llm": 0, "tokens_llm_entrada": 0, "tokens_llm_salida": 0,
         "llamadas_embeddings": 0, "tokens_embeddings": 0, "llamadas_mcp": 0, "tools_mcp": {}}
    for e in eventos:
        for d in e.datos.get("detalle", []):
            if d["tipo"] == "tokens" and d["proveedor"] == "groq":
                r["llamadas_llm"] += 1
                r["tokens_llm_entrada"] += d["tokens_entrada"]
                r["tokens_llm_salida"] += d["tokens_salida"]
            elif d["tipo"] == "tokens":
                r["llamadas_embeddings"] += 1
                r["tokens_embeddings"] += d["tokens_entrada"]
            elif d["tipo"] == "mcp":
                r["llamadas_mcp"] += 1
                r["tools_mcp"][d["tool"]] = r["tools_mcp"].get(d["tool"], 0) + 1
    return r


def tokens_totales(r: dict) -> int:
    return r["tokens_llm_entrada"] + r["tokens_llm_salida"] + r["tokens_embeddings"]


def tokens_del_evento(evento) -> int:
    """Tokens consumidos dentro de un paso del grafo (para el título del paso en la línea de tiempo)."""
    return sum(d["tokens_entrada"] + d["tokens_salida"] for d in evento.datos.get("detalle", []) if d["tipo"] == "tokens")


def _llamadas(n: int) -> str:
    return f"{n} llamada" if n == 1 else f"{n} llamadas"


def texto_resumen(r: dict) -> str:
    return (f"{tokens_totales(r)} tokens · LLM: {_llamadas(r['llamadas_llm'])} "
            f"({r['tokens_llm_entrada']} entrada / {r['tokens_llm_salida']} salida) · "
            f"Embeddings: {_llamadas(r['llamadas_embeddings'])} ({r['tokens_embeddings']}) · "
            f"MCP: {_llamadas(r['llamadas_mcp'])}")


def registrar(usuario: str, thread_id: str, pregunta: str, resumen: dict, decisor: str, rag: str,
              ruta: Path | None = None) -> None:
    ruta = Path(ruta or RUTA_USO)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    linea = {"fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"), "usuario": usuario,
             "thread_id": thread_id, "pregunta": pregunta, "decisor": decisor, "rag": rag, **resumen,
             "tokens_totales": tokens_totales(resumen)}
    with open(ruta, "a", encoding="utf-8") as f:
        f.write(json.dumps(linea, ensure_ascii=False) + "\n")


def totales_por_usuario(ruta: Path | None = None) -> dict[str, dict]:
    """usuario -> {respuestas, llamadas_llm, tokens_llm, llamadas_embeddings, tokens_embeddings, llamadas_mcp,
    tokens_totales}. Las líneas que no son JSON válido se ignoran (el archivo es solo un registro)."""
    ruta = Path(ruta or RUTA_USO)
    if not ruta.exists():
        return {}
    totales: dict[str, dict] = {}
    with open(ruta, encoding="utf-8") as f:
        for texto in f:
            try:
                linea = json.loads(texto)
                t = totales.setdefault(linea["usuario"], {"respuestas": 0, "llamadas_llm": 0, "tokens_llm": 0,
                                                          "llamadas_embeddings": 0, "tokens_embeddings": 0,
                                                          "llamadas_mcp": 0, "tokens_totales": 0})
                t["respuestas"] += 1
                t["llamadas_llm"] += linea["llamadas_llm"]
                t["tokens_llm"] += linea["tokens_llm_entrada"] + linea["tokens_llm_salida"]
                t["llamadas_embeddings"] += linea["llamadas_embeddings"]
                t["tokens_embeddings"] += linea["tokens_embeddings"]
                t["llamadas_mcp"] += linea["llamadas_mcp"]
                t["tokens_totales"] += linea["tokens_totales"]
            except (ValueError, KeyError, TypeError):
                continue
    return totales
