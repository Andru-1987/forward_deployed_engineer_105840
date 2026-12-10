"""El LLM real (Groq) NO se llama en los tests: solo se prueba lo que pasa SIN clave y el catálogo de tools."""
import pytest
from langchain_core.tools import StructuredTool

from agente import llm
from agente.mcp_cliente import HerramientasMCP


def test_sin_clave_falla_con_un_mensaje_claro(monkeypatch, tmp_path):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(llm, "RUTA_ENV", tmp_path / "no-existe.env")  # nunca se lee el .env real en tests
    with pytest.raises(RuntimeError, match="GROQ_API_KEY"):
        llm.llm_groq()


def _tool(nombre, descripcion, solo_lectura):
    def f(cod_cliente: int) -> dict:
        return {}
    return StructuredTool.from_function(f, name=nombre, description=descripcion,
                                        metadata={"readOnlyHint": solo_lectura})


def test_catalogo_de_tools_para_el_llm_sale_de_readOnlyHint():
    mcp = HerramientasMCP([_tool("listar_tickets", "Lista tickets.", True),
                          _tool("crear_ticket", "ESCRIBE: crea.", False),
                          _tool("rara", "Sin annotation clara.", None)])
    catalogo = {t["name"]: t for t in mcp.catalogo()}
    assert set(catalogo) == {"listar_tickets", "crear_ticket"}  # sin readOnlyHint claro, el LLM ni la ve
    assert catalogo["listar_tickets"]["solo_lectura"] is True
    assert catalogo["crear_ticket"]["solo_lectura"] is False
    assert catalogo["crear_ticket"]["description"] == "ESCRIBE: crea."
    assert catalogo["crear_ticket"]["parametros"] == ["cod_cliente"]
