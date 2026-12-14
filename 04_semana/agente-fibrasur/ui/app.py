"""UI del agente FibraSur: chat a la izquierda y, a la derecha, cada paso que da el agente (decisión, RAG, MCP,
aprobación humana).

    uv run --group ui streamlit run ui/app.py        # o: task ui

Streamlit re-ejecuta este script en cada clic. Por eso el agente (con su MemorySaver) vive en
`st.session_state` y todo lo async corre en UN event loop de fondo (`st.cache_resource`).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # raíz del proyecto: `agente` y `ui`

import streamlit as st  # noqa: E402

from agente.config import cargar_config  # noqa: E402
from ui import fabrica, servicios, uso  # noqa: E402
from ui.paneles import chat, decision, grafo, mcp  # noqa: E402
from ui.runner import crear_bucle, ejecutar, estado_de, iniciar_con_traza, reanudar_con_traza  # noqa: E402

st.set_page_config(page_title="Agente FibraSur", layout="wide")


@st.cache_resource
def bucle():
    return crear_bucle()  # un solo event loop para toda la app (nunca asyncio.run por clic)


def barra_lateral(cfg) -> tuple[str, str, str, str]:
    with st.sidebar:
        st.header("Agente FibraSur")
        usuarios = servicios.usuarios_disponibles()
        usuario = st.selectbox("Usuario", list(usuarios), format_func=lambda u: f"{u} ({usuarios[u]})")
        decisor = st.radio("Decisor", ["reglas", "llm"], format_func=lambda d: {"reglas": "Reglas", "llm": "LLM (Groq)"}[d])
        transporte = st.radio("Transporte MCP", ["stdio", "http"], index=["stdio", "http"].index(cfg.mcp_transporte))
        chequeos_rag = servicios.estado_rag()
        rag_listo = all(c.ok for c in chequeos_rag)
        rag = st.radio("RAG", ["real", "demo"], index=["real", "demo"].index(fabrica.rag_por_defecto(rag_listo)))
        if st.button("Nueva conversación"):
            st.session_state.nueva = st.session_state.get("nueva", 0) + 1
        st.subheader("Servicios")
        for nombre, ok, detalle in servicios.estado_servicios(cfg, transporte):
            st.markdown(f"{'OK' if ok else 'NO'} · **{nombre}**")
            st.caption(detalle)
        st.subheader("RAG (Semana 3)")
        if not rag_listo:
            st.warning("El RAG real no está listo: corré `task rag` (instala dependencias e ingesta los "
                       "documentos con Cohere) y recargá la página. Mientras tanto, usá el RAG demo.")
        for c in chequeos_rag:
            st.markdown(f"{'OK' if c.ok else 'NO'} · **{c.nombre}**")
            st.caption(c.detalle)
        st.subheader("Uso por usuario")
        totales = uso.totales_por_usuario(uso.RUTA_USO)
        if totales:
            st.dataframe([{"usuario": u, **t} for u, t in sorted(totales.items())], hide_index=True)
            st.caption(f"Acumulado en {uso.RUTA_USO.name} (una línea por respuesta).")
        else:
            st.caption("Todavía no hay respuestas registradas.")
    return usuario, decisor, transporte, rag


def reiniciar_si_cambio(clave: tuple) -> None:
    """Cambiar usuario, decisor, transporte o RAG (o pedir una conversación nueva) arma un agente nuevo."""
    if st.session_state.get("clave") != clave:
        st.session_state.update(clave=clave, sesion=None, mensajes=[], pendiente=None, decision_humana=None)


def asegurar_sesion(cfg, clave: tuple):
    if st.session_state.sesion is None:
        usuario, decisor, transporte, rag, nueva = clave
        thread_id = f"ui-{usuario}-{nueva}"
        st.session_state.sesion = ejecutar(bucle(), fabrica.crear_sesion(usuario, decisor, transporte, rag, cfg, thread_id))
    return st.session_state.sesion


def aplicar(r: dict, sesion, clave: tuple) -> None:
    """Resultado de iniciar/reanudar: o el grafo quedó pausado (tarjeta de aprobación) o hay respuesta final.
    Con la respuesta final se suman los tokens y llamadas del turno y se guardan en datos/uso.jsonl."""
    st.session_state.pendiente = r["interrupcion"] if r["pausado"] else None
    if not r["pausado"]:
        eventos = sesion.registro.eventos_del_turno()
        resumen = uso.resumen_turno(eventos)
        st.session_state.mensajes.append({"rol": "agente", "contenido": r["respuesta"], "uso": resumen})
        usuario, decisor, _transporte, rag, _nueva = clave
        pregunta = eventos[0].datos.get("texto", "") if eventos else ""
        uso.registrar(usuario, sesion.thread_id, pregunta, resumen, decisor=decisor, rag=rag, ruta=uso.RUTA_USO)


def main() -> None:
    cfg = cargar_config()
    usuario, decisor, transporte, rag = barra_lateral(cfg)
    clave = (usuario, decisor, transporte, rag, st.session_state.get("nueva", 0))
    reiniciar_si_cambio(clave)

    pendiente, tarea = st.session_state.pendiente, None
    pregunta = st.chat_input("Escribí tu consulta (p. ej. ¿Qué tickets tiene el cliente 2?)", disabled=pendiente is not None)
    if pregunta:
        st.session_state.mensajes.append({"rol": "usuario", "contenido": pregunta})
        tarea = ("iniciar", pregunta)
    elif st.session_state.decision_humana:
        tarea = ("reanudar", st.session_state.decision_humana)

    izquierda, derecha = st.columns(2)
    with izquierda:
        st.subheader("Conversación")
        chat.historial(st.session_state.mensajes)
        if pendiente:
            decision.tarjeta_aprobacion(pendiente, deshabilitado=st.session_state.decision_humana is not None)
        if "error" in st.session_state:
            st.error(st.session_state.pop("error"))
    sesion = st.session_state.sesion
    with derecha:
        pasos, diagrama, catalogo, estado = st.tabs(["Paso a paso", "Grafo", "Catálogo MCP", "Estado"])
        with pasos:
            decision.linea_tiempo(sesion.registro.eventos if sesion else [])
        valores = ejecutar(bucle(), estado_de(sesion.agente, sesion.thread_id)) if sesion else {}
        with diagrama:
            if sesion:
                grafo.diagrama(sesion.agente.grafo, valores.get("historial", []))
            else:
                st.info("El diagrama aparece con la primera consulta.")
        with catalogo:
            if sesion:
                mcp.catalogo(sesion.mcp)
            else:
                st.info("El catálogo se carga al conectar con el servidor MCP (primera consulta).")
        with estado:
            grafo.estado(valores) if sesion else st.info("Todavía no hay estado.")

    if tarea:  # recién ahora, con la pantalla ya dibujada (botones deshabilitados), se corre el agente
        try:
            with st.spinner("El agente está trabajando..."):
                sesion = asegurar_sesion(cfg, clave)
                if tarea[0] == "iniciar":
                    r = ejecutar(bucle(), iniciar_con_traza(sesion.agente, sesion.registro, sesion.thread_id, tarea[1]))
                else:
                    r = ejecutar(bucle(), reanudar_con_traza(sesion.agente, sesion.registro, sesion.thread_id, tarea[1]))
            aplicar(r, sesion, clave)
        except Exception as e:  # API caída, sin clave de Groq, usuario sin rol...: se muestra, no se rompe la app
            st.session_state.error = f"{type(e).__name__}: {e}"
        st.session_state.decision_humana = None
        st.rerun()


main()
