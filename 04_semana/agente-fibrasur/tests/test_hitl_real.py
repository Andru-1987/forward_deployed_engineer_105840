"""Integración (T6): escritura con pausa humana contra el servidor MCP real y la API Go real.

Estos tests SÍ escriben en la base. Reglas:
- solo tocan tickets que crean ellos (asunto con la marca MARCA), nunca los 3 del seed;
- al terminar los borran con un token de admin directo contra la API (`DELETE /tickets/{id}`).
"""
import asyncio
import base64
import hashlib
import hmac
import json
import time
import uuid

import httpx
import pytest

from agente.app import iniciar, nuevo_agente, reanudar
from agente.estado import estado_inicial
from agente.grafo import construir_grafo
from agente.login import obtener_token
from agente.mcp_cliente import herramientas_para
from tests.conftest import API_URL, api_arriba

pytestmark = pytest.mark.skipif(not api_arriba(), reason="API legacy no disponible en " + API_URL)

MARCA = "[test-hitl]"
SECRETO_DEMO = "secreto-de-demo-cambiar-en-serio"  # JWT_SECRET de docker-compose.yml (solo demo)


def _admin() -> httpx.Client:
    return httpx.Client(base_url=API_URL, headers={"Authorization": f"Bearer {obtener_token('admin', API_URL)}"},
                        timeout=5)


def _tickets_de_test() -> list[dict]:
    with _admin() as api:
        return [t for t in api.get("/tickets").json() if t["asunto"].startswith(MARCA)]


@pytest.fixture
def asunto():
    """Asunto único para este test; al final se borra todo ticket con la marca (aunque el test falle)."""
    yield f"{MARCA} {uuid.uuid4().hex[:8]}"
    with _admin() as api:
        for t in _tickets_de_test():
            assert t["id"] > 3  # cinturón y tirantes: jamás borrar los del seed
            api.delete(f"/tickets/{t['id']}").raise_for_status()


def _url(transporte, request):
    return request.getfixturevalue("url_mcp") if transporte == "http" else None


def _con_asunto(asunto: str) -> list[dict]:
    return [t for t in _tickets_de_test() if t["asunto"] == asunto]


@pytest.mark.parametrize("transporte", ["stdio", "http"])
def test_soporte_crea_un_ticket_tras_aprobar(transporte, asunto, request):
    url = _url(transporte, request)

    async def correr():
        agente = await nuevo_agente("ana.soporte", transporte, url)
        pausa = await iniciar(agente, "t1", f"Creá un ticket para el cliente 2: {asunto}")
        en_pausa = _con_asunto(asunto)
        return pausa, en_pausa, await reanudar(agente, "t1", "aprobar")

    pausa, en_pausa, final = asyncio.run(correr())
    assert pausa["pausado"] is True and pausa["interrupcion"]["tool"] == "crear_ticket"
    assert en_pausa == []  # en pausa todavía no existe
    assert final["historial"] == ["decidir", "pedir_aprobacion", "mcp_escribir", "decidir", "responder"]
    creados = _con_asunto(asunto)
    assert len(creados) == 1 and creados[0]["cod_cliente"] == 2 and creados[0]["cod_estado"] == "A"
    assert f"#{creados[0]['id']}" in final["respuesta"]
    assert "eyJ" not in str(final) and "eyJ" not in str(pausa)  # ningún JWT en lo que ve el usuario/LLM


def test_rechazada_no_crea_nada(asunto):
    async def correr():
        agente = await nuevo_agente("ana.soporte")
        await iniciar(agente, "t1", f"Creá un ticket para el cliente 2: {asunto}")
        return await reanudar(agente, "t1", "rechazar")

    final = asyncio.run(correr())
    assert "NO se ejecutó" in final["respuesta"]
    assert _con_asunto(asunto) == []


def test_rrhh_aprobado_igual_lo_frena_la_api(asunto):
    async def correr():
        agente = await nuevo_agente("lucia.rrhh")
        pausa = await iniciar(agente, "t1", f"Creá un ticket para el cliente 2: {asunto}")
        return pausa, await reanudar(agente, "t1", "aprobar")

    pausa, final = asyncio.run(correr())
    assert pausa["pausado"] is True  # el humano aprueba...
    assert final["historial"][-2:] == ["mcp_escribir", "derivar"]  # ...pero la API dice que no
    assert "[E-103]" in final["respuesta"] and "no lo reintentes" in final["respuesta"]
    assert _con_asunto(asunto) == []


