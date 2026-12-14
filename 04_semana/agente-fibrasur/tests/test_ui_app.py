"""La UI de Streamlit con `AppTest`: agente de mentira (MCP y RAG falsos), sin Docker, sin red, sin claves."""
from dataclasses import dataclass, field
from pathlib import Path

import pytest

pytest.importorskip("streamlit", reason="grupo 'ui' no instalado (uv sync --group ui)")
from streamlit.testing.v1 import AppTest  # noqa: E402

from agente.app import agente_con_mcp  # noqa: E402
from agente.mcp_cliente import HerramientasMCP  # noqa: E402
from tests.falsos_mcp import ConexionFalsa, ok, tool_mcp  # noqa: E402
from agente.tools_rag import Chequeo  # noqa: E402
from ui import fabrica, servicios  # noqa: E402
from ui.traza import Registro, con_traza_mcp, con_traza_rag  # noqa: E402

APP = str(Path(__file__).resolve().parent.parent / "ui" / "app.py")
TOOLS = [tool_mcp("listar_tickets", True), tool_mcp("crear_ticket", False, parametros=("cod_cliente", "asunto", "prioridad"))]
LISTA = {"total": 1, "tickets": [{"id": 1, "cod_cliente": 2, "asunto": "Router", "prioridad": "alta",
                                  "estado": "abierto", "version": 1, "fecha_alta": "2026-12-10"}]}
VECTORIAL = [{"id": "doc-1", "distancia": 0.1}]


@dataclass
class TrazaFalsa:  # misma forma que rag.recuperacion.Traza de la Semana 3
    usuario: str = "ana.soporte"
    rol: str = "soporte"
    filtro: dict = field(default_factory=lambda: {"rol": "soporte"})
    visibles: int = 3
    total: int = 5
    docs_visibles: list = field(default_factory=lambda: ["doc.md"])
    docs_excluidos: list = field(default_factory=lambda: ["rrhh.md"])
    vectorial: list = field(default_factory=lambda: VECTORIAL)
    lexica: list = field(default_factory=lambda: [{"id": "doc-1", "score": 2.0}])
    rrf: list = field(default_factory=lambda: [{"id": "doc-1", "score": 0.03}])
    resultados: list = field(default_factory=list)


FRAG = {"fragmento_id": "doc-1", "documento": "doc.md", "seccion": "S", "texto": "SLA Oro: 4 horas."}
CREAR = "Creá un ticket para el cliente 2 con prioridad alta: Router reinicia solo"


@pytest.fixture
def conexion(monkeypatch):
    """Reemplaza la fábrica real (login + MCP + Groq + RAG) por piezas falsas y devuelve la conexión MCP falsa."""
    con = ConexionFalsa([ok(LISTA), ok({"id": 9})], TOOLS)

    async def crear_sesion_falsa(usuario, decisor, transporte, rag, cfg, thread_id):
        registro = Registro()
        mcp = HerramientasMCP(TOOLS, con)
        agente = agente_con_mcp(usuario, mcp, buscar_docs=con_traza_rag(lambda c, u: ([FRAG], TrazaFalsa()), registro),
                                envolver_mcp=lambda f: con_traza_mcp(f, registro))
        return fabrica.Sesion(usuario, agente, mcp, registro, thread_id, "RAG de mentira")

    monkeypatch.setattr(fabrica, "crear_sesion", crear_sesion_falsa)
    monkeypatch.setattr(servicios, "estado_servicios", lambda cfg, transporte: [("API legacy", True, cfg.api_url)])
    monkeypatch.setattr(servicios, "estado_rag", lambda: RAG_LISTO)
    return con


@pytest.fixture(autouse=True)
def uso_en_tmp(monkeypatch, tmp_path):
    """Los tests nunca escriben el datos/uso.jsonl real."""
    from ui import uso

    ruta = tmp_path / "uso.jsonl"
    monkeypatch.setattr(uso, "RUTA_USO", ruta)
    return ruta


RAG_LISTO = [Chequeo("Dependencias del RAG", True, "ok"), Chequeo("Colección Chroma", True, "42 fragmentos"),
             Chequeo("COHERE_API_KEY", True, "presente")]
RAG_SIN_INGESTA = [RAG_LISTO[0], Chequeo("Colección Chroma", False, "no existe chroma_db: corré `task rag`"), RAG_LISTO[2]]


def _app() -> AppTest:
    return AppTest.from_file(APP, default_timeout=30).run()


