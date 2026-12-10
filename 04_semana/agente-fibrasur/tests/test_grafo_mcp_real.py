"""Integración (T5): grafo + cliente MCP del SDK `mcp` 2.x + servidor MCP real + API Go real.

El mismo grafo lee por stdio y por streamable HTTP: solo cambia la configuración.
Solo se usan tools de LECTURA: estos tests no escriben nada.
"""
import asyncio

import pytest

from agente.estado import estado_inicial
from agente.grafo import construir_grafo
from agente.mcp_cliente import herramientas_para
from tests.conftest import API_URL, api_arriba

pytestmark = pytest.mark.skipif(not api_arriba(), reason="API legacy no disponible en " + API_URL)

TRANSPORTES = ["stdio", "http"]


def rag_que_no_se_usa(consulta, usuario):
    raise AssertionError("esta pregunta no debía ir al RAG")


def _preguntar(usuario: str, pregunta: str, transporte: str, request) -> dict:
    url = request.getfixturevalue("url_mcp") if transporte == "http" else None

    async def correr():
        mcp = await herramientas_para(usuario, transporte, url)  # login de la app: el token queda en el cliente MCP
        grafo = construir_grafo(rag_que_no_se_usa, llamar_mcp=mcp.llamar_tool, tools_lectura=mcp.tools_lectura)
        return await grafo.ainvoke(estado_inicial(pregunta, usuario))

    return asyncio.run(correr())


@pytest.mark.parametrize("transporte", TRANSPORTES)
def test_las_tools_de_lectura_salen_de_readOnlyHint(transporte, request):
    url = request.getfixturevalue("url_mcp") if transporte == "http" else None
    mcp = asyncio.run(herramientas_para("ana.soporte", transporte, url))
    assert mcp.tools_lectura == {"consultar_cliente", "listar_tickets", "consultar_ticket"}


@pytest.mark.parametrize("transporte", TRANSPORTES)
def test_soporte_lee_los_tickets_del_cliente_2(transporte, request):
    final = _preguntar("ana.soporte", "¿Qué tickets tiene el cliente 2?", transporte, request)
    assert final["historial"] == ["decidir", "mcp_leer", "decidir", "responder"]
    assert "#1" in final["respuesta"] and "ERR_9921_X en router FS3000" in final["respuesta"]
    assert "eyJ" not in str(final)  # ningún JWT (empiezan con "eyJ") entra al estado del grafo


@pytest.mark.parametrize("transporte", TRANSPORTES)
def test_rrhh_recibe_e103_y_se_deriva(transporte, request):
    final = _preguntar("lucia.rrhh", "¿Qué tickets tiene el cliente 2?", transporte, request)
    assert final["historial"] == ["decidir", "mcp_leer", "derivar"]
    assert "[E-103]" in final["respuesta"] and "no reintentar" in final["respuesta"]
    assert "Lo derivo a una persona" in final["respuesta"]
