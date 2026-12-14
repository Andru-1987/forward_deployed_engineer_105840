"""Traza y runner de la UI (T2), offline: MCP falso, RAG falso, decisor por reglas o LLM guionado. Sin red."""
import asyncio
import json
import threading
from dataclasses import dataclass, field

import pytest

from agente.app import agente_con_mcp, decisor_llm_para, iniciar, reanudar
from agente.mcp_cliente import ErrorHerramienta, HerramientasMCP
from tests.falsos_mcp import ConexionFalsa, error_mcp, ok, tool_mcp
from ui.runner import crear_bucle, ejecutar, estado_de, iniciar_con_traza, reanudar_con_traza
from ui.traza import Registro, con_traza_llm, con_traza_mcp, con_traza_rag

TOOLS = [tool_mcp("listar_tickets", True), tool_mcp("consultar_ticket", True, parametros=("ticket_id",)),
         tool_mcp("crear_ticket", False, parametros=("cod_cliente", "asunto", "prioridad"))]
CREAR = "Creá un ticket para el cliente 2 con prioridad alta: Router reinicia solo"
LISTA = {"total": 1, "tickets": [{"id": 1, "cod_cliente": 2, "asunto": "x", "prioridad": "alta",
                                  "estado": "abierto", "version": 1, "fecha_alta": "2026-12-10"}]}
FRAG = {"fragmento_id": "doc-1", "documento": "doc.md", "seccion": "S", "texto": "SLA Oro: 4 horas."}


@dataclass
class TrazaFalsa:  # misma forma que rag.recuperacion.Traza (ver 03_semana), sin importar el RAG
    usuario: str = "ana.soporte"
    rol: str = "soporte"
    filtro: dict = field(default_factory=lambda: {"rol": "soporte"})
    visibles: int = 3
    total: int = 5
    docs_visibles: list = field(default_factory=lambda: ["doc.md"])
    docs_excluidos: list = field(default_factory=lambda: ["rrhh.md"])
    vectorial: list = field(default_factory=lambda: [{"id": "doc-1", "distancia": 0.1}])
    lexica: list = field(default_factory=lambda: [{"id": "doc-1", "score": 2.0}])
    rrf: list = field(default_factory=lambda: [{"id": "doc-1", "score": 0.03}])
    resultados: list = field(default_factory=list)


def _armar(respuestas=(), buscar=None, llm=None):
    """(agente, registro, conexion): todo falso, con las piezas traceadas como en la UI."""
    registro = Registro()
    conexion = ConexionFalsa(respuestas, TOOLS)
    mcp = HerramientasMCP(TOOLS, conexion)
    decidir = decisor_llm_para(mcp, con_traza_llm(llm, registro)) if llm else None
    agente = agente_con_mcp("ana.soporte", mcp, buscar_docs=con_traza_rag(buscar or (lambda c, u: ([FRAG], TrazaFalsa())), registro),
                            decidir=decidir, envolver_mcp=lambda f: con_traza_mcp(f, registro))
    return agente, registro, conexion


def _nodos(registro):
    return [e.nodo for e in registro.eventos if e.tipo != "pregunta"]


def test_lectura_mcp_deja_un_evento_por_nodo_con_el_detalle_de_la_tool():
    agente, registro, conexion = _armar([ok(LISTA)])
    r = asyncio.run(iniciar_con_traza(agente, registro, "t1", "¿Qué tickets tiene el cliente 2?"))
    assert not r["pausado"] and "Según la API" in r["respuesta"]
    assert _nodos(registro) == ["decidir", "mcp_leer", "decidir", "responder"]
    assert registro.eventos[0].tipo == "pregunta" and registro.eventos[0].datos["texto"].startswith("¿Qué tickets")
    decidir, leer = registro.eventos[1], registro.eventos[2]
    assert decidir.tipo == "decision" and decidir.datos["camino"] == "mcp_leer"
    assert decidir.datos["accion"] == {"tool": "listar_tickets", "args": {"cod_cliente": 2}}
    assert leer.tipo == "mcp"
    (det,) = leer.datos["detalle"]
    assert det["tipo"] == "mcp" and det["tool"] == "listar_tickets" and det["args"] == {"cod_cliente": 2}
    assert det["respuesta"] == LISTA and det["error"] is None
    assert all(e.ms >= 0 for e in registro.eventos) and det["ms"] >= 0
    assert conexion.llamadas == [("listar_tickets", {"cod_cliente": 2})]