def test_prioridad_critica_sin_sla_es_e104(asunto):
    async def correr():
        agente = await nuevo_agente("ana.soporte")
        await iniciar(agente, "t1", f"Creá un ticket para el cliente 1 con prioridad crítica: {asunto}")
        return await reanudar(agente, "t1", "aprobar")

    final = asyncio.run(correr())
    assert "[E-104]" in final["respuesta"] and "Lo derivo a una persona" in final["respuesta"]
    assert _con_asunto(asunto) == []


def test_conflicto_de_version_mientras_esperaba_aprobacion_es_e105(asunto):
    with _admin() as api:
        ticket = api.post("/tickets", json={"cod_cliente": 1, "asunto": asunto, "prioridad": "media"}).json()

    async def correr():
        agente = await nuevo_agente("ana.soporte")
        pausa = await iniciar(agente, "t1", f"Cerrá el ticket {ticket['id']} con resolución Se reinició el equipo")
        with _admin() as api:  # alguien más lo modifica mientras el humano decide
            api.put(f"/tickets/{ticket['id']}", json={"version": 1, "descripcion": "cambio concurrente"}).raise_for_status()
        return pausa, await reanudar(agente, "t1", "aprobar")

    pausa, final = asyncio.run(correr())
    assert pausa["historial"] == ["decidir", "mcp_leer", "decidir"]
    assert pausa["interrupcion"]["args"]["version"] == 1  # la versión salió de la lectura, no se inventó
    assert "[E-105]" in final["respuesta"] and "volvé a consultar el ticket" in final["respuesta"]
    with _admin() as api:
        ahora = api.get(f"/tickets/{ticket['id']}").json()
    assert ahora["version"] == 2 and ahora["cod_estado"] == "A" and ahora["resolucion"] is None  # el agente no lo tocó


# --- Token vencido: se renueva UNA vez, sin que el grafo vea ningún token --------------------
def _b64(datos: bytes) -> str:
    return base64.urlsafe_b64encode(datos).rstrip(b"=").decode()


def _token_vencido(rol: str) -> str:
    """Toma los claims de un token real y lo vuelve a firmar (HS256, solo stdlib) con `exp` en el pasado."""
    claims = json.loads(base64.urlsafe_b64decode(obtener_token(rol, API_URL).split(".")[1] + "=="))
    claims["iat"], claims["exp"] = int(time.time()) - 600, int(time.time()) - 300
    cuerpo = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()) + "." + _b64(json.dumps(claims).encode())
    firma = hmac.new(SECRETO_DEMO.encode(), cuerpo.encode(), hashlib.sha256).digest()
    return cuerpo + "." + _b64(firma)


def test_el_token_forjado_esta_vencido_de_verdad():
    r = httpx.get(f"{API_URL}/tickets", headers={"Authorization": f"Bearer {_token_vencido('soporte')}"})
    assert r.status_code == 401 and r.json()["codigo"] == "E-108"


def test_token_vencido_se_renueva_una_vez_y_la_lectura_funciona():
    renovaciones = []

    def renovar():
        renovaciones.append(1)
        return obtener_token("soporte", API_URL)

    async def correr():
        mcp = await herramientas_para("ana.soporte", "stdio", token=_token_vencido("soporte"), renovar_token=renovar)
        grafo = construir_grafo(lambda c, u: [], llamar_mcp=mcp.llamar_tool, tools_lectura=mcp.tools_lectura)
        primera = await grafo.ainvoke(estado_inicial("¿Qué tickets tiene el cliente 2?", "ana.soporte"))
        segunda = await grafo.ainvoke(estado_inicial("¿Cómo está el ticket 1?", "ana.soporte"))
        return primera, segunda

    primera, segunda = asyncio.run(correr())
    assert primera["historial"] == ["decidir", "mcp_leer", "decidir", "responder"]
    assert "ERR_9921_X en router FS3000" in primera["respuesta"]
    assert segunda["historial"][-1] == "responder"
    assert renovaciones == [1]  # una sola renovación: la segunda consulta ya usa el token nuevo
    assert "eyJ" not in str(primera)


@pytest.mark.parametrize("transporte", ["stdio", "http"])
def test_las_tools_de_escritura_salen_de_readOnlyHint(transporte, request):
    mcp = asyncio.run(herramientas_para("ana.soporte", transporte, _url(transporte, request)))
    assert mcp.tools_escritura == {"crear_ticket", "actualizar_ticket"}
