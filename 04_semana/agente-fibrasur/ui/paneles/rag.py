"""Paso `rag` de la línea de tiempo: qué se buscó, con qué rol se filtró y qué fragmentos volvieron."""
import streamlit as st


def render(e, i: int) -> None:
    for d in (x for x in e.datos.get("detalle", []) if x["tipo"] == "rag"):
        st.markdown(f"**Consulta:** {d['consulta']}")
        if d["error"]:
            st.error(d["error"])
            continue
        t = d["traza"]
        if t:
            st.markdown(f"**Rol que filtró:** `{t['rol']}` (usuario {d['usuario']}) · "
                        f"{t['visibles']} de {t['total']} fragmentos visibles")
            if t["docs_excluidos"]:
                st.caption("Documentos que este rol NO puede ver: " + ", ".join(t["docs_excluidos"]))
        st.markdown(f"**Fragmentos que llegaron al agente** ({d['ms']:.0f} ms)")
        for f in d["fragmentos"]:
            st.markdown(f"- `{f['documento']}` #{f['fragmento_id']}: {f['texto']}")
        if not d["fragmentos"]:
            st.write("La búsqueda no devolvió fragmentos.")
        if t:
            st.markdown("**Cómo se ordenó**")
            vectorial, lexica, rrf = st.tabs(["Vectorial", "Léxica (BM25)", "RRF (fusión)"])
            vectorial.dataframe(t["vectorial"])
            lexica.dataframe(t["lexica"])
            rrf.dataframe(t["rrf"])
