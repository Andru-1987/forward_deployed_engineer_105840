"""Escritura con aprobación humana (T6), offline: interrupt + MemorySaver + MCP falso. Sin API, sin LLM.

La regla que se prueba una y otra vez: NINGUNA tool de escritura se llama sin un "aprobar" humano.
"""
import asyncio

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from agente.app import Agente, iniciar, reanudar
from agente.decision import Decision, decidir_por_reglas
from agente.estado import estado_inicial
from agente.grafo import construir_grafo, mermaid
from agente.mcp_cliente import ErrorHerramienta, HerramientasMCP, crear_cliente_mcp
from tests.falsos_mcp import ConexionFalsa, error_mcp, ok, tool_mcp

TICKET_5 = {"id": 5, "cod_cliente": 2, "asunto": "Sin señal", "prioridad": "alta", "estado": "abierto",
            "version": 3, "fecha_alta": "2026-12-11"}
CREADO = {"id": 9, "cod_cliente": 2, "asunto": "Router reinicia solo", "prioridad": "alta", "estado": "abierto",
          "version": 1, "fecha_alta": "2026-12-11"}
CERRADO = dict(TICKET_5, estado="cerrado", version=4)

CREAR = "Creá un ticket para el cliente 2 con prioridad alta: Router reinicia solo"
ARGS_CREAR = {"cod_cliente": 2, "asunto": "Router reinicia solo", "prioridad": "alta"}
CERRAR = "Cerrá el ticket 5 con resolución Se cambió el router"
ESCRITURAS = ("crear_ticket", "actualizar_ticket")


class McpFalso:
    """MCP de mentira: responde según la tool, registra cada llamada y puede lanzar errores por tool."""

    def __init__(self, respuestas=None, errores=None):
        self.respuestas = respuestas or {"crear_ticket": CREADO, "consultar_ticket": TICKET_5,
                                         "actualizar_ticket": CERRADO}
        self.errores = errores or {}
        self.llamadas = []

    async def __call__(self, nombre: str, args: dict) -> dict:
        self.llamadas.append((nombre, args))
        if nombre in self.errores:
            raise self.errores[nombre]
        return self.respuestas.get(nombre, {})

    @property
    def escrituras(self):
        return [llamada for llamada in self.llamadas if llamada[0] in ESCRITURAS]


def rag_que_no_se_usa(consulta, usuario):
    raise AssertionError("esta pregunta no debía ir al RAG")


def _agente(mcp, usuario="ana.soporte", **kw) -> Agente:
    grafo = construir_grafo(rag_que_no_se_usa, llamar_mcp=mcp, checkpointer=MemorySaver(), **kw)
    return Agente(usuario=usuario, grafo=grafo)


def _config(thread_id):
    return {"configurable": {"thread_id": thread_id}}


# --- Router por reglas: propone escrituras (nunca las ejecuta) -------------------------
@pytest.mark.parametrize("pregunta, args", [
    (CREAR, ARGS_CREAR),
    ("Abrí un ticket para el cliente 4: Corte total en la sucursal",
     {"cod_cliente": 4, "asunto": "Corte total en la sucursal", "prioridad": "media"}),
    ("crear un ticket al cliente 2 prioridad crítica: Caída de la VPN",
     {"cod_cliente": 2, "asunto": "Caída de la VPN", "prioridad": "critica"}),
])
def test_router_propone_crear_ticket(pregunta, args):
    d = decidir_por_reglas(estado_inicial(pregunta, "ana.soporte"))
    assert d.camino == "proponer_escritura"
    assert d.accion is not None and d.accion.tool == "crear_ticket" and d.accion.args == args


def test_router_cerrar_primero_lee_el_ticket_y_despues_usa_su_version():
    estado = estado_inicial(CERRAR, "ana.soporte")
    d = decidir_por_reglas(estado)
    assert d.camino == "mcp_leer" and d.accion.tool == "consultar_ticket" and d.accion.args == {"ticket_id": 5}

    estado["evidencia"] = [{"fuente": "mcp", "tool": "consultar_ticket", "datos": TICKET_5}]
    estado["historial"] = ["decidir", "mcp_leer"]
    d = decidir_por_reglas(estado)
    assert d.camino == "proponer_escritura" and d.accion.tool == "actualizar_ticket"
    assert d.accion.args == {"ticket_id": 5, "version": 3, "estado": "cerrado", "resolucion": "Se cambió el router"}


