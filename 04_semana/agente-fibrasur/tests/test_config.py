"""Configuración: config.toml (parámetros, versionado) + variables de entorno que lo pisan. Sin red, sin .env."""
import importlib

import pytest

from agente import grafo, login, tools_rag
from agente.config import RUTA_CONFIG, Config, cargar_config


def _toml(tmp_path, texto: str):
    ruta = tmp_path / "config.toml"
    ruta.write_text(texto, encoding="utf-8")
    return ruta


def test_config_toml_del_repo_trae_los_valores_documentados():
    cfg = cargar_config(RUTA_CONFIG, env={})
    assert cfg == Config(api_url="http://localhost:8080", mcp_transporte="stdio", mcp_url="http://127.0.0.1:8000/mcp",
                         max_pasos=6, llm_modelo="openai/gpt-oss-120b", rag_ruta="../../03_semana/rag-tiendasur")


def test_toml_cambia_los_valores(tmp_path):
    ruta = _toml(tmp_path, 'api_url = "http://api:9000"\n[mcp]\ntransporte = "http"\nurl = "http://x/mcp"\n'
                           '[agente]\nmax_pasos = 3\n[llm]\nmodelo = "otro/modelo"\n[rag]\nruta = "../rag"\n')
    cfg = cargar_config(ruta, env={})
    assert (cfg.api_url, cfg.mcp_transporte, cfg.mcp_url) == ("http://api:9000", "http", "http://x/mcp")
    assert (cfg.max_pasos, cfg.llm_modelo, cfg.rag_ruta) == (3, "otro/modelo", "../rag")


def test_las_variables_de_entorno_pisan_al_toml(tmp_path):
    ruta = _toml(tmp_path, 'api_url = "http://api:9000"\n[agente]\nmax_pasos = 3\n')
    cfg = cargar_config(ruta, env={"API_URL": "http://otra:1", "AGENTE_MAX_PASOS": "9"})
    assert cfg.api_url == "http://otra:1" and cfg.max_pasos == 9


def test_sin_archivo_o_con_claves_faltantes_valen_los_defaults(tmp_path):
    assert cargar_config(tmp_path / "no_existe.toml", env={}) == Config()
    assert cargar_config(_toml(tmp_path, "[agente]\n"), env={}) == Config()


# --- Lo que ya existía sigue igual (login, grafo, RAG) -----------------------------------
def test_login_api_url_por_defecto_no_cambia(monkeypatch):
    monkeypatch.delenv("API_URL", raising=False)
    assert importlib.reload(login).API_URL == "http://localhost:8080"


def test_grafo_max_pasos_por_defecto_y_por_entorno(monkeypatch):
    monkeypatch.delenv("AGENTE_MAX_PASOS", raising=False)
    assert importlib.reload(grafo).MAX_PASOS == 6
    monkeypatch.setenv("AGENTE_MAX_PASOS", "4")
    assert importlib.reload(grafo).MAX_PASOS == 4
    monkeypatch.delenv("AGENTE_MAX_PASOS")
    importlib.reload(grafo)


def test_ruta_del_rag_sigue_siendo_la_carpeta_de_la_semana_3():
    assert tools_rag.RAIZ_RAG.name == "rag-tiendasur" and tools_rag.RAIZ_RAG.parent.name == "03_semana"
    assert tools_rag.RUTA_CHROMA == tools_rag.RAIZ_RAG / "chroma_db"
