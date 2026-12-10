"""Capa wrapper del MCP: normaliza el legacy y traduce errores. Offline (transporte httpx simulado)."""
import asyncio
import json

import httpx
import pytest

from mcp_server.api import ApiError, ClienteApi

TICKET_LEGACY = {
    "id": 1, "cod_cliente": 2, "asunto": "ERR_9921_X", "descripcion": "d", "prioridad": "critica",
    "cod_estado": "A", "resolucion": None, "fecha_alta": "10/12/2026", "version": 3,
}


def api_con(handler) -> ClienteApi:
    return ClienteApi("http://api.test", transport=httpx.MockTransport(handler))


def correr(corutina):
    return asyncio.run(corutina)


def test_consultar_ticket_normaliza_estado_y_fecha_y_envia_bearer():
    vistos = {}

    def handler(req: httpx.Request) -> httpx.Response:
        vistos["auth"] = req.headers.get("authorization")
        vistos["path"] = req.url.path
        return httpx.Response(200, json=TICKET_LEGACY)

    t = correr(api_con(handler).consultar_ticket("tok123", 1))
    assert vistos == {"auth": "Bearer tok123", "path": "/tickets/1"}
    assert t["estado"] == "abierto" and "cod_estado" not in t
    assert t["fecha_alta"] == "2026-12-10"  # ISO, no dd/mm/yyyy
    assert t["version"] == 3


def test_listar_tickets_traduce_el_filtro_de_estado():
    vistos = {}

    def handler(req: httpx.Request) -> httpx.Response:
        vistos["query"] = dict(req.url.params)
        return httpx.Response(200, json=[TICKET_LEGACY])

    lista = correr(api_con(handler).listar_tickets("t", cod_cliente=2, estado="abierto"))
    assert vistos["query"] == {"cod_cliente": "2", "cod_estado": "A"}
    assert lista[0]["estado"] == "abierto"


def test_actualizar_ticket_envia_solo_los_campos_pedidos_en_formato_legacy():
    vistos = {}

    def handler(req: httpx.Request) -> httpx.Response:
        vistos["metodo"], vistos["body"] = req.method, json.loads(req.content)
        return httpx.Response(200, json={**TICKET_LEGACY, "cod_estado": "C", "version": 4})

    t = correr(api_con(handler).actualizar_ticket("t", 1, version=3, estado="cerrado", resolucion="ok"))
    assert vistos == {"metodo": "PUT", "body": {"version": 3, "cod_estado": "C", "resolucion": "ok"}}
    assert t["estado"] == "cerrado"


def test_crear_ticket_envia_el_cuerpo_legacy():
    vistos = {}

    def handler(req: httpx.Request) -> httpx.Response:
        vistos["body"] = json.loads(req.content)
        return httpx.Response(201, json=TICKET_LEGACY)

    correr(api_con(handler).crear_ticket("t", cod_cliente=2, asunto="Sin servicio", prioridad="alta"))
    assert vistos["body"] == {"cod_cliente": 2, "asunto": "Sin servicio", "descripcion": "", "prioridad": "alta"}


@pytest.mark.parametrize("status,codigo,mensaje,esperado", [
    (403, "E-103", "sin scope", "no reintentar"),
    (409, "E-105", "version", "volver a consultar"),
    (401, "E-108", "vencido", "vencido"),
    (422, "E-104", "regla", "regla de negocio"),
    (404, "E-106", "nada", "no encontrado"),
])
def test_errores_de_la_api_se_traducen_a_mensajes_accionables(status, codigo, mensaje, esperado):
    def handler(req):
        return httpx.Response(status, json={"codigo": codigo, "mensaje": mensaje})

    with pytest.raises(ApiError) as exc:
        correr(api_con(handler).consultar_ticket("t", 1))
    texto = str(exc.value)
    assert f"[{codigo}]" in texto and esperado in texto.lower() and mensaje in texto


def test_api_caida_se_reporta_como_error_de_red():
    def handler(req):
        raise httpx.ConnectError("boom")

    with pytest.raises(ApiError) as exc:
        correr(api_con(handler).consultar_ticket("t", 1))
    assert "[E-NET]" in str(exc.value)
