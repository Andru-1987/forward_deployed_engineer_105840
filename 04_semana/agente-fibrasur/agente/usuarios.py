"""Quién es quién: usuario -> rol, con la MISMA tabla que usa el RAG de la Semana 3.

Se lee `[usuarios]` de 03_semana/rag-tiendasur/config.toml con `tomllib` (stdlib).
No se importa el paquete `rag` a propósito: arrastra dependencias pesadas (chromadb, cohere)
que acá no hacen falta. La app usa el rol para pedir el token: `obtener_token(rol_de(usuario))`.
"""
import tomllib
from pathlib import Path

RUTA_CONFIG = Path(__file__).resolve().parents[3] / "03_semana" / "rag-tiendasur" / "config.toml"


def rol_de(usuario: str, ruta: Path = RUTA_CONFIG) -> str:
    with open(ruta, "rb") as f:
        usuarios = tomllib.load(f)["usuarios"]
    if usuario not in usuarios:  # sin rol no hay token: mejor fallar que adivinar
        raise PermissionError(f"Usuario desconocido: '{usuario}'. Sin rol no hay acceso a la API.")
    return usuarios[usuario]
