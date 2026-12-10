"""Adaptador al RAG de la Semana 3. Nunca llama a Cohere en los tests."""
import importlib.util

import pytest

from agente import tools_rag


def test_sin_coleccion_da_un_error_claro(monkeypatch, tmp_path):
    monkeypatch.setattr(tools_rag, "RUTA_CHROMA", tmp_path / "no_existe")
    with pytest.raises(RuntimeError, match="rag.ingesta"):
        tools_rag.buscar_documentos("¿Cómo reclamo un corte?", "ana.soporte")


def test_sin_api_key_da_un_error_claro(monkeypatch, tmp_path):
    if importlib.util.find_spec("pydantic_settings") is None:
        pytest.skip("Grupo 'rag' no instalado (uv sync --group rag)")
    monkeypatch.setattr(tools_rag, "RUTA_CHROMA", tmp_path)  # existe, pero no hace falta abrirla
    monkeypatch.setenv("COHERE_API_KEY", "")  # el entorno pisa al .env de la Semana 3
    with pytest.raises(RuntimeError, match="COHERE_API_KEY"):
        tools_rag.buscar_documentos("¿Cómo reclamo un corte?", "ana.soporte")


@pytest.mark.skipif(not tools_rag.RUTA_CHROMA.exists() or importlib.util.find_spec("chromadb") is None,
                    reason="RAG de la Semana 3 sin ingestar o grupo 'rag' sin instalar")
def test_humo_usuario_desconocido_no_busca():
    """El ACL se resuelve ANTES de embeber la consulta: un usuario sin rol no llega a Cohere."""
    try:
        with pytest.raises(PermissionError):
            tools_rag.buscar_documentos("¿Cómo reclamo un corte?", "intruso")
    except RuntimeError as e:  # p.ej. sin COHERE_API_KEY
        pytest.skip(str(e))