@pytest.mark.parametrize("evidencia", [
    [{"fuente": "mcp", "tool": "consultar_ticket", "datos": dict(TICKET_5, id=7)}],  # leyó OTRO ticket
    [{"fuente": "mcp", "tool": "consultar_ticket", "datos": {"id": 5, "estado": "abierto"}}],  # sin versión
])
def test_router_nunca_inventa_una_version(evidencia):
    estado = estado_inicial(CERRAR, "ana.soporte")
    estado["evidencia"], estado["historial"] = evidencia, ["decidir", "mcp_leer"]
    d = decidir_por_reglas(estado)
    assert d.camino == "derivar" and d.accion is None
    assert "versión" in d.motivo


def test_router_escritura_sin_formato_reconocible_deriva():
    d = decidir_por_reglas(estado_inicial("Quiero cambiar algo de mi cuenta", "ana.soporte"))
    assert d.camino == "derivar" and d.accion is None


def test_router_tras_escribir_responde():
    estado = estado_inicial(CREAR, "ana.soporte")
    estado["historial"] = ["decidir", "pedir_aprobacion", "mcp_escribir"]
    estado["evidencia"] = [{"fuente": "mcp", "tool": "crear_ticket", "datos": CREADO, "escritura": True}]
    assert decidir_por_reglas(estado).camino == "responder"


# --- Grafo: pausa, aprobación y rechazo -----------------------------------------------
def test_escritura_aprobada_pausa_y_recien_al_aprobar_llama_al_mcp():
    mcp = McpFalso()
    agente = _agente(mcp)

    async def correr():
        pausa = await iniciar(agente, "t1", CREAR)
        llamadas_en_pausa = list(mcp.llamadas)
        final = await reanudar(agente, "t1", "aprobar")
        return pausa, llamadas_en_pausa, final

    pausa, llamadas_en_pausa, final = asyncio.run(correr())
    assert pausa["pausado"] is True and llamadas_en_pausa == []  # en pausa NO se escribió nada
    assert pausa["historial"] == ["decidir"]  # pedir_aprobacion recién se registra al terminar (tras reanudar)
    propuesta = pausa["interrupcion"]
    assert propuesta["tool"] == "crear_ticket" and propuesta["args"] == ARGS_CREAR
    assert propuesta["usuario"] == "ana.soporte"
    assert "cliente 2" in propuesta["resumen"] and "Router reinicia solo" in propuesta["resumen"]

    assert final["pausado"] is False and final["interrupcion"] is None
    assert mcp.llamadas == [("crear_ticket", ARGS_CREAR)]  # exactamente una vez, tras aprobar
    assert final["historial"] == ["decidir", "pedir_aprobacion", "mcp_escribir", "decidir", "responder"]
    assert "#9" in final["respuesta"] and "crear_ticket" in final["respuesta"]


@pytest.mark.parametrize("decision", ["rechazar", "Aprobar ", "si", "", True, {"aprobar": True}])
def test_cualquier_cosa_distinta_de_aprobar_no_escribe(decision):
    mcp = McpFalso()
    agente = _agente(mcp)

    async def correr():
        await iniciar(agente, "t1", CREAR)
        return await reanudar(agente, "t1", decision)

    final = asyncio.run(correr())
    assert mcp.llamadas == []
    assert final["pausado"] is False
    assert final["historial"] == ["decidir", "pedir_aprobacion"]
    assert "NO se ejecutó" in final["respuesta"] and "no fue aprobada" in final["respuesta"]
    assert "crear_ticket" in final["respuesta"]


def test_reanudar_otro_thread_no_ejecuta_la_escritura():
    mcp = McpFalso()
    agente = _agente(mcp)

    async def correr():
        await iniciar(agente, "t1", CREAR)
        por_app = await reanudar(agente, "otro", "aprobar")
        await agente.grafo.ainvoke(Command(resume="aprobar"), _config("otro-mas"))  # directo al grafo
        sigue = await agente.grafo.aget_state(_config("t1"))
        return por_app, sigue

    por_app, sigue = asyncio.run(correr())
    assert mcp.llamadas == []
    assert por_app["pausado"] is False and "No hay ninguna operación esperando aprobación" in por_app["respuesta"]
    assert sigue.next == ("pedir_aprobacion",)  # la conversación original sigue esperando