def _expanders(at) -> list[str]:
    """Los pasos de la línea de tiempo (el expander 'Código Mermaid' de la pestaña Grafo no cuenta)."""
    return [e.label for e in at.expander if e.label[0].isdigit()]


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


def test_el_paso_rag_muestra_rol_fragmentos_y_ranking(conexion):
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    at.chat_input[0].set_value("¿Cuánto tarda el SLA Oro?").run()
    assert not at.exception
    texto = " ".join(m.value for m in at.markdown)
    assert "Rol que filtró:** `soporte`" in texto and "SLA Oro: 4 horas." in texto
    assert "rrhh.md" in " ".join(c.value for c in at.caption)
    assert {"Vectorial", "Léxica (BM25)", "RRF (fusión)"} <= {t.label for t in at.tabs}


def test_las_pestanas_grafo_catalogo_y_estado_aparecen_tras_la_primera_consulta(conexion):
    at = _app()
    assert {"Paso a paso", "Grafo", "Catálogo MCP", "Estado"} <= {t.label for t in at.tabs}
    assert any("El diagrama aparece" in i.value for i in at.info)
    at.chat_input[0].set_value("¿Qué tickets tiene el cliente 2?").run()
    assert not at.exception
    assert any("graph TD" in c.value or "flowchart" in c.value for c in at.code)  # Mermaid de get_graph()
    assert any("style decidir" in c.value for c in at.code)  # nodo visitado resaltado
    diagramas = at.get("graphviz_chart")  # el dibujo: Graphviz nativo de Streamlit, sin CDN
    assert len(diagramas) == 1 and '"decidir" -> "mcp_leer" [label="2"' in diagramas[0].proto.spec
    tools = {fila["tool"]: fila["tipo"] for fila in at.dataframe[0].value.to_dict("records")}
    assert tools == {"listar_tickets": "lectura", "crear_ticket": "escritura (requiere aprobación)"}
    assert any(j.value and "listar_tickets" in j.value for j in at.json)  # estado completo: la evidencia de la API


def test_error_de_la_api_se_ve_en_el_paso_mcp(monkeypatch, conexion):
    from tests.falsos_mcp import error_mcp

    conexion.respuestas[:] = [error_mcp("Error executing tool x: [E-103] Permiso denegado.")]
    at = _app()
    at.chat_input[0].set_value("¿Qué tickets tiene el cliente 2?").run()
    assert not at.exception
    assert "[E-103] Permiso denegado." in [e.value for e in at.error]


def _radio_rag(at):
    return next(r for r in at.sidebar.radio if r.label == "RAG")


def test_rag_listo_arranca_en_real_sin_aviso(conexion):
    at = _app()
    assert not at.exception
    assert _radio_rag(at).value == "real"
    assert not [w for w in at.sidebar.warning if "task rag" in w.value]
    assert any("42 fragmentos" in c.value for c in at.sidebar.caption)


def test_rag_sin_ingesta_avisa_task_rag_y_arranca_en_demo(monkeypatch, conexion):
    monkeypatch.setattr(servicios, "estado_rag", lambda: RAG_SIN_INGESTA)
    at = _app()
    assert not at.exception
    assert _radio_rag(at).value == "demo"
    assert any("task rag" in w.value for w in at.sidebar.warning)


def test_cada_respuesta_muestra_su_uso_y_se_guarda_por_usuario(conexion, uso_en_tmp):
    import json

    at = _app()
    assert any("Todavía no hay respuestas registradas" in c.value for c in at.sidebar.caption)
    at.chat_input[0].set_value("¿Qué tickets tiene el cliente 2?").run()
    assert not at.exception
    assert any("MCP: 1 llamada" in c.value for c in at.main.caption)  # debajo de la respuesta
    lineas = [json.loads(l) for l in uso_en_tmp.read_text(encoding="utf-8").splitlines()]
    assert len(lineas) == 1 and lineas[0]["usuario"] == "ana.soporte" and lineas[0]["llamadas_mcp"] == 1
    tabla = next(d for d in at.sidebar.dataframe).value.to_dict("records")
    assert tabla[0]["usuario"] == "ana.soporte" and tabla[0]["respuestas"] == 1


def test_la_pausa_no_registra_uso_hasta_la_respuesta_final(conexion, uso_en_tmp):
    at = _app()
    at.chat_input[0].set_value(CREAR).run()
    assert not uso_en_tmp.exists()  # pausado esperando aprobación: todavía no hay respuesta
    at.button(key="btn_rechazar").click().run()
    assert not at.exception
    assert len(uso_en_tmp.read_text(encoding="utf-8").splitlines()) == 1
