"""El LLM real: Groq (chat completions en modo JSON). Lo usa `decisor_llm.py` para DECIDIR, nada más.

    llamar = llm_groq()                      # lee GROQ_API_KEY del entorno o de agente-fibrasur/.env
    texto = llamar([{"role": "system", "content": "..."}, {"role": "user", "content": "..."}])

La clave se lee recién al llamar a `llm_groq()` (en la app), nunca al importar ni en los tests.
Nunca se imprime ni se guarda en el estado del grafo: vive solo dentro del cliente de Groq.
El `.env` de esta carpeta está en .gitignore: no se sube al repo.
"""
import os
from pathlib import Path
from typing import Callable

from dotenv import dotenv_values

RUTA_ENV = Path(__file__).resolve().parent.parent / ".env"  # agente-fibrasur/.env (git-ignorado)
MODELO = "openai/gpt-oss-120b"

Llm = Callable[[list[dict]], str]  # mensajes [{"role", "content"}] -> texto (un JSON, se espera)


def _clave_groq(api_key: str | None) -> str:
    clave = api_key or os.getenv("GROQ_API_KEY") or ""
    if not clave and RUTA_ENV.exists():
        clave = dotenv_values(RUTA_ENV).get("GROQ_API_KEY") or ""
    if not clave:
        raise RuntimeError(f"Falta GROQ_API_KEY: exportala en el entorno o ponela en {RUTA_ENV} "
                           f"(ese archivo está en .gitignore). Sin clave, usá --decisor reglas.")
    return clave


def llm_groq(modelo: str = MODELO, api_key: str | None = None, temperatura: float = 0.0,
             al_usar: Callable[[dict], None] | None = None) -> Llm:
    """`al_usar` (opcional): recibe `{"modelo", "tokens_entrada", "tokens_salida"}` después de cada llamada
    (la UI lo usa para contar tokens por respuesta y por usuario). Sin él, nada cambia."""
    from groq import Groq  # import perezoso: sin Groq instalado el resto del agente funciona igual

    cliente = Groq(api_key=_clave_groq(api_key))

    def llamar(mensajes: list[dict]) -> str:
        r = cliente.chat.completions.create(
            model=modelo, messages=mensajes, temperature=temperatura,
            response_format={"type": "json_object"},  # modo JSON: igual se valida con Pydantic después
        )
        if al_usar is not None and r.usage is not None:
            al_usar({"modelo": modelo, "tokens_entrada": r.usage.prompt_tokens, "tokens_salida": r.usage.completion_tokens})
        return r.choices[0].message.content or ""

    return llamar
