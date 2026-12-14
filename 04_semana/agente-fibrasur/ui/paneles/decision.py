"""Pasos de decisión y aprobación humana, y la línea de tiempo que los junta a todos.

La tarjeta de aprobación solo MANDA "aprobar" o "rechazar": quién puede escribir lo decide el grafo
(`tools_lectura`, `APROBAR`, cerrojo por conversación), nunca esta pantalla.
"""
import streamlit as st

from ui import uso

from . import mcp, rag


def _decision(e, i: int) -> None:
    d = e.datos
    st.markdown(f"**Camino elegido:** `{d.get('camino')}`")
    st.write(d.get("motivo") or "(sin motivo)")
    if d.get("accion"):
        st.markdown("**Acción propuesta**")
        st.json(d["accion"])
    for llm in (x for x in d.get("detalle", []) if x["tipo"] == "llm"):
        st.markdown(f"**Salida cruda del LLM** ({llm['ms']:.0f} ms)")
        st.code(llm["salida"], language="json")
        if st.toggle("Ver el prompt enviado al modelo", key=f"prompt-{i}-{id(llm)}"):
            st.json(llm["mensajes"])


def _aprobacion(e, i: int) -> None:
    d = e.datos
    if d.get("estado") == "pendiente":
        st.markdown("**Propuesta de escritura (esperando a una persona)**")
        st.write(d["propuesta"]["resumen"])
        st.json({"tool": d["propuesta"]["tool"], "args": d["propuesta"]["args"]})
    elif d.get("camino") == "aprobada":
        st.success("Aprobada por la persona: el grafo habilita la escritura.")
    elif d.get("camino") == "rechazada":
        st.warning("Rechazada por la persona: no se escribió nada.")
    else:
        st.write(d.get("motivo") or "Se derivó sin pedir aprobación.")


def _final(e, i: int) -> None:
    st.write(e.datos.get("respuesta", ""))


RENDERERS = {"decision": _decision, "rag": rag.render, "mcp": mcp.render, "aprobacion": _aprobacion,
             "final": _final}


def linea_tiempo(eventos) -> None:
    """Un `st.expander` por paso, numerado y con su duración. La pregunta del usuario separa los turnos."""
    if not eventos:
        st.info("Todavía no hay pasos: escribí una consulta en el chat.")
        return
    paso = 0
    for i, e in enumerate(eventos):
        if e.tipo == "pregunta":
            st.markdown(f"**Pregunta:** {e.datos['texto']}")
            paso = 0
            continue
        paso += 1
        tokens = uso.tokens_del_evento(e)
        titulo = f"{paso}. {e.nodo} · {e.ms:.0f} ms" + (f" · {tokens} tokens" if tokens else "")
        with st.expander(titulo, expanded=(i == len(eventos) - 1)):
            RENDERERS[e.tipo](e, i)


def tarjeta_aprobacion(interrupcion: dict, deshabilitado: bool) -> None:
    """Se muestra cuando el grafo pausó en `interrupt`. Los botones se deshabilitan apenas se hace clic."""
    with st.container(border=True):
        st.markdown("**El agente necesita tu aprobación**")
        st.write(interrupcion["resumen"])
        st.caption(f"Herramienta: {interrupcion['tool']} · usuario: {interrupcion['usuario']}")
        izquierda, derecha = st.columns(2)
        izquierda.button("Aprobar", type="primary", key="btn_aprobar", disabled=deshabilitado,
                         on_click=_responder, args=("aprobar",))
        derecha.button("Rechazar", key="btn_rechazar", disabled=deshabilitado,
                       on_click=_responder, args=("rechazar",))


def _responder(decision: str) -> None:
    st.session_state.decision_humana = decision
