"""Paso `rag` de la línea de tiempo."""
import streamlit as st


def render(e, i: int) -> None:
    st.json(e.datos)
