"""Grafo + lectura MCP (T5), offline: el MCP es un fake async inyectado. Sin API, sin LLM, sin Cohere."""
import asyncio

import pytest

from agente.decision import Decision, decidir_por_reglas
from agente.estado import estado_inicial
from agente.grafo import construir_grafo, mermaid
from agente.mcp_cliente import ErrorHerramienta, error_desde_texto
from agente.usuarios import rol_de

TICKETS_CLIENTE_2 = {"total": 1, "tickets": [
    {"id": 1, "cod_cliente": 2, "asunto": "ERR_9921_X en router FS3000", "prioridad": "critica",
     "estado": "abierto", "version": 1, "fecha_alta": "2026-12-10"},
]}


class McpFalso:
    """Registra cada llamada (tool, args) y devuelve un resultado fijo o lanza un error."""

    def __init__(self, resultado=None, error=None):
        self.resultado = resultado if resultado is not None else {}
        self.error = error
        self.llamadas = []

    async def __call__(self, nombre: str, args: dict) -> dict:
        self.llamadas.append((nombre, args))
        if self.error:
            raise self.error
        return self.resultado


def rag_que_no_se_usa(consulta, usuario):
    raise AssertionError("esta pregunta no debía ir al RAG")


def _correr(pregunta, mcp, usuario="ana.soporte", **kw):
    grafo = construir_grafo(rag_que_no_se_usa, llamar_mcp=mcp, **kw)
    return asyncio.run(grafo.ainvoke(estado_inicial(pregunta, usuario)))


# --- Router por reglas: elige la tool y sus argumentos ------------------------------
@pytest.mark.parametrize("pregunta, tool, args", [
    ("¿Qué tickets tiene el cliente 2?", "listar_tickets", {"cod_cliente": 2}),
    ("Mostrame los tickets del cliente 15", "listar_tickets", {"cod_cliente": 15}),
    ("¿Cómo está el ticket 1?", "consultar_ticket", {"ticket_id": 1}),
    ("Mostrame el ticket 12 del cliente 3", "consultar_ticket", {"ticket_id": 12}),
    ("¿Qué plan tiene el cliente 2?", "consultar_cliente", {"cod_cliente": 2}),
])
def test_router_elige_tool_de_lectura_y_argumentos(pregunta, tool, args):
    d = decidir_por_reglas(estado_inicial(pregunta, "ana.soporte"))
    assert d.camino == "mcp_leer"
    assert d.accion is not None and d.accion.tool == tool and d.accion.args == args


def test_router_pregunta_documental_sigue_yendo_al_rag():
    d = decidir_por_reglas(estado_inicial("¿En cuánto tiempo atienden un reclamo por corte?", "ana.soporte"))
    assert d.camino == "rag" and d.accion is None


def test_router_lectura_sin_numero_deriva_pidiendo_el_dato():
    d = decidir_por_reglas(estado_inicial("¿Cómo va mi ticket?", "ana.soporte"))
    assert d.camino == "derivar" and d.accion is None
    assert "número" in d.motivo


# --- Grafo con lectura MCP -----------------------------------------------------------
def test_lectura_mcp_trae_los_datos_y_los_muestra():
    mcp = McpFalso(TICKETS_CLIENTE_2)
    final = _correr("¿Qué tickets tiene el cliente 2?", mcp)
    assert final["historial"] == ["decidir", "mcp_leer", "decidir", "responder"]
    assert mcp.llamadas == [("listar_tickets", {"cod_cliente": 2})]
    assert final["accion"] is None  # la última decisión (responder) no trae acción: nunca queda una tool "colgada"
    assert final["evidencia"] == [{"fuente": "mcp", "tool": "listar_tickets", "datos": TICKETS_CLIENTE_2}]
    assert "#1" in final["respuesta"] and "ERR_9921_X en router FS3000" in final["respuesta"]
    assert "abierto" in final["respuesta"] and "listar_tickets" in final["respuesta"]
    assert final["mensajes"][-1] == {"rol": "agente", "contenido": final["respuesta"]}


def test_lectura_de_un_cliente_se_muestra_legible():
    mcp = McpFalso({"cod_cliente": 2, "razon_social": "Panadería La Espiga", "plan": "Fibra 300", "sla": "Oro"})
    final = _correr("¿Qué plan tiene el cliente 2?", mcp)
    assert mcp.llamadas == [("consultar_cliente", {"cod_cliente": 2})]
    assert "razon_social: Panadería La Espiga" in final["respuesta"]
    assert "sla: Oro" in final["respuesta"]


def test_tool_de_escritura_se_rechaza_sin_llamar_al_mcp():
    quiere_escribir = lambda estado: Decision(  # noqa: E731  (lo que podría proponer un LLM confundido)
        camino="mcp_leer", motivo="test", accion={"tool": "crear_ticket", "args": {"cod_cliente": 2, "asunto": "x"}})
    mcp = McpFalso(TICKETS_CLIENTE_2)
    final = _correr("Creá un ticket", mcp, decidir=quiere_escribir)
    assert mcp.llamadas == []
    assert final["historial"] == ["decidir", "mcp_leer", "derivar"]
    assert "crear_ticket" in final["respuesta"] and "no es de solo lectura" in final["respuesta"]
    assert "Lo derivo a una persona" in final["respuesta"]


