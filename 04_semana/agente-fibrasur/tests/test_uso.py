"""Tokens y llamadas por respuesta y por usuario (datos/uso.jsonl). Sin Groq, sin Cohere, sin red."""
import json
import sys
import types
from types import SimpleNamespace

import pytest

from agente import llm as modulo_llm
from agente import tools_rag
from ui import uso
from ui.traza import Registro


# --- Groq: llm_groq informa los tokens de cada llamada ------------------------------------------------

class _GroqFalso:
    def __init__(self, api_key):
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._crear))

    @staticmethod
    def _crear(**kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"camino": "rag"}'))],
                               usage=SimpleNamespace(prompt_tokens=120, completion_tokens=15, total_tokens=135))


@pytest.fixture
def groq_falso(monkeypatch):
    monkeypatch.setitem(sys.modules, "groq", types.SimpleNamespace(Groq=_GroqFalso))


def test_llm_groq_informa_tokens_de_cada_llamada(groq_falso):
    usos = []
    llamar = modulo_llm.llm_groq("modelo-x", api_key="clave-falsa", al_usar=usos.append)
    assert llamar([{"role": "user", "content": "hola"}]) == '{"camino": "rag"}'
    assert usos == [{"modelo": "modelo-x", "tokens_entrada": 120, "tokens_salida": 15}]


def test_llm_groq_sin_al_usar_sigue_devolviendo_solo_el_texto(groq_falso):
    llamar = modulo_llm.llm_groq("modelo-x", api_key="clave-falsa")
    assert llamar([{"role": "user", "content": "hola"}]) == '{"camino": "rag"}'


# --- Cohere: el cliente medido informa los tokens facturados del embed ---------------------------------

class _CohereFalso:
    def __init__(self, meta):
        self.meta = meta
        self.llamadas = []

    def embed(self, **kwargs):
        self.llamadas.append(kwargs)
        return SimpleNamespace(meta=self.meta, embeddings="vectores")


def test_cliente_medido_informa_tokens_de_cohere_y_devuelve_la_misma_respuesta():
    usos = []
    real = _CohereFalso(SimpleNamespace(billed_units=SimpleNamespace(input_tokens=7)))
    medido = tools_rag._ClienteMedido(real, usos.append)
    r = medido.embed(texts=["hola"], model="embed-x", input_type="search_query")
    assert r.embeddings == "vectores" and real.llamadas == [{"texts": ["hola"], "model": "embed-x",
                                                             "input_type": "search_query"}]
    assert usos == [{"modelo": "embed-x", "tokens_entrada": 7}]


def test_cliente_medido_sin_meta_informa_cero():
    usos = []
    tools_rag._ClienteMedido(_CohereFalso(None), usos.append).embed(model="embed-x")
    assert usos == [{"modelo": "embed-x", "tokens_entrada": 0}]


# --- Resumen de una respuesta (lo que se muestra en el chat y se guarda) -------------------------------

def _turno() -> Registro:
    registro = Registro()
    registro.empezar_turno("¿Qué tickets tiene el cliente 2?")
    registro.uso("groq", modelo="m", tokens_entrada=100, tokens_salida=10)
    registro.al_actualizar({"decidir": {"camino": "mcp_leer"}})
    registro.detalle("mcp", 5.0, tool="listar_tickets", args={}, respuesta={}, error=None)
    registro.al_actualizar({"mcp_leer": {}})
    registro.uso("groq", modelo="m", tokens_entrada=200, tokens_salida=20)
    registro.al_actualizar({"decidir": {"camino": "rag"}})
    registro.uso("cohere", modelo="e", tokens_entrada=8)
    registro.al_actualizar({"rag": {}})
    registro.al_actualizar({"responder": {"respuesta": "listo"}})
    return registro


def test_resumen_suma_tokens_y_cuenta_llamadas_del_ultimo_turno():
    registro = Registro()
    registro.empezar_turno("pregunta vieja")
    registro.uso("groq", modelo="m", tokens_entrada=999, tokens_salida=999)
    registro.al_actualizar({"decidir": {}})
    registro.eventos += _turno().eventos  # el turno anterior NO cuenta
    r = uso.resumen_turno(registro.eventos_del_turno())
    assert r == {"llamadas_llm": 2, "tokens_llm_entrada": 300, "tokens_llm_salida": 30,
                 "llamadas_embeddings": 1, "tokens_embeddings": 8,
                 "llamadas_mcp": 1, "tools_mcp": {"listar_tickets": 1}}
    assert uso.tokens_totales(r) == 338
    assert uso.texto_resumen(r) == ("338 tokens · LLM: 2 llamadas (300 entrada / 30 salida) · "
                                    "Embeddings: 1 llamada (8) · MCP: 1 llamada")


def test_tokens_por_nodo_para_el_titulo_del_paso():
    eventos = _turno().eventos
    assert [uso.tokens_del_evento(e) for e in eventos] == [0, 110, 0, 220, 8, 0]


# --- datos/uso.jsonl: una línea por respuesta, totales por usuario -------------------------------------

def test_registrar_agrega_una_linea_json_por_respuesta(tmp_path):
    ruta = tmp_path / "datos" / "uso.jsonl"
    r = uso.resumen_turno(_turno().eventos_del_turno())
    uso.registrar("ana.soporte", "ui-ana.soporte-0", "¿Qué tickets...?", r, decisor="llm", rag="demo", ruta=ruta)
    uso.registrar("ana.soporte", "ui-ana.soporte-0", "otra", r, decisor="llm", rag="demo", ruta=ruta)
    lineas = [json.loads(l) for l in ruta.read_text(encoding="utf-8").splitlines()]
    assert len(lineas) == 2
    assert lineas[0]["usuario"] == "ana.soporte" and lineas[0]["pregunta"] == "¿Qué tickets...?"
    assert lineas[0]["tokens_totales"] == 338 and lineas[0]["llamadas_mcp"] == 1 and lineas[0]["fecha"]


def test_totales_por_usuario_ignora_lineas_rotas(tmp_path):
    ruta = tmp_path / "uso.jsonl"
    r = uso.resumen_turno(_turno().eventos_del_turno())
    uso.registrar("ana.soporte", "t1", "p", r, decisor="llm", rag="real", ruta=ruta)
    uso.registrar("ana.soporte", "t1", "p", r, decisor="llm", rag="real", ruta=ruta)
    uso.registrar("luis.admin", "t2", "p", uso.resumen_turno([]), decisor="reglas", rag="demo", ruta=ruta)
    with open(ruta, "a", encoding="utf-8") as f:
        f.write("{esto no es json\n")
    totales = uso.totales_por_usuario(ruta)
    assert totales["ana.soporte"] == {"respuestas": 2, "llamadas_llm": 4, "tokens_llm": 660,
                                      "llamadas_embeddings": 2, "tokens_embeddings": 16, "llamadas_mcp": 2,
                                      "tokens_totales": 676}
    assert totales["luis.admin"]["respuestas"] == 1 and totales["luis.admin"]["tokens_totales"] == 0


def test_totales_sin_archivo_es_vacio(tmp_path):
    assert uso.totales_por_usuario(tmp_path / "no_existe.jsonl") == {}
