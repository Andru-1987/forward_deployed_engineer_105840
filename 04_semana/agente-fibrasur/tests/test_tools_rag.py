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


# --- Traza del RAG (UI): `buscar_documentos` devuelve lo mismo de siempre ------------------------
class _Resultado:
    def __init__(self, i):
        self.fragmento_id, self.documento, self.seccion, self.texto = f"f{i}", "d.md", "S", "x" * 700


class _TrazaFalsa:
    resultados = [_Resultado(1), _Resultado(2)]
    rrf = [{"id": "f1"}]


def _rag_falso(monkeypatch, tmp_path):
    from types import SimpleNamespace as NS

    modulos = {
        "config": NS(Secretos=lambda: NS(cohere_api_key=NS(get_secret_value=lambda: "clave"))),
        "recuperacion": NS(buscar=lambda *a, **kw: _TrazaFalsa()),
    }
    monkeypatch.setattr(tools_rag, "RUTA_CHROMA", tmp_path)
    monkeypatch.setattr(tools_rag, "_modulo_rag", lambda nombre: modulos[nombre])
    monkeypatch.setattr(tools_rag, "_recursos", lambda api_key: (None, None))


def test_buscar_documentos_devuelve_los_mismos_fragmentos_acotados(monkeypatch, tmp_path):
    _rag_falso(monkeypatch, tmp_path)
    frags = tools_rag.buscar_documentos("q", "ana.soporte", k=1)
    assert frags == [{"fragmento_id": "f1", "documento": "d.md", "seccion": "S", "texto": "x" * tools_rag.MAX_CARACTERES}]


def test_con_traza_devuelve_los_mismos_fragmentos_y_ademas_la_traza(monkeypatch, tmp_path):
    _rag_falso(monkeypatch, tmp_path)
    frags, traza = tools_rag.buscar_documentos_con_traza("q", "ana.soporte")
    assert frags == tools_rag.buscar_documentos("q", "ana.soporte") and len(frags) == 2
    assert isinstance(traza, _TrazaFalsa) and traza.rrf == [{"id": "f1"}]