def test_la_conversacion_pausada_sobrevive_con_el_mismo_thread_id():
    mcp = McpFalso()
    grafo = construir_grafo(rag_que_no_se_usa, llamar_mcp=mcp, checkpointer=MemorySaver())

    async def correr():
        await iniciar(Agente("ana.soporte", grafo), "conv-42", CREAR)
        en_pausa = await grafo.aget_state(_config("conv-42"))
        # "Más tarde", con otro objeto Agente pero el mismo grafo/checkpointer y el mismo thread_id:
        final = await reanudar(Agente("ana.soporte", grafo), "conv-42", "aprobar")
        despues = await grafo.aget_state(_config("conv-42"))
        return en_pausa, final, despues

    en_pausa, final, despues = asyncio.run(correr())
    assert en_pausa.next == ("pedir_aprobacion",)
    assert en_pausa.tasks[0].interrupts[0].value["tool"] == "crear_ticket"
    assert final["historial"][-1] == "responder" and len(mcp.escrituras) == 1
    assert despues.next == () and despues.values["pendiente_aprobacion"] is None  # consumida: no se reusa


# --- mcp_escribir se defiende solo (defensa en capas, no solo topología) ----------------
@pytest.mark.parametrize("pendiente", [
    None,
    {"tool": "crear_ticket", "args": ARGS_CREAR},                       # sin "aprobada"
    {"tool": "crear_ticket", "args": ARGS_CREAR, "aprobada": "true"},   # truthy no alcanza: debe ser True
    {"tool": "consultar_ticket", "args": {"ticket_id": 5}, "aprobada": True},  # no es de escritura
    {"tool": "borrar_ticket", "args": {"ticket_id": 1}, "aprobada": True},     # desconocida
])
def test_mcp_escribir_se_niega_sin_aprobacion_valida(pendiente):
    mcp = McpFalso()
    grafo = construir_grafo(rag_que_no_se_usa, llamar_mcp=mcp, checkpointer=MemorySaver())

    async def correr():
        # Estado fabricado "como si" pedir_aprobacion hubiera dicho que sí: igual tiene que negarse.
        estado = dict(estado_inicial(CREAR, "ana.soporte"), camino="aprobada", pendiente_aprobacion=pendiente)
        await grafo.aupdate_state(_config("x"), estado, as_node="pedir_aprobacion")
        return await grafo.ainvoke(None, _config("x"))

    final = asyncio.run(correr())
    assert mcp.llamadas == []
    assert final["historial"] == ["mcp_escribir", "derivar"]
    assert "Lo derivo a una persona" in final["respuesta"]


def test_pedir_aprobacion_no_pausa_para_una_tool_de_lectura():
    leer_disfrazado = lambda estado: Decision(  # noqa: E731
        camino="proponer_escritura", motivo="test", accion={"tool": "consultar_ticket", "args": {"ticket_id": 5}})
    mcp = McpFalso()
    final = asyncio.run(iniciar(_agente(mcp, decidir=leer_disfrazado), "t1", "x"))
    assert final["pausado"] is False and mcp.llamadas == []
    assert final["historial"] == ["decidir", "pedir_aprobacion", "derivar"]
    assert "consultar_ticket" in final["respuesta"]


def test_proponer_escritura_sin_mcp_no_esta_conectado():
    final = construir_grafo(rag_que_no_se_usa, checkpointer=MemorySaver()).invoke(
        estado_inicial(CREAR, "ana.soporte"), _config("t1"))
    assert final["historial"] == ["decidir", "derivar"]
    assert "proponer_escritura" in final["respuesta"]


# --- Flujo de actualización: leer -> proponer con la versión leída -> aprobar ------------
def test_cerrar_ticket_lee_la_version_y_la_usa_al_escribir():
    mcp = McpFalso()
    agente = _agente(mcp)

    async def correr():
        pausa = await iniciar(agente, "t1", CERRAR)
        llamadas_en_pausa = list(mcp.llamadas)
        return pausa, llamadas_en_pausa, await reanudar(agente, "t1", "aprobar")

    pausa, llamadas_en_pausa, final = asyncio.run(correr())
    assert pausa["historial"] == ["decidir", "mcp_leer", "decidir"]
    assert llamadas_en_pausa == [("consultar_ticket", {"ticket_id": 5})]  # solo se LEYÓ
    args = {"ticket_id": 5, "version": 3, "estado": "cerrado", "resolucion": "Se cambió el router"}
    assert pausa["interrupcion"]["args"] == args
    assert "versión 3" in pausa["interrupcion"]["resumen"]
    assert mcp.escrituras == [("actualizar_ticket", args)]
    assert final["historial"][-3:] == ["mcp_escribir", "decidir", "responder"]


