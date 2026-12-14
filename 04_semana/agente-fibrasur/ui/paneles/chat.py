"""Panel de chat: la conversación con el agente."""
import streamlit as st


def historial(mensajes: list[dict]) -> None:
    for m in mensajes:
        with st.chat_message("user" if m["rol"] == "usuario" else "assistant"):
            st.write(m["contenido"])
