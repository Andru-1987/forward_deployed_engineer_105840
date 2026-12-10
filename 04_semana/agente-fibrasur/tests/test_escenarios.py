"""Los 7 escenarios de la clase (T7) contra la API Go REAL y el servidor MCP real.

Sin LLM de red: decide el router por reglas (o el decisor guionado del escenario 3/4) y el RAG es el DEMO.
Los escenarios que escriben borran lo que crean; al final de cada test la base tiene que tener
SOLO los 3 tickets del seed.
"""
import asyncio

import pytest

import escenarios
from agente.apoyo_demo import admin
from tests.conftest import API_URL, api_arriba

pytestmark = pytest.mark.skipif(not api_arriba(), reason="API legacy no disponible en " + API_URL)


@pytest.fixture(autouse=True)
def base_intacta():
    yield
    with admin() as api:
        assert sorted(t["id"] for t in api.get("/tickets").json()) == [1, 2, 3]


def correr(numero: str, transporte="stdio", url=None) -> escenarios.Resultado:
    cfg = escenarios.Config(transporte=transporte, url=url, buscar_docs=escenarios.rag_demo, decisor="reglas")
    return asyncio.run(escenarios.correr_escenario(numero, cfg))


def test_1_pregunta_documental_va_al_rag():
    r = correr("1")
    assert r.ok, r.detalle
    assert r.historial == ["decidir", "rag", "decidir", "responder"]
    assert "4 horas corridas" in r.respuesta and "protocolo_escalamiento_soporte.md" in r.respuesta


@pytest.mark.parametrize("transporte", ["stdio", "http"])
def test_2_lectura_por_mcp(transporte, request):
    url = request.getfixturevalue("url_mcp") if transporte == "http" else None
    r = correr("2", transporte, url)
    assert r.ok, r.detalle
    assert r.transporte == transporte
    assert r.historial == ["decidir", "mcp_leer", "decidir", "responder"]
    assert "ERR_9921_X" in r.respuesta


@pytest.mark.parametrize("transporte", ["stdio", "http"])
def test_3_combinado_rag_lectura_escritura_aprobada(transporte, request):
    url = request.getfixturevalue("url_mcp") if transporte == "http" else None
    r = correr("3", transporte, url)
    assert r.ok, r.detalle
    assert r.historial == ["decidir", "rag", "decidir", "mcp_leer", "decidir", "pedir_aprobacion",
                           "mcp_escribir", "decidir", "responder"]
    assert r.pausa["tool"] == "crear_ticket" and r.pausa["args"]["prioridad"] == "critica"
    assert r.decision_humana == "aprobar"
    assert "4 horas corridas" in r.respuesta and "sla: Oro" in r.respuesta  # regla (RAG) + dato (API)
    assert r.datos["ticket_en_api"]["cod_cliente"] == 2  # existió en la API (y después se borró)
    assert any("guionado" in n for n in r.notas)


def test_4_rechazada_no_escribe():
    r = correr("4")
    assert r.ok, r.detalle
    assert r.decision_humana == "rechazar" and r.pausa["tool"] == "crear_ticket"
    assert "NO se ejecutó" in r.respuesta
    assert r.datos["tickets_nuevos"] == []


def test_5_la_api_niega_aunque_el_humano_apruebe():
    r = correr("5")
    assert r.ok, r.detalle
    assert r.usuario == "lucia.rrhh" and r.decision_humana == "aprobar"
    assert r.historial[-2:] == ["mcp_escribir", "derivar"] and "[E-103]" in r.respuesta
    assert r.datos["tickets_nuevos"] == []


def test_6_limite_de_pasos():
    r = correr("6")
    assert r.ok, r.detalle
    assert r.historial[-1] == "limite" and "Lo derivo a una persona" in r.respuesta


def test_7a_token_vencido_se_renueva_una_vez():
    r = correr("7a")
    assert r.ok, r.detalle
    assert r.datos["renovaciones"] == 1
    assert r.historial == ["decidir", "mcp_leer", "decidir", "responder"]


def test_7b_conflicto_de_version():
    r = correr("7b")
    assert r.ok, r.detalle
    assert r.pausa["args"]["version"] == 1 and "[E-105]" in r.respuesta


def test_el_cli_sale_con_codigo_distinto_de_cero_si_algo_falla():
    resultados = [escenarios.Resultado("x", "ok", "u", "stdio", ok=True),
                  escenarios.Resultado("y", "mal", "u", "stdio", ok=False, detalle="falló")]
    tabla = escenarios.tabla_resumen(resultados)
    assert "| x | ok | PASS |" in tabla and "| y | mal | FAIL |" in tabla
    assert escenarios.codigo_de_salida(resultados) == 1
    assert escenarios.codigo_de_salida(resultados[:1]) == 0
