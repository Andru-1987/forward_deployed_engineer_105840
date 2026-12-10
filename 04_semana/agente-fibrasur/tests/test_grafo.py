"""Grafo mínimo (T4): sin LLM, sin MCP y sin Cohere. El RAG es un fake inyectado."""
from agente.decision import Decision
from agente.estado import estado_inicial
from agente.grafo import construir_grafo, mermaid

FRAGMENTO = {
    "fragmento_id": "politica_soporte-003",
    "documento": "politica_soporte.md",
    "seccion": "Reclamos",
    "texto": "Los reclamos por corte se atienden en 24 horas hábiles.",
}


class RagFalso:
    """Registra con qué argumentos lo llamaron y devuelve lo que le digamos."""

    def __init__(self, resultado=None, error=None):
        self.resultado = resultado if resultado is not None else []
        self.error = error
        self.llamadas = []

    def __call__(self, consulta: str, usuario: str):
        self.llamadas.append((consulta, usuario))
        if self.error:
            raise self.error
        return self.resultado


def _correr(rag, pregunta="¿En cuánto tiempo atienden un reclamo por corte?", usuario="ana.soporte", **kw):
    grafo = construir_grafo(rag, **kw)
    return grafo.invoke(estado_inicial(pregunta, usuario))


def test_pregunta_documental_pasa_por_rag_y_cita_la_fuente():
    final = _correr(RagFalso([FRAGMENTO]))
    assert final["historial"] == ["decidir", "rag", "decidir", "responder"]
    assert "politica_soporte.md" in final["respuesta"]
    assert "politica_soporte-003" in final["respuesta"]
    assert final["mensajes"][-1] == {"rol": "agente", "contenido": final["respuesta"]}


def test_el_rag_recibe_el_usuario_del_estado():
    rag = RagFalso([FRAGMENTO])
    _correr(rag, pregunta="¿Cuál es la política de reclamos?", usuario="lucia.rrhh")
    assert rag.llamadas == [("¿Cuál es la política de reclamos?", "lucia.rrhh")]


def test_sin_evidencia_deriva_y_no_inventa():
    final = _correr(RagFalso([]))
    assert final["historial"] == ["decidir", "rag", "decidir", "derivar"]
    assert "Lo derivo a una persona" in final["respuesta"]
    assert final["evidencia"] == []
    assert "24 horas" not in final["respuesta"]


def test_limite_de_pasos_corta_el_bucle():
    siempre_rag = lambda estado: Decision(camino="rag", motivo="test")  # noqa: E731
    final = _correr(RagFalso([]), decidir=siempre_rag, max_pasos=3)
    assert final["pasos"] == 3
    assert final["respuesta"] == "No pude resolverlo en 3 pasos. Lo derivo a una persona."
    assert final["historial"][-1] == "limite"
    assert final["historial"].count("rag") == 2


def test_permiso_denegado_en_rag_deriva_sin_excepcion():
    rag = RagFalso(error=PermissionError("Usuario desconocido: 'intruso'. Sin rol no hay búsqueda."))
    final = _correr(rag, usuario="intruso")
    assert final["historial"] == ["decidir", "rag", "derivar"]
    assert "Lo derivo a una persona" in final["respuesta"]
    assert "Sin rol no hay búsqueda" in final["respuesta"]


def test_rag_no_configurado_deriva_sin_excepcion():
    final = _correr(RagFalso(error=RuntimeError("Falta la colección. Ingestá primero.")))
    assert final["historial"][-1] == "derivar"
    assert "Ingestá primero" in final["respuesta"]


def test_caminos_mcp_todavia_no_conectados_derivan():
    final = _correr(RagFalso([FRAGMENTO]), pregunta="Mostrame el ticket 12 del cliente 3")
    assert final["historial"] == ["decidir", "derivar"]
    assert "mcp_leer" in final["respuesta"]
    assert "Lo derivo a una persona" in final["respuesta"]


def test_evidencia_acotada():
    largo = dict(FRAGMENTO, texto="x" * 5000)
    final = _correr(RagFalso([largo] * 10))
    assert len(final["evidencia"]) <= 4
    assert all(len(f["texto"]) <= 600 for f in final["evidencia"])


def test_mermaid_menciona_los_nodos():
    texto = mermaid(construir_grafo(RagFalso()))
    for nodo in ("decidir", "rag", "responder", "derivar", "limite"):
        assert nodo in texto