def test_limite_de_pasos_tambien_frena_el_flujo_de_escritura():
    mcp = McpFalso()
    final = asyncio.run(iniciar(_agente(mcp, max_pasos=2), "t1", CERRAR))
    assert final["pausado"] is False
    assert final["historial"] == ["decidir", "mcp_leer", "decidir", "limite"]
    assert mcp.escrituras == []
    assert final["respuesta"] == "No pude resolverlo en 2 pasos. Lo derivo a una persona."


# --- Errores de la API DESPUÉS de aprobar -----------------------------------------------
@pytest.mark.parametrize("codigo, detalle, consejo", [
    ("E-103", "Permiso denegado para este rol: no reintentar, informar al usuario. Detalle: el rol 'rrhh' no "
              "tiene el scope tickets:write", "no lo reintentes"),
    ("E-105", "Conflicto de version: volver a consultar el ticket y reintentar con la version nueva. Detalle: "
              "conflicto de version: el ticket esta en la version 4", "volvé a consultar el ticket"),
    ("E-104", "Regla de negocio violada: corregir los datos o informar al usuario. Detalle: la prioridad "
              "critica requiere SLA Oro o Plata", "regla de negocio"),
])
def test_error_de_la_api_tras_aprobar_deriva_sin_reintentar(codigo, detalle, consejo):
    mcp = McpFalso(errores={"crear_ticket": ErrorHerramienta(codigo, detalle)})
    agente = _agente(mcp)

    async def correr():
        await iniciar(agente, "t1", CREAR)
        return await reanudar(agente, "t1", "aprobar")

    final = asyncio.run(correr())
    assert len(mcp.escrituras) == 1  # se intentó UNA vez: nada de reintentos a ciegas
    assert final["historial"] == ["decidir", "pedir_aprobacion", "mcp_escribir", "derivar"]
    assert f"[{codigo}]" in final["respuesta"] and detalle.split("Detalle: ")[1] in final["respuesta"]
    assert consejo in final["respuesta"]
    assert "Lo derivo a una persona" in final["respuesta"]


# --- Evidencia: se acumula entre nodos (acotada) ----------------------------------------
def test_la_evidencia_se_acumula_entre_rag_y_mcp():
    fragmento = {"fragmento_id": "politica_soporte-003", "documento": "politica_soporte.md",
                 "seccion": "SLA", "texto": "SLA Oro: 4 horas."}
    plan = iter([Decision(camino="rag"),
                 Decision(camino="mcp_leer", accion={"tool": "consultar_ticket", "args": {"ticket_id": 5}}),
                 Decision(camino="responder")])
    grafo = construir_grafo(lambda consulta, usuario: [fragmento], llamar_mcp=McpFalso(),
                            decidir=lambda estado: next(plan))
    final = asyncio.run(grafo.ainvoke(estado_inicial("x", "ana.soporte")))
    assert [e.get("fuente", "rag") for e in final["evidencia"]] == ["rag", "mcp"]
    assert "SLA Oro: 4 horas." in final["respuesta"] and "consultar_ticket" in final["respuesta"]


def test_la_evidencia_acumulada_sigue_acotada():
    fragmento = {"fragmento_id": "f", "documento": "d.md", "texto": "t"}
    siempre_rag = lambda estado: Decision(camino="rag")  # noqa: E731
    final = construir_grafo(lambda c, u: [fragmento] * 4, decidir=siempre_rag, max_pasos=5).invoke(
        estado_inicial("x", "ana.soporte"))
    assert final["historial"].count("rag") == 4 and len(final["evidencia"]) == 8


def test_mermaid_incluye_la_pausa_humana():
    texto = mermaid(construir_grafo(rag_que_no_se_usa))
    assert "pedir_aprobacion" in texto and "mcp_escribir" in texto


