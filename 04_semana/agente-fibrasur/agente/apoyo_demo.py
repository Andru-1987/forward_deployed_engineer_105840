"""Utilidades de DEMO y de tests (no las usa el agente): cliente admin, token vencido, servidor MCP HTTP.

Las comparten `escenarios.py` y los tests de integración. Todo acá es solo para la clase:
el secreto JWT es el de demostración de docker-compose.yml.
"""
import base64
import hashlib
import hmac
import json
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import httpx

from .login import API_URL, obtener_token

RAIZ = Path(__file__).resolve().parent.parent  # carpeta agente-fibrasur
SECRETO_DEMO = "secreto-de-demo-cambiar-en-serio"  # JWT_SECRET de docker-compose.yml (solo demo)
IDS_SEED = (1, 2, 3)  # los tickets del seed: jamás se borran


def admin() -> httpx.Client:
    """Cliente HTTP directo contra la API con token de admin (preparar y limpiar datos, no es el agente)."""
    return httpx.Client(base_url=API_URL, headers={"Authorization": f"Bearer {obtener_token('admin', API_URL)}"},
                        timeout=5)


def ids_de_tickets() -> set[int]:
    with admin() as api:
        return {t["id"] for t in api.get("/tickets").json()}


@contextmanager
def tickets_nuevos_se_borran():
    """Todo ticket creado dentro del bloque se borra al salir (aunque haya un error). Nunca los del seed."""
    antes = ids_de_tickets()
    try:
        yield
    finally:
        with admin() as api:
            for t in api.get("/tickets").json():
                if t["id"] not in antes and t["id"] not in IDS_SEED:
                    api.delete(f"/tickets/{t['id']}").raise_for_status()


# --- Token vencido (escenario 7a): se firma con el secreto de DEMO, solo stdlib ---------------
def _b64(datos: bytes) -> str:
    return base64.urlsafe_b64encode(datos).rstrip(b"=").decode()


def token_vencido(rol: str) -> str:
    """Toma los claims de un token real y lo vuelve a firmar (HS256) con `exp` en el pasado."""
    claims = json.loads(base64.urlsafe_b64decode(obtener_token(rol, API_URL).split(".")[1] + "=="))
    claims["iat"], claims["exp"] = int(time.time()) - 600, int(time.time()) - 300
    cuerpo = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()) + "." + _b64(json.dumps(claims).encode())
    firma = hmac.new(SECRETO_DEMO.encode(), cuerpo.encode(), hashlib.sha256).digest()
    return cuerpo + "." + _b64(firma)


# --- Servidor MCP por streamable HTTP en un puerto libre ------------------------------------
def puerto_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextmanager
def servidor_mcp_http():
    """Levanta `mcp_server` con --transport http, devuelve su URL y lo apaga al salir."""
    puerto = puerto_libre()
    # Se deja un API_TOKEN de admin en el entorno A PROPÓSITO: en HTTP NO debe usarse (el token va en el header).
    env = {**os.environ, "API_URL": API_URL, "API_TOKEN": obtener_token("admin", API_URL)}
    proc = subprocess.Popen(
        [sys.executable, "-m", "mcp_server.server", "--transport", "http", "--port", str(puerto)],
        cwd=RAIZ, env=env, stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", puerto), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError("El servidor MCP HTTP no arrancó")
        yield f"http://127.0.0.1:{puerto}/mcp"
    finally:
        proc.terminate()
        proc.wait(timeout=5)
