"""El diagrama del grafo en la UI: Graphviz (DOT) con el recorrido de la conversación numerado."""
import pytest

pytest.importorskip("streamlit")

from agente.grafo import construir_grafo  # noqa: E402
from ui.paneles.grafo import dot_del_recorrido, recorrido  # noqa: E402


async def _mcp_que_no_se_usa(tool: str, args: dict) -> dict:
    return {}


def _grafo():
    return construir_grafo(lambda _consulta, _usuario: [], llamar_mcp=_mcp_que_no_se_usa)


def test_recorrido_agrega_inicio_y_fin():
    assert recorrido(_grafo(), ["decidir", "rag", "decidir", "responder"]) == [
        ("__start__", "decidir"), ("decidir", "rag"), ("rag", "decidir"),
        ("decidir", "responder"), ("responder", "__end__")]


def test_recorrido_separa_dos_preguntas_de_la_misma_conversacion():
    # El historial se acumula entre preguntas: "responder" -> "decidir" no es una arista, es otra vuelta.
    pasos = recorrido(_grafo(), ["decidir", "responder", "decidir", "derivar"])
    assert pasos == [("__start__", "decidir"), ("decidir", "responder"), ("responder", "__end__"),
                     ("__start__", "decidir"), ("decidir", "derivar"), ("derivar", "__end__")]


def test_recorrido_en_pausa_no_llega_al_fin():
    # Pausado esperando aprobación: pedir_aprobacion todavía no terminó, así que no está en el historial.
    assert recorrido(_grafo(), ["decidir"]) == [("__start__", "decidir")]


def test_dot_marca_nodos_visitados_el_ultimo_y_numera_las_aristas():
    dot = dot_del_recorrido(_grafo(), ["decidir", "mcp_leer", "decidir", "responder"])
    assert dot.startswith("digraph")
    assert '"mcp_leer" [' in dot and "visitado" not in dot  # sin texto de debug
    assert '"decidir" -> "mcp_leer" [label="2"' in dot
    assert '"mcp_leer" -> "decidir" [label="3"' in dot
    assert '"decidir" -> "responder" [label="4"' in dot
    assert '"decidir" -> "rag" [style=dashed' in dot  # condicional no recorrida: punteada
    # El último nodo recorrido se distingue del resto de los visitados.
    linea_responder = next(l for l in dot.splitlines() if l.strip().startswith('"responder" ['))
    linea_mcp = next(l for l in dot.splitlines() if l.strip().startswith('"mcp_leer" ['))
    assert linea_responder != linea_mcp.replace("mcp_leer", "responder")


def test_dot_sin_historial_no_marca_nada():
    dot = dot_del_recorrido(_grafo(), [])
    assert "label=\"1\"" not in dot
    assert '"__start__" -> "decidir"' in dot
