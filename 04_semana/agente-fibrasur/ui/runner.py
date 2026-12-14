"""Corre el agente para la UI: mismo `iniciar` / `reanudar` de siempre, pero anotando la traza paso a paso.

También el puente con Streamlit: Streamlit re-ejecuta el script en cada clic, pero el agente (async) necesita
UN solo event loop vivo. `crear_bucle` lo deja corriendo en un hilo de fondo y `ejecutar` le manda corrutinas.
"""
import asyncio
import threading

from agente.app import Agente, iniciar, reanudar

from .traza import Registro


async def iniciar_con_traza(agente: Agente, registro: Registro, thread_id: str, consulta: str) -> dict:
    registro.empezar_turno(consulta)
    return await iniciar(agente, thread_id, consulta, al_actualizar=registro.al_actualizar)


async def reanudar_con_traza(agente: Agente, registro: Registro, thread_id: str, decision) -> dict:
    registro.reiniciar_marca()  # la pausa humana no cuenta como duración del nodo
    return await reanudar(agente, thread_id, decision, al_actualizar=registro.al_actualizar)


async def estado_de(agente: Agente, thread_id: str) -> dict:
    """El `EstadoAgente` completo de la conversación (lo que guarda el checkpointer)."""
    foto = await agente.grafo.aget_state({"configurable": {"thread_id": thread_id}})
    return dict(foto.values)


def crear_bucle() -> asyncio.AbstractEventLoop:
    bucle = asyncio.new_event_loop()
    threading.Thread(target=bucle.run_forever, daemon=True, name="bucle-agente").start()
    return bucle


def ejecutar(bucle: asyncio.AbstractEventLoop, corrutina, timeout: float = 120):
    """Corre la corrutina en el bucle de fondo y espera el resultado (nunca `asyncio.run` por clic)."""
    return asyncio.run_coroutine_threadsafe(corrutina, bucle).result(timeout)
