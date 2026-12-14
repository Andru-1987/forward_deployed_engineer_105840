"""Pestañas `Grafo` (diagrama Mermaid con los nodos visitados) y `Estado` (EstadoAgente completo)."""
import streamlit as st

VISITADO = "fill:#cdeccd,stroke:#2e7d32,stroke-width:2px"


def mermaid_con_visitados(grafo, historial: list[str]) -> str:
    """El diagrama del grafo compilado (`draw_mermaid`) + un `style` por cada nodo que ya se recorrió."""
    texto = grafo.get_graph().draw_mermaid()
    return texto + "".join(f"\n\tstyle {nodo} {VISITADO}" for nodo in dict.fromkeys(historial))


def diagrama(grafo, historial: list[str]) -> None:
    texto = mermaid_con_visitados(grafo, historial)
    st.caption("En verde, los nodos que recorrió esta conversación.")
    st.iframe(
        f'<pre class="mermaid">{texto}</pre><script type="module">'
        f'import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";'
        f'mermaid.initialize({{startOnLoad: true}});</script>', height=520)
    with st.expander("Código Mermaid"):
        st.code(texto, language="text")


def estado(valores: dict) -> None:
    st.caption("`EstadoAgente` completo, tal como lo guarda el checkpointer (nunca incluye el token).")
    st.json(valores)
