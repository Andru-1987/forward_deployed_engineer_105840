"""La traza de un turno del agente: qué hizo cada nodo del grafo y cada pieza que tocó (RAG, MCP, LLM).

Dos fuentes se combinan en un `Registro`:
- los WRAPPERS (`con_traza_rag`, `con_traza_mcp`, `con_traza_llm`) envuelven las funciones que el grafo
  ya recibe por inyección y anotan "detalle" (qué se consultó, qué se devolvió, cuánto tardó);
- `Registro.al_actualizar` recibe lo que va emitiendo el grafo (`astream(stream_mode="updates")`) y
  convierte cada nodo terminado en un `Evento`, adjuntándole el detalle que ocurrió dentro de ese nodo.

Nada de esto decide ni valida: solo observa. Las reglas de seguridad siguen en el grafo.
"""
import dataclasses
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from agente.mcp_cliente import ErrorHerramienta

# nodo del grafo -> tipo de evento (la UI elige cómo dibujarlo según el tipo)
TIPOS = {"decidir": "decision", "rag": "rag", "mcp_leer": "mcp", "mcp_escribir": "mcp",
         "pedir_aprobacion": "aprobacion", "responder": "final", "derivar": "final", "limite": "final"}
CLAVES_DEL_NODO = ("camino", "motivo", "accion", "pasos", "respuesta")  # lo que se copia de la actualización


@dataclass
class Evento:
    nodo: str     # "decidir", "rag", "mcp_leer", ... ("usuario" para la pregunta)
    tipo: str     # "pregunta" | "decision" | "rag" | "mcp" | "aprobacion" | "final"
    datos: dict   # lo que cambió el nodo + "detalle": lo que pasó adentro (RAG, MCP, LLM)
    ms: float     # cuánto tardó el nodo (desde el evento anterior)


@dataclass
class Registro:
    eventos: list[Evento] = field(default_factory=list)  # toda la conversación, en orden
    _detalle: list[dict] = field(default_factory=list)   # lo que anotaron los wrappers del nodo en curso
    _marca: float = field(default_factory=time.perf_counter)

    def detalle(self, tipo: str, ms: float, **datos) -> None:
        self._detalle.append({"tipo": tipo, "ms": ms, **datos})

    def uso(self, proveedor: str, modelo: str, tokens_entrada: int, tokens_salida: int = 0) -> None:
        """Tokens de UNA llamada a un modelo ("groq" decide, "cohere" embebe): queda en el nodo en curso."""
        self.detalle("tokens", 0.0, proveedor=proveedor, modelo=modelo, tokens_entrada=tokens_entrada,
                     tokens_salida=tokens_salida)

    def eventos_del_turno(self) -> list[Evento]:
        """Los eventos desde la última pregunta (incluye lo que pasó después de una aprobación)."""
        for i in range(len(self.eventos) - 1, -1, -1):
            if self.eventos[i].tipo == "pregunta":
                return self.eventos[i:]
        return list(self.eventos)

    def empezar_turno(self, pregunta: str) -> None:
        self._detalle.clear()
        self.eventos.append(Evento("usuario", "pregunta", {"texto": pregunta}, 0.0))
        self._marca = time.perf_counter()

    def reiniciar_marca(self) -> None:
        self._marca = time.perf_counter()

    def al_actualizar(self, actualizacion: dict) -> None:
        """Un paso del grafo: `{nodo: cambios}` o `{"__interrupt__": (Interrupt, ...)}` cuando pausa."""
        for nodo, cambios in actualizacion.items():
            ahora = time.perf_counter()
            ms, self._marca = (ahora - self._marca) * 1000, ahora
            if nodo == "__interrupt__":  # el nodo pedir_aprobacion se pausó: todavía no terminó
                datos = {"estado": "pendiente", "propuesta": cambios[0].value}
                self.eventos.append(Evento("pedir_aprobacion", "aprobacion", datos, ms))
                continue
            datos = {k: cambios[k] for k in CLAVES_DEL_NODO if k in (cambios or {})}
            datos["detalle"], self._detalle = self._detalle, []
            self.eventos.append(Evento(nodo, TIPOS.get(nodo, "final"), datos, ms))


def _ms(desde: float) -> float:
    return (time.perf_counter() - desde) * 1000


def con_traza_rag(buscar, registro: Registro):
    """`buscar(consulta, usuario)` devuelve fragmentos, o `(fragmentos, Traza)` (ver `buscar_documentos_con_traza`).
    El wrapper siempre devuelve solo los fragmentos, que es lo que espera el grafo."""

    def buscar_docs(consulta: str, usuario: str) -> list[dict]:
        t0 = time.perf_counter()
        try:
            resultado = buscar(consulta, usuario)
        except Exception as e:  # se anota y se relanza: el grafo decide qué hacer (derivar)
            registro.detalle("rag", _ms(t0), consulta=consulta, usuario=usuario, fragmentos=[], traza=None,
                             error=f"{type(e).__name__}: {e}")
            raise
        fragmentos, traza = resultado if isinstance(resultado, tuple) else (resultado, None)
        if dataclasses.is_dataclass(traza):
            traza = {k: v for k, v in dataclasses.asdict(traza).items() if k != "resultados"}  # ya están en fragmentos
        registro.detalle("rag", _ms(t0), consulta=consulta, usuario=usuario, fragmentos=fragmentos, traza=traza,
                         error=None)
        return fragmentos

    return buscar_docs


def con_traza_mcp(llamar: Callable[[str, dict], Awaitable[dict]], registro: Registro):
    async def llamar_mcp(nombre: str, args: dict) -> dict:
        t0 = time.perf_counter()
        try:
            datos = await llamar(nombre, args)
        except ErrorHerramienta as e:
            registro.detalle("mcp", _ms(t0), tool=nombre, args=args, respuesta=None,
                             error={"codigo": e.codigo, "mensaje": e.mensaje})
            raise
        except Exception as e:
            registro.detalle("mcp", _ms(t0), tool=nombre, args=args, respuesta=None,
                             error={"codigo": type(e).__name__, "mensaje": str(e)})
            raise
        registro.detalle("mcp", _ms(t0), tool=nombre, args=args, respuesta=datos, error=None)
        return datos

    return llamar_mcp


def con_traza_llm(llm: Callable[[list[dict]], str], registro: Registro):
    """Anota los mensajes que recibió el modelo y su salida CRUDA (antes de validarla con Pydantic)."""

    def llamar(mensajes: list[dict]) -> str:
        t0 = time.perf_counter()
        salida = llm(mensajes)
        registro.detalle("llm", _ms(t0), mensajes=mensajes, salida=salida)
        return salida

    return llamar
