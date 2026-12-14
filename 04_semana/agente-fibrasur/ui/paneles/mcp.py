"""Pasos `mcp_leer` / `mcp_escribir` de la línea de tiempo y el catálogo de tools del servidor MCP."""
import streamlit as st


def render(e, i: int) -> None:
    escritura = e.nodo == "mcp_escribir"
    for d in (x for x in e.datos.get("detalle", []) if x["tipo"] == "mcp"):
        st.markdown(f"**Tool:** `{d['tool']}` ({'escritura, aprobada por una persona' if escritura else 'solo lectura'}) "
                    f"· {d['ms']:.0f} ms")
        st.markdown("**Argumentos enviados**")
        st.json(d["args"])
        if d["error"]:
            st.error(f"[{d['error']['codigo']}] {d['error']['mensaje']}")
        else:
            st.markdown("**Respuesta de la API (vía MCP)**")
            st.json(d["respuesta"])
    if not e.datos.get("detalle"):  # el nodo no llegó a llamar al MCP (p. ej. tool no permitida): lo dice el grafo
        st.write(e.datos.get("motivo") or "Este paso no llamó al servidor MCP.")
    elif e.datos.get("camino") == "derivar":
        st.warning(e.datos.get("motivo", ""))


def catalogo(mcp) -> None:
    """Lo que publica el servidor en `tools/list`: es lo único que el decisor con LLM conoce."""
    st.caption("Las tools sin `readOnlyHint` claro no aparecen: ni se leen ni se escriben.")
    st.dataframe([{"tool": t["name"], "tipo": "lectura" if t["solo_lectura"] else "escritura (requiere aprobación)",
                   "parámetros": ", ".join(t["parametros"]), "descripción": t["description"]}
                  for t in mcp.catalogo()], hide_index=True)
