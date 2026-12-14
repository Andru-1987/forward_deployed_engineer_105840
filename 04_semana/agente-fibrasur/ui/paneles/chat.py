"""Panel de chat: la conversación con el agente. Debajo de cada respuesta, sus tokens y llamadas."""
import streamlit as st

from ui import uso


def historial(mensajes: list[dict]) -> None:
    for m in mensajes:
        with st.chat_message("user" if m["rol"] == "usuario" else "assistant"):
            st.write(m["contenido"])
            if m.get("uso"):
                st.caption(uso.texto_resumen(m["uso"]))