def test_rag_guarda_la_traza_vectorial_lexica_y_rrf():
    agente, registro, _ = _armar()
    asyncio.run(iniciar_con_traza(agente, registro, "t1", "¿Cuánto tarda el SLA Oro?"))
    assert _nodos(registro)[:2] == ["decidir", "rag"]
    rag = next(e for e in registro.eventos if e.nodo == "rag")
    assert rag.tipo == "rag"
    (det,) = rag.datos["detalle"]
    assert det["consulta"] == "¿Cuánto tarda el SLA Oro?" and det["usuario"] == "ana.soporte"
    assert det["fragmentos"] == [FRAG] and det["error"] is None
    assert det["traza"]["rol"] == "soporte" and det["traza"]["rrf"][0]["id"] == "doc-1"
    assert det["traza"]["docs_excluidos"] == ["rrhh.md"] and "resultados" not in det["traza"]


def test_rag_que_devuelve_solo_la_lista_tambien_se_traza_sin_traza_interna():
    agente, registro, _ = _armar(buscar=lambda c, u: [FRAG])
    asyncio.run(iniciar_con_traza(agente, registro, "t1", "¿Cuánto tarda el SLA Oro?"))
    (det,) = next(e for e in registro.eventos if e.nodo == "rag").datos["detalle"]
    assert det["fragmentos"] == [FRAG] and det["traza"] is None


def test_rag_con_error_se_registra_y_el_grafo_deriva_igual():
    def roto(consulta, usuario):
        raise RuntimeError("sin coleccion")

    agente, registro, _ = _armar(buscar=roto)
    r = asyncio.run(iniciar_con_traza(agente, registro, "t1", "¿Cuánto tarda el SLA Oro?"))
    assert "No pude consultar los documentos" in r["respuesta"]
    (det,) = next(e for e in registro.eventos if e.nodo == "rag").datos["detalle"]
    assert det["error"] == "RuntimeError: sin coleccion" and det["fragmentos"] == []


def test_error_de_la_api_queda_traducido_en_el_evento_mcp():
    agente, registro, _ = _armar([error_mcp("Error executing tool x: [E-103] Permiso denegado.")])
    r = asyncio.run(iniciar_con_traza(agente, registro, "t1", "¿Qué tickets tiene el cliente 2?"))
    assert "E-103" in r["respuesta"]
    (det,) = next(e for e in registro.eventos if e.nodo == "mcp_leer").datos["detalle"]
    assert det["error"] == {"codigo": "E-103", "mensaje": "Permiso denegado."} and det["respuesta"] is None
    assert _nodos(registro)[-1] == "derivar"


def test_escritura_pausa_y_despues_de_aprobar_escribe_una_sola_vez():
    agente, registro, conexion = _armar([ok({"id": 9, "asunto": "Router reinicia solo"})])
    pausa = asyncio.run(iniciar_con_traza(agente, registro, "t1", CREAR))
    assert pausa["pausado"] and pausa["interrupcion"]["tool"] == "crear_ticket"
    ultimo = registro.eventos[-1]
    assert (ultimo.nodo, ultimo.tipo) == ("pedir_aprobacion", "aprobacion")
    assert ultimo.datos["estado"] == "pendiente" and ultimo.datos["propuesta"] == pausa["interrupcion"]
    assert conexion.llamadas == []  # nada se escribió antes del humano

    final = asyncio.run(reanudar_con_traza(agente, registro, "t1", "aprobar"))
    assert not final["pausado"]
    assert _nodos(registro) == ["decidir", "pedir_aprobacion", "pedir_aprobacion", "mcp_escribir", "decidir", "responder"]
    assert registro.eventos[-4].datos["camino"] == "aprobada"
    (det,) = registro.eventos[-3].datos["detalle"]
    assert det["tool"] == "crear_ticket" and det["error"] is None
    assert conexion.llamadas == [("crear_ticket", {"cod_cliente": 2, "asunto": "Router reinicia solo", "prioridad": "alta"})]


def test_rechazar_no_escribe_y_el_evento_lo_dice():
    agente, registro, conexion = _armar()
    asyncio.run(iniciar_con_traza(agente, registro, "t1", CREAR))
    final = asyncio.run(reanudar_con_traza(agente, registro, "t1", "rechazar"))
    assert "NO se ejecutó crear_ticket" in final["respuesta"]
    assert registro.eventos[-1].nodo == "pedir_aprobacion" and registro.eventos[-1].datos["camino"] == "rechazada"
    assert conexion.llamadas == []


