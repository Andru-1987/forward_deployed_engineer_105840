"""Pestañas `Grafo` (diagrama con el recorrido de la conversación) y `Estado` (EstadoAgente completo).

El diagrama se dibuja con `st.graphviz_chart` (DOT): viene con Streamlit, no necesita un CDN ni internet.
La estructura sale del grafo compilado (`get_graph()`), así que si cambia el grafo, cambia el dibujo.
"""
import streamlit as st

INICIO, FIN = "__start__", "__end__"

# Colores pensados para el tema oscuro de Streamlit.
FONDO, TEXTO, GRIS = "transparent", "#e6e6e6", "#6b6f7b"
NODO = 'shape=box, style="rounded,filled", fillcolor="#262730", color="#6b6f7b", fontcolor="#e6e6e6"'
NODO_VISITADO = 'shape=box, style="rounded,filled", fillcolor="#1b4d2b", color="#4caf50", fontcolor="#ffffff", penwidth=2'
NODO_ULTIMO = 'shape=box, style="rounded,filled,bold", fillcolor="#7a3e00", color="#ff9800", fontcolor="#ffffff", penwidth=3'
NODO_EXTREMO = 'shape=oval, style=filled, fillcolor="#3a3d4a", color="#6b6f7b", fontcolor="#e6e6e6", fontsize=10'
ARISTA_RECORRIDA = 'color="#4caf50", fontcolor="#4caf50", penwidth=2.5'


def _aristas(grafo) -> set[tuple[str, str]]:
    return {(e.source, e.target) for e in grafo.get_graph().edges}


def recorrido(grafo, historial: list[str]) -> list[tuple[str, str]]:
    """Las aristas que se recorrieron, en orden. El historial se acumula entre preguntas de la misma
    conversación: si dos nodos seguidos no están unidos por una arista, la vuelta anterior terminó en
    __end__ y la nueva empezó en __start__. Si el grafo quedó en pausa, no se agrega el __end__ final."""
    aristas = _aristas(grafo)
    pasos, anterior = [], INICIO
    for nodo in historial:
        if (anterior, nodo) not in aristas:  # otra pregunta: cerrar la vuelta anterior y abrir una nueva
            if (anterior, FIN) in aristas:
                pasos.append((anterior, FIN))
            anterior = INICIO
        pasos.append((anterior, nodo))
        anterior = nodo
    if historial and (anterior, FIN) in aristas:
        pasos.append((anterior, FIN))
    return pasos


def dot_del_recorrido(grafo, historial: list[str]) -> str:
    """DOT del grafo: nodos recorridos en verde, el último en naranja, y las aristas recorridas
    numeradas con el orden del paso (una arista recorrida dos veces muestra "2, 4")."""
    g = grafo.get_graph()
    pasos = recorrido(grafo, historial)
    numeros: dict[tuple[str, str], list[str]] = {}
    for i, arista in enumerate(pasos, start=1):
        numeros.setdefault(arista, []).append(str(i))
    visitados = {n for arista in pasos for n in arista}
    ultimo = historial[-1] if historial else None

    lineas = ["digraph G {",
              f'  bgcolor="{FONDO}"; rankdir=TB; nodesep=0.5; ranksep=0.55;',
              f'  node [fontname="Helvetica", fontsize=12]; edge [fontname="Helvetica", fontsize=11, color="{GRIS}"];']
    for nodo in g.nodes:
        if nodo in (INICIO, FIN):
            estilo = NODO_EXTREMO
        elif nodo == ultimo:
            estilo = NODO_ULTIMO
        elif nodo in visitados:
            estilo = NODO_VISITADO
        else:
            estilo = NODO
        lineas.append(f'  "{nodo}" [{estilo}];')
    for e in g.edges:
        clave = (e.source, e.target)
        if clave in numeros:
            lineas.append(f'  "{e.source}" -> "{e.target}" [label="{", ".join(numeros[clave])}", {ARISTA_RECORRIDA}];')
        elif e.conditional:
            lineas.append(f'  "{e.source}" -> "{e.target}" [style=dashed];')
        else:
            lineas.append(f'  "{e.source}" -> "{e.target}";')
    lineas.append("}")
    return "\n".join(lineas)


def mermaid_con_visitados(grafo, historial: list[str]) -> str:
    """El Mermaid de `draw_mermaid` (el mismo del Paso 4 del README) + un `style` por nodo recorrido."""
    texto = grafo.get_graph().draw_mermaid()
    return texto + "".join(f"\n\tstyle {nodo} fill:#cdeccd,stroke:#2e7d32" for nodo in dict.fromkeys(historial))


def diagrama(grafo, historial: list[str]) -> None:
    st.caption("Verde: nodos recorridos en esta conversación. Naranja: el último. "
               "Los números en las flechas son el orden de los pasos; punteadas, las ramas condicionales.")
    st.graphviz_chart(dot_del_recorrido(grafo, historial), width="stretch")
    with st.expander("Código Mermaid (draw_mermaid)"):
        st.code(mermaid_con_visitados(grafo, historial), language="text")


def estado(valores: dict) -> None:
    st.caption("`EstadoAgente` completo, tal como lo guarda el checkpointer (nunca incluye el token).")
    st.json(valores)