# --- Token vencido (E-108): renovar UNA vez y reintentar UNA vez -------------------------
# El cliente MCP se prueba con una conexión falsa (tests/falsos_mcp.py) que devuelve resultados MCP reales.
VENCIDO = error_mcp("Error executing tool listar_tickets: [E-108] Token vencido: hay que renovar el token.")


class Reconectar:
    """Cuenta cuántas veces se renovó el token; devuelve una conexión nueva (como si fuera con el token nuevo)."""

    def __init__(self, respuestas):
        self.respuestas, self.veces = respuestas, 0

    async def __call__(self):
        self.veces += 1
        return ConexionFalsa(self.respuestas)


def _herramientas(conexion, reconectar=None) -> HerramientasMCP:
    return HerramientasMCP(asyncio.run(conexion.listar_tools()), conexion, reconectar)


def test_e108_renueva_una_vez_y_reintenta():
    reconectar = Reconectar([ok({"total": 0, "tickets": []})])
    mcp = _herramientas(ConexionFalsa([VENCIDO]), reconectar)
    assert asyncio.run(mcp.llamar_tool("listar_tickets", {})) == {"total": 0, "tickets": []}
    assert reconectar.veces == 1


def test_e108_dos_veces_es_error_y_no_renueva_de_nuevo():
    reconectar = Reconectar([VENCIDO])
    mcp = _herramientas(ConexionFalsa([VENCIDO]), reconectar)
    with pytest.raises(ErrorHerramienta) as e:
        asyncio.run(mcp.llamar_tool("listar_tickets", {}))
    assert e.value.codigo == "E-108" and reconectar.veces == 1


def test_otros_errores_no_renuevan_el_token():
    reconectar = Reconectar([])
    prohibido = error_mcp("Error executing tool listar_tickets: [E-103] Permiso denegado para este rol: no reintentar.")
    mcp = _herramientas(ConexionFalsa([prohibido]), reconectar)
    with pytest.raises(ErrorHerramienta) as e:
        asyncio.run(mcp.llamar_tool("listar_tickets", {}))
    assert e.value.codigo == "E-103" and reconectar.veces == 0
    assert e.value.mensaje == "Permiso denegado para este rol: no reintentar."  # sin el prefijo del SDK


def test_e108_sin_forma_de_renovar_es_error():
    mcp = _herramientas(ConexionFalsa([VENCIDO]))
    with pytest.raises(ErrorHerramienta, match=r"\[E-108\]"):
        asyncio.run(mcp.llamar_tool("listar_tickets", {}))


def test_e108_y_la_renovacion_falla_es_error_e108():
    async def renovar_roto():
        raise RuntimeError("login caído")

    mcp = _herramientas(ConexionFalsa([VENCIDO]), renovar_roto)
    with pytest.raises(ErrorHerramienta) as e:
        asyncio.run(mcp.llamar_tool("listar_tickets", {}))
    assert e.value.codigo == "E-108" and "no pude renovarlo (RuntimeError)" in e.value.mensaje


def test_tools_de_escritura_salen_de_readOnlyHint_false():
    conexion = ConexionFalsa(tools=[tool_mcp("consultar_ticket"), tool_mcp("crear_ticket", solo_lectura=False),
                                    tool_mcp("misteriosa", solo_lectura=None)])
    mcp = _herramientas(conexion)
    assert mcp.tools_lectura == {"consultar_ticket"}
    assert mcp.tools_escritura == {"crear_ticket"}  # sin annotation clara no es de ninguna lista


def test_tool_sin_annotations_no_entra_en_ninguna_lista():
    sin_nada = tool_mcp("rara").model_copy(update={"annotations": None})  # el servidor no mandó annotations
    mcp = _herramientas(ConexionFalsa(tools=[sin_nada]))
    assert mcp.tools_lectura == set() and mcp.tools_escritura == set()


def test_la_llamada_manda_nombre_y_args_tal_cual_y_devuelve_el_json():
    conexion = ConexionFalsa([ok({"id": 1, "estado": "abierto"})])
    mcp = _herramientas(conexion)
    assert asyncio.run(mcp.llamar_tool("listar_tickets", {"cod_cliente": 2})) == {"id": 1, "estado": "abierto"}
    assert conexion.llamadas == [("listar_tickets", {"cod_cliente": 2})]