def test_llm_traceado_guarda_la_salida_cruda_dentro_del_paso_decidir():
    salida = json.dumps({"camino": "mcp_leer", "motivo": "leo",
                         "accion": {"tool": "listar_tickets", "args": {"cod_cliente": 2}}})
    respuestas = iter([salida, json.dumps({"camino": "responder", "motivo": "listo"})])
    agente, registro, _ = _armar([ok(LISTA)], llm=lambda mensajes: next(respuestas))
    asyncio.run(iniciar_con_traza(agente, registro, "t1", "tickets del cliente 2"))
    decidir = next(e for e in registro.eventos if e.nodo == "decidir")
    (det,) = decidir.datos["detalle"]
    assert det["tipo"] == "llm" and det["salida"] == salida and det["ms"] >= 0
    assert det["mensajes"][0]["role"] == "system"
    assert decidir.datos["motivo"] == "leo"


def test_cada_turno_agrega_su_pregunta_y_los_eventos_se_acumulan():
    agente, registro, _ = _armar([ok(LISTA), ok(LISTA)])
    asyncio.run(iniciar_con_traza(agente, registro, "t1", "tickets del cliente 2"))
    n = len(registro.eventos)
    asyncio.run(iniciar_con_traza(agente, registro, "t1", "tickets del cliente 2"))
    assert len(registro.eventos) == 2 * n
    assert [e.tipo for e in registro.eventos].count("pregunta") == 2


def test_estado_de_devuelve_el_estado_completo_del_grafo():
    agente, registro, _ = _armar([ok(LISTA)])
    asyncio.run(iniciar_con_traza(agente, registro, "t1", "tickets del cliente 2"))
    estado = asyncio.run(estado_de(agente, "t1"))
    assert estado["usuario"] == "ana.soporte" and estado["historial"][0] == "decidir" and estado["respuesta"]


# --- El bucle de fondo (S9): una corrutina corre en OTRO hilo, siempre el mismo --------------
def test_ejecutar_corre_en_un_hilo_de_fondo_y_siempre_en_el_mismo():
    bucle = crear_bucle()

    async def hilo():
        return threading.get_ident()

    uno, dos = ejecutar(bucle, hilo()), ejecutar(bucle, hilo())
    assert uno == dos != threading.get_ident()
    bucle.call_soon_threadsafe(bucle.stop)


def test_wrappers_propagan_los_errores_originales():
    registro = Registro()

    async def mcp_roto(nombre, args):
        raise ErrorHerramienta("E-104", "regla de negocio")

    with pytest.raises(ErrorHerramienta):
        asyncio.run(con_traza_mcp(mcp_roto, registro)("crear_ticket", {}))
    with pytest.raises(PermissionError):
        con_traza_rag(lambda c, u: (_ for _ in ()).throw(PermissionError("sin rol")), registro)("q", "intruso")
    assert [d["error"] for d in registro._detalle] == [{"codigo": "E-104", "mensaje": "regla de negocio"},
                                                       "PermissionError: sin rol"]


# --- Lo que ya existía sigue igual (hooks opcionales de app.py) ---------------------------------
def test_agente_con_mcp_sin_hooks_llama_directo_a_la_tool_del_mcp():
    conexion = ConexionFalsa([ok(LISTA)], TOOLS)
    agente = agente_con_mcp("ana.soporte", HerramientasMCP(TOOLS, conexion), buscar_docs=lambda c, u: [])
    r = asyncio.run(iniciar(agente, "t1", "tickets del cliente 2"))
    assert "Según la API" in r["respuesta"] and conexion.llamadas == [("listar_tickets", {"cod_cliente": 2})]


def test_iniciar_y_reanudar_sin_callback_dan_el_mismo_resultado_de_siempre():
    agente = agente_con_mcp("ana.soporte", HerramientasMCP(TOOLS, ConexionFalsa([ok({"id": 9})], TOOLS)),
                            buscar_docs=lambda c, u: [])

    async def flujo():
        pausa = await iniciar(agente, "t1", CREAR)
        return pausa, await reanudar(agente, "t1", "aprobar")

    pausa, final = asyncio.run(flujo())
    assert pausa["pausado"] and pausa["historial"] == ["decidir"]
    assert not final["pausado"] and final["historial"][-1] == "responder"