def test_mcp_leer_sin_accion_deriva():
    sin_accion = lambda estado: Decision(camino="mcp_leer", motivo="test")  # noqa: E731
    mcp = McpFalso(TICKETS_CLIENTE_2)
    final = _correr("¿Qué tickets tiene el cliente 2?", mcp, decidir=sin_accion)
    assert mcp.llamadas == []
    assert final["historial"] == ["decidir", "mcp_leer", "derivar"]


def test_permiso_denegado_e103_deriva_sin_reintentar():
    error = ErrorHerramienta("E-103", "Permiso denegado para este rol: no reintentar, informar al usuario. "
                                      "Detalle: el rol 'rrhh' no tiene el scope tickets:read")
    mcp = McpFalso(error=error)
    final = _correr("¿Qué tickets tiene el cliente 2?", mcp, usuario="lucia.rrhh")
    assert mcp.llamadas == [("listar_tickets", {"cod_cliente": 2})]  # una sola vez: no se reintenta
    assert final["historial"] == ["decidir", "mcp_leer", "derivar"]
    assert "[E-103]" in final["respuesta"] and "no reintentar" in final["respuesta"]
    assert "Lo derivo a una persona" in final["respuesta"]
    assert final["evidencia"] == []


def test_limite_de_pasos_con_mcp_leer_en_bucle():
    siempre_leer = lambda estado: Decision(  # noqa: E731
        camino="mcp_leer", motivo="test", accion={"tool": "consultar_ticket", "args": {"ticket_id": 1}})
    mcp = McpFalso({"id": 1, "estado": "abierto"})
    final = _correr("¿Cómo está el ticket 1?", mcp, decidir=siempre_leer, max_pasos=3)
    assert final["pasos"] == 3
    assert final["historial"][-1] == "limite"
    assert final["historial"].count("mcp_leer") == 2 and len(mcp.llamadas) == 2
    assert final["respuesta"] == "No pude resolverlo en 3 pasos. Lo derivo a una persona."
    assert len(final["evidencia"]) <= 4


def test_evidencia_mcp_acotada():
    muchos = {"total": 50, "tickets": [{"id": i, "descripcion": "x" * 5000} for i in range(50)]}
    final = _correr("¿Qué tickets tiene el cliente 2?", McpFalso(muchos))
    datos = final["evidencia"][0]["datos"]
    assert len(datos["tickets"]) <= 10
    assert all(len(t["descripcion"]) <= 600 for t in datos["tickets"])
    assert datos["total"] == 50  # el total real se conserva: la respuesta puede decir "mostrando 10 de 50"


def test_responder_mezcla_api_y_documentos_citando_fuentes():
    fragmento = {"fragmento_id": "politica_soporte-003", "documento": "politica_soporte.md",
                 "seccion": "SLA", "texto": "SLA Oro: 4 horas."}
    responder_ya = lambda estado: Decision(camino="responder", motivo="test")  # noqa: E731
    grafo = construir_grafo(rag_que_no_se_usa, llamar_mcp=McpFalso(), decidir=responder_ya)
    estado = estado_inicial("x", "ana.soporte")
    estado["evidencia"] = [fragmento, {"fuente": "mcp", "tool": "consultar_ticket", "datos": {"id": 1, "estado": "abierto"}}]
    final = asyncio.run(grafo.ainvoke(estado))
    assert "SLA Oro: 4 horas. [fuente: politica_soporte.md #politica_soporte-003]" in final["respuesta"]
    assert "consultar_ticket" in final["respuesta"] and "estado: abierto" in final["respuesta"]


def test_mermaid_incluye_mcp_leer():
    assert "mcp_leer" in mermaid(construir_grafo(rag_que_no_se_usa))


# --- Piezas del cliente MCP y de identidad ------------------------------------------
def test_error_desde_texto_extrae_el_codigo():
    e = error_desde_texto("Error executing tool listar_tickets: [E-103] Permiso denegado para este rol: no reintentar.")
    assert e.codigo == "E-103" and e.mensaje == "Permiso denegado para este rol: no reintentar."
    assert str(e) == "[E-103] Permiso denegado para este rol: no reintentar."
    assert error_desde_texto("[E-AUTH] Falta el header").codigo == "E-AUTH"
    assert error_desde_texto("algo raro").codigo == "E-MCP"


def test_rol_de_lee_los_usuarios_de_la_semana_3():
    assert rol_de("ana.soporte") == "soporte"
    assert rol_de("lucia.rrhh") == "rrhh"
    with pytest.raises(PermissionError, match="intruso"):
        rol_de("intruso")