def test_tool_que_no_existe_no_llama_al_servidor():
    conexion = ConexionFalsa([])
    mcp = _herramientas(conexion)
    with pytest.raises(ErrorHerramienta) as e:
        asyncio.run(mcp.llamar_tool("borrar_ticket", {}))
    assert e.value.codigo == "E-MCP" and "no existe" in e.value.mensaje and conexion.llamadas == []


def test_servidor_mcp_caido_es_error_controlado():
    mcp = _herramientas(ConexionFalsa([ConnectionRefusedError("no hay nadie")]))
    with pytest.raises(ErrorHerramienta) as e:
        asyncio.run(mcp.llamar_tool("listar_tickets", {}))
    assert e.value.codigo == "E-MCP"
    assert e.value.mensaje == "No pude hablar con el servidor MCP (ConnectionRefusedError)."


def test_transporte_desconocido_falla_al_configurar():
    with pytest.raises(ValueError, match="Transporte desconocido"):
        crear_cliente_mcp("sse", "token")


# --- Hallazgos del verificador independiente (T6b) ----------------------------------------
class McpLento(McpFalso):
    """La escritura tarda: da tiempo a que una segunda aprobación llegue en paralelo."""

    async def __call__(self, nombre, args):
        if nombre in ESCRITURAS:
            await asyncio.sleep(0.05)
        return await super().__call__(nombre, args)


def test_doble_aprobacion_concurrente_escribe_una_sola_vez():
    async def flujo():
        mcp = McpLento()
        agente = _agente(mcp)
        await iniciar(agente, "t1", CREAR)
        # Doble clic: dos "aprobar" al mismo tiempo sobre la MISMA propuesta.
        r1, r2 = await asyncio.gather(reanudar(agente, "t1", "aprobar"), reanudar(agente, "t1", "aprobar"))
        return mcp, r1, r2

    mcp, r1, r2 = asyncio.run(flujo())
    assert len(mcp.escrituras) == 1
    respuestas = sorted([r1["respuesta"], r2["respuesta"]])
    assert any("No hay ninguna operación esperando aprobación" in r for r in respuestas)


class McpQueFallaDespuesDeEscribir(McpFalso):
    """La escritura SE EJECUTA y recién después algo inesperado revienta (p. ej. una respuesta ilegible)."""

    def __init__(self, error):
        super().__init__()
        self.error = error

    async def __call__(self, nombre, args):
        await super().__call__(nombre, args)  # registra la escritura
        if nombre in ESCRITURAS:
            raise self.error
        return self.respuestas.get(nombre, {})


@pytest.mark.parametrize("error", [
    RuntimeError("boom después de escribir"),
    ErrorHerramienta("E-MCP", "respuesta ilegible del servidor MCP"),
])
def test_fallo_despues_de_escribir_no_deja_una_aprobacion_reutilizable(error):
    async def flujo():
        mcp = McpQueFallaDespuesDeEscribir(error)
        agente = _agente(mcp)
        await iniciar(agente, "t1", CREAR)
        r = await reanudar(agente, "t1", "aprobar")  # no debe lanzar excepción
        # Intento de reanudar el grafo "a mano": no debe volver a escribir.
        await agente.grafo.ainvoke(None, _config("t1"))
        foto = await agente.grafo.aget_state(_config("t1"))
        return mcp, r, foto

    mcp, r, foto = asyncio.run(flujo())
    assert len(mcp.escrituras) == 1
    assert not r["pausado"] and "No pude confirmar" in r["respuesta"] and "verific" in r["respuesta"].lower()
    assert not foto.values.get("pendiente_aprobacion") and foto.next == ()


def test_respuesta_ilegible_del_servidor_mcp_es_un_error_controlado():
    from mcp import types

    ilegible = types.CallToolResult(content=[types.TextContent(type="text", text="esto no es JSON")])
    mcp = _herramientas(ConexionFalsa([ilegible], tools=[tool_mcp("consultar_ticket")]))
    with pytest.raises(ErrorHerramienta) as exc:
        asyncio.run(mcp.llamar_tool("consultar_ticket", {"ticket_id": 1}))
    assert exc.value.codigo == "E-MCP"
    assert exc.value.mensaje == "La respuesta del servidor MCP no es JSON legible."
