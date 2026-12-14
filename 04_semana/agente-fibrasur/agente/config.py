"""Configuración del agente: parámetros en `config.toml` (versionado) y las variables de entorno los pisan.

Los secretos (GROQ_API_KEY, COHERE_API_KEY) NO están acá: viven en `.env` (ver `.env.example`).

    cfg = cargar_config()
    cfg.api_url, cfg.max_pasos, cfg.mcp_transporte
"""
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

RAIZ = Path(__file__).resolve().parent.parent  # carpeta agente-fibrasur
RUTA_CONFIG = RAIZ / "config.toml"


@dataclass(frozen=True)
class Config:
    api_url: str = "http://localhost:8080"
    mcp_transporte: str = "stdio"
    mcp_url: str = "http://127.0.0.1:8000/mcp"
    max_pasos: int = 6
    llm_modelo: str = "openai/gpt-oss-120b"
    rag_ruta: str = "../../03_semana/rag-tiendasur"  # relativa a RAIZ


def cargar_config(ruta: Path = RUTA_CONFIG, env: Mapping[str, str] = os.environ) -> Config:
    """Defaults < config.toml < variables de entorno (`API_URL`, `AGENTE_MAX_PASOS`)."""
    toml = {}
    if ruta.exists():
        with open(ruta, "rb") as f:
            toml = tomllib.load(f)
    d = Config()
    return Config(
        api_url=env.get("API_URL") or toml.get("api_url", d.api_url),
        mcp_transporte=toml.get("mcp", {}).get("transporte", d.mcp_transporte),
        mcp_url=toml.get("mcp", {}).get("url", d.mcp_url),
        max_pasos=int(env.get("AGENTE_MAX_PASOS") or toml.get("agente", {}).get("max_pasos", d.max_pasos)),
        llm_modelo=toml.get("llm", {}).get("modelo", d.llm_modelo),
        rag_ruta=toml.get("rag", {}).get("ruta", d.rag_ruta),
    )
