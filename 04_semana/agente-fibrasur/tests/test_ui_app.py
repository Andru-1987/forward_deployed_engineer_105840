"""La UI de Streamlit con `AppTest`: agente de mentira (MCP y RAG falsos), sin Docker, sin red, sin claves."""
from pathlib import Path

import pytest

pytest.importorskip("streamlit", reason="grupo 'ui' no instalado (uv sync --group ui)")
from streamlit.testing.v1 import AppTest  # noqa: E402

from agente.app import agente_con_mcp  # noqa: E402
from agente.mcp_cliente import HerramientasMCP  # noqa: E402
from tests.falsos_mcp import ConexionFalsa, ok, tool_mcp  # noqa: E402
from ui import fabrica, servicios  # noqa: E402
from ui.traza import Registro, con_traza_mcp, con_traza_rag  # noqa: E402

APP = str(Path(__file__).resolve().parent.parent / "ui" / "app.py")
TOOLS = [tool_mcp("listar_tickets", True), tool_mcp("crear_ticket", False, parametros=("cod_cliente", "asunto", "prioridad"))]
LISTA = {"total": 1, "tickets": [{"id": 1, "cod_cliente": 2, "asunto": "Router", "prioridad": "alta",
                                  "estado": "abierto", "version": 1, "fecha_alta": "2026-12-10"}]}
FRAG = {"fragmento_id": "doc-1", "documento": "doc.md", "seccion": "S", "texto": "SLA Oro: 4 horas."}
CREAR = "Creá un ticket para el cliente 2 con prioridad alta: Router reinicia solo"


@pytest.fixture
def conexion(monkeypatch):
    """Reemplaza la fábrica real (login + MCP + Groq + RAG) por piezas falsas y devuelve la conexión MCP falsa."""
    con = ConexionFalsa([ok(LISTA), ok({"id": 9})], TOOLS)

    async def crear_sesion_falsa(usuario, decisor, transporte, rag, cfg, thread_id):
        registro = Registro()
        mcp = HerramientasMCP(TOOLS, con)
        agente = agente_con_mcp(usuario, mcp, buscar_docs=con_traza_rag(lambda c, u: [FRAG], registro),
                                envolver_mcp=lambda f: con_traza_mcp(f, registro))
        return fabrica.Sesion(usuario, agente, mcp, registro, thread_id, "RAG de mentira")

    monkeypatch.setattr(fabrica, "crear_sesion", crear_sesion_falsa)
    monkeypatch.setattr(servicios, "estado_servicios", lambda cfg, transporte: [("API legacy", True, cfg.api_url)])
    return con


def _app() -> AppTest:
    return AppTest.from_file(APP, default_timeout=30).run()


def _expanders(at) -> list[str]:
    return [e.label for e in at.expander]


def test_la_app_arranca_con_la_barra_lateral_y_sin_pasos(conexion):
    at = _app()
    assert not at.exception
    assert "ana.soporte (soporte)" in at.sidebar.selectbox[0].options
    assert at.sidebar.radio[0].value == "reglas"
    assert at.info[0].value.startswith("Todavía no hay pasos")


def test_una_consulta_de_lectura_dibuja_la_conversacion_y_los_pasos(conexion):
    at = _app()
    at.chat_input[0].set_value("¿Qué tickets tiene el cliente 2?").run()
    assert not at.exception
    assert [m.name for m in at.chat_message] == ["user", "assistant"]
    assert "Según la API de FibraSur" in at.chat_message[1].markdown[0].value
    assert [x.split(" · ")[0] for x in _expanders(at)] == ["1. decidir", "2. mcp_leer", "3. decidir", "4. responder"]
    assert conexion.llamadas == [("listar_tickets", {"cod_cliente": 2})]


def test_una_escritura_pausa_con_botones_y_aprobar_escribe_una_vez(conexion):
    at = _app()
    at.chat_input[0].set_value(CREAR).run()
    assert [b.label for b in at.button if b.key in ("btn_aprobar", "btn_rechazar")] == ["Aprobar", "Rechazar"]
    assert at.chat_input[0].disabled  # mientras hay una aprobación pendiente no se pregunta otra cosa
    assert conexion.llamadas == []  # nada escrito antes del humano
    assert any("pedir_aprobacion" in x for x in _expanders(at))

    at.button(key="btn_aprobar").click().run()
    assert not at.exception
    assert [b for b in at.button if b.key == "btn_aprobar"] == []  # la tarjeta desaparece
    assert conexion.llamadas == [("crear_ticket", {"cod_cliente": 2, "asunto": "Router reinicia solo", "prioridad": "alta"})]
    assert not at.chat_input[0].disabled
    assert "mcp_escribir" in " ".join(_expanders(at))


def test_rechazar_no_escribe_nada(conexion):
    at = _app()
    at.chat_input[0].set_value(CREAR).run()
    at.button(key="btn_rechazar").click().run()
    assert conexion.llamadas == []
    assert "NO se ejecutó crear_ticket" in at.chat_message[-1].markdown[0].value


def test_si_falla_la_sesion_se_muestra_el_error_y_la_app_sigue(conexion, monkeypatch):
    async def rota(*args, **kwargs):
        raise RuntimeError("API caída")

    monkeypatch.setattr(fabrica, "crear_sesion", rota)
    at = _app()
    at.chat_input[0].set_value("¿Qué tickets tiene el cliente 2?").run()
    assert not at.exception
    assert at.error[0].value == "RuntimeError: API caída"


def test_los_botones_de_aprobacion_se_deshabilitan_tras_el_clic():
    def pantalla():
        from ui.paneles import decision

        decision.tarjeta_aprobacion({"resumen": "Crear un ticket", "tool": "crear_ticket", "usuario": "ana.soporte"},
                                    deshabilitado=True)

    at = AppTest.from_function(pantalla).run()
    assert [b.disabled for b in at.button] == [True, True]
