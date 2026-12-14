"""Pasos `mcp_leer` / `mcp_escribir` de la línea de tiempo."""
import streamlit as st


def render(e, i: int) -> None:
    st.json(e.datos)
