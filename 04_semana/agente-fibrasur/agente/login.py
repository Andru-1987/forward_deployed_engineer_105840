"""Login OAuth2 (client_credentials) contra la API de FibraSur.

Vive en la capa de la APLICACIÓN (el agente), no en el MCP ni en el LLM: simula el SSO.
Los secretos de abajo son SOLO de demostración (coinciden con migrations/001_init.sql).
"""
import os

import httpx

API_URL = os.getenv("API_URL", "http://localhost:8080")


def obtener_token(rol: str, api_url: str = API_URL) -> str:
    r = httpx.post(
        f"{api_url}/oauth/token",
        data={"grant_type": "client_credentials", "client_id": f"fibrasur-{rol}", "client_secret": f"{rol}-secret"},
        timeout=5,
    )
    r.raise_for_status()
    return r.json()["access_token"]
