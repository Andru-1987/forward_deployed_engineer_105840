# Semana 4 — Agentes y MCP (versión reforzada)

> Idea central: **ni determinismo rígido ni autonomía sin frenos.** El objetivo es una arquitectura donde el LLM decide, pero el grafo controla el flujo, limita los pasos y frena antes de escribir.

LangGraph y el SDK de MCP cambian rápido, así que reverificá versiones antes de dictar la clase.

---

## 1. Objetivos

Al terminar el módulo vas a poder:

1. **Orquestar** un agente con estado en LangGraph (nodos, aristas, estado compartido y límite de pasos).
2. **Persistir** conversaciones con Checkpointers y `thread_id` para reanudar, auditar y tolerar fallos.
3. **Frenar acciones críticas** con Human-in-the-Loop (`interrupt` + `Command(resume=...)`).
4. **Construir y consumir un servidor MCP** con herramientas tipadas, separando la decisión del agente de los conectores al sistema del cliente.
5. **Integrar el RAG de la Semana 3** como una herramienta más del ciclo de razonamiento.

---

## 2. Arquitectura: mente, manos y freno

```
START -> decidir -> [ buscar | ejecutar | pedir_aprobacion | responder | limite ] -> ...
            ^                     |
            +---------------------+   (bucle acotado por MAX_PASOS)
```

| Pieza | Rol | Tecnología |
|---|---|---|
| **Mente** | Decide el próximo paso, mantiene el estado y corta al llegar a `MAX_PASOS` | LangGraph |
| **Sentidos y manos** | Buscan documentos (RAG con permisos) y leen/escriben en el sistema del cliente | `buscar_documentos` + servidor MCP |
| **Freno** | Persiste el estado, pausa antes de escribir y espera aprobación humana | Checkpointer + `interrupt` |

**Refuerzo — dos límites, dos capas.** `MAX_PASOS` es una regla de negocio que vive en tu estado y en tus aristas. `recursion_limit` es la red de seguridad del propio runtime. Se complementan: el primero corta con un mensaje útil para el usuario, el segundo evita que un error de routing consuma recursos sin fin.

> En la Semana 5 el sistema simulado detrás del MCP se reemplaza por una API legacy con OAuth2 **sin cambiar el contrato del servidor**.

---

## 3. Conceptos clave

### 3.1 Grafo de estados (LangGraph)
- **Nodos:** funciones o llamadas al modelo.
- **Aristas (edges):** transiciones fijas o condicionales.
- **Estado compartido:** memoria tipada que recorre todo el flujo.
- **Por qué importa:** modela procesos reales con ciclos acotados, y permite validar con Pydantic cada bifurcación para que una salida inesperada del LLM no rompa el runtime.

**Refuerzo**
- **Idea en una línea:** el grafo es un mapa de rutas y el estado es la mochila que lleva el agente en cada parada.
- **Ejemplo sencillo:** un trámite en ventanilla. Cada ventanilla es un nodo, el sello que recibís en cada una es el estado, y el empleado que te dice "andá a la 3" es la arista condicional.
- **Cómo funciona por dentro:** el límite de recursión detiene la ejecución y lanza `GraphRecursionError` si el flujo supera una cantidad de pasos antes de llegar al final. Ese contador mide supersteps (un paso por cada lote de nodos ejecutados), no iteraciones de tu bucle. Por eso un grafo que no hace ciclos también puede toparse con el límite si es largo.
- **Qué hay de nuevo o distinto:** el valor por defecto es objeto de confusión. Un análisis con langgraph 1.2.24 reporta 25 en JavaScript y 10007 en Python, mientras que otras guías indican 25 como valor por defecto. Las fuentes no coinciden, así que no dependas del default: fijalo vos.
- **Tips prácticos:**
  - `recursion_limit` es una clave de primer nivel del config; si la ponés dentro de `configurable`, se ignora.
  - Cada interacción con una herramienta consume dos pasos del grafo, por lo que con el límite de 25 se llega al error tras unas 12 iteraciones. Dimensioná `MAX_PASOS` con ese costo en mente.
  - El router debe devolver siempre un valor presente en el mapa de rutas; si no, el grafo falla.
- **Errores comunes:** subir `recursion_limit` a 1000 "para que no falle". Eso tapa el síntoma; el bucle sigue mal diseñado.
- **Confianza:** Alta en el concepto, Media en el valor por defecto en Python (fuentes en conflicto).

### 3.2 Persistencia, Checkpointers y Time Travel
- **Qué es:** LangGraph guarda una instantánea del estado después de cada nodo, indexada por `thread_id`.
- **Por qué importa:** la sesión sobrevive a fallas de red, reinicios o esperas de aprobación, y permite revisar el estado paso a paso para entender por qué el agente eligió una herramienta.

**Refuerzo**
- **Idea en una línea:** un checkpointer es el "guardar partida" del agente, y `thread_id` es el nombre de la partida.
- **Ejemplo sencillo:** un videojuego con varias partidas guardadas. Si abrís la partida "cliente-42", seguís donde dejaste; si abrís "cliente-99", empezás de cero.
- **Cómo funciona por dentro:** matiz sobre el texto base. Un checkpointer guarda una instantánea por *super-step*, organizada en hilos (threads), no necesariamente por cada nodo. Solo se puede reanudar desde un límite de super-step.
- **Qué hay de nuevo o distinto:**
  - Reusar un `thread_id` aplica el nuevo input con los reducers del estado y no borra el hilo; para empezar de cero se usa otro `thread_id`.
  - El replay reejecuta los nodos posteriores al checkpoint, incluidas llamadas a LLM, a APIs e interrupts, que siempre se disparan de nuevo. Time travel no es solo "mirar": también reejecuta.
  - `get_state_history` requiere un `thread_id` y solo devuelve el historial de ese hilo.
- **Tips prácticos:** en producción hay que usar un checkpointer persistente, por ejemplo respaldado por base de datos. `MemorySaver` sirve para clase y pruebas, porque se pierde al reiniciar el proceso. Tu stack ya usa PostgreSQL (Semana 3), así que `PostgresSaver` es el siguiente paso natural.
- **Errores comunes:** olvidar el `thread_id` en el config. El agente "no recuerda" y no hay error visible.
- **Confianza:** Alta.

### 3.3 Human-in-the-Loop
- **Qué es:** `interrupt()` suspende el nodo, expone la acción propuesta y espera `Command(resume=...)`.
- **Por qué importa:** el agente puede **leer** libremente, pero nunca **escribir** (reembolsos, registros financieros, bases de datos) sin una autorización trazable.

**Refuerzo**
- **Idea en una línea:** el agente levanta la mano, muestra qué quiere hacer y espera que un humano diga sí o no.
- **Ejemplo sencillo:** un cajero que, antes de autorizar un reembolso grande, llama al supervisor y no toca la caja hasta recibir su visto bueno.
- **Cómo funciona por dentro:**
  - Al dispararse un interrupt, LangGraph guarda el estado con su capa de persistencia y espera indefinidamente hasta que se reanude.
  - El interrupt pausa lanzando una excepción especial.
  - Al reanudar, el nodo vuelve a ejecutarse desde su inicio, así que el código previo al `interrupt` corre otra vez.
- **Qué hay de nuevo o distinto:** `interrupt` acepta un `response_schema` (Pydantic, TypedDict o dataclass) que valida lo que se envía al reanudar; requiere langgraph>=1.2.12. Esto refuerza tu criterio de "autorización trazable" porque una aprobación mal formada se rechaza.
- **Tips prácticos:**
  - Todo lo que esté antes del `interrupt` debe ser puro, sin efectos secundarios.
  - `Command(resume=...)` es el único patrón de `Command` pensado como entrada de `invoke`; para seguir una conversación se pasa un dict normal.
  - El matching de interrupts dentro de un nodo es por índice, así que no hay que reordenarlos ni omitirlos condicionalmente.
- **Errores comunes:**
  - Envolver `interrupt` en un `try/except` genérico captura la excepción de pausa y rompe el mecanismo.
  - Meter `interrupt` en un `while True` hace que cada reanudación repita todas las iteraciones anteriores. La alternativa es guardar el error en el estado y volver al nodo con una arista condicional.
- **Confianza:** Alta.

### 3.4 Model Context Protocol (MCP)
- **Qué es:** estándar cliente-servidor para que una app de IA descubra y ejecute herramientas, recursos y prompts de sistemas externos.
- **Transportes:** `stdio` (procesos locales) o `SSE` (HTTP remoto).
- **Por qué importa:** evita integraciones ad-hoc frágiles, **mantiene las credenciales dentro del servidor** (el LLM nunca las ve) y expone esquemas JSON tipados.

| Paso | Mensaje | Qué pasa |
|---|---|---|
| 1 | `initialize` | Handshake de capacidades |
| 2 | `tools/list` | El servidor devuelve los esquemas tipados de sus herramientas |
| 3 | `tools/call` | El cliente invoca una herramienta con argumentos validados |

**Refuerzo**
- **Idea en una línea:** MCP es un enchufe universal: cualquier cliente compatible usa cualquier servidor compatible sin cableado propio.
- **Ejemplo sencillo:** un enchufe USB-C. Da igual el dispositivo; el puerto y el protocolo son los mismos.
- **Qué hay de nuevo o distinto (corrección importante):**
  - **Transportes.** La especificación define dos transportes estándar: stdio y Streamable HTTP. Streamable HTTP reemplaza al transporte HTTP+SSE de la versión 2024-11-05. Por eso conviene decir "stdio o **Streamable HTTP**" y tratar `SSE` como legado. SSE sigue existiendo dentro de Streamable HTTP, solo como mecanismo opcional de streaming.
  - **Ciclo de vida.** Falta un paso en la tabla. Tras `initialize`, el cliente debe enviar la notificación `notifications/initialized` para empezar la operación normal. Con HTTP, el cliente incluye además la cabecera `MCP-Protocol-Version` en las requests siguientes.
  - **Sesiones HTTP.** El servidor puede asignar un `Mcp-Session-Id` en la respuesta de inicialización y el cliente debe reenviarlo después.
- **Cómo funciona por dentro (seguridad):**
  - Los servidores deben validar la cabecera `Origin` para prevenir ataques de DNS rebinding.
  - **Anotaciones de herramientas:** `readOnlyHint` indica que la herramienta solo lee, y `destructiveHint` que puede causar cambios permanentes. Sin anotaciones, la herramienta se asume potencialmente destructiva.
  - **Límite:** las anotaciones son pistas, no control de acceso; no todos los clientes las respetan. El freno real sigue siendo tu `interrupt`.
- **Tips prácticos:**
  - En el SDK de Python los type hints son el contrato: si el cliente manda `"limit": "ten"`, se rechaza antes de ejecutar tu función.
  - Los constraints de Pydantic (`Field`) también se validan antes de ejecutar la función.
  - Una buena prueba de granularidad: si el resultado de una tool solo sirve tras llamar a otras dos, replanteá el diseño.
- **Errores comunes:** marcar como `readOnlyHint` una tool que escribe. El cliente puede saltarse la confirmación.
- **Confianza:** Alta en transportes y ciclo de vida (especificación oficial), Media en el uso de anotaciones como guardrail.

---

## 4. Demo: grafo con aprobación humana y límite de pasos

El código de la demo se mantiene tal cual. Los refuerzos para la clase:

- **Qué observar en `nodo_ejecutar`:** al reanudar, el nodo se reejecuta desde el inicio. Funciona porque lo único previo al `interrupt` es leer el estado, sin escribir nada.
- **Qué demuestra el caso "Aprobado":** que `thread_id` es la clave de reanudación y que el checkpointer es lo que hace posible la pausa.
- **Qué demuestra "Límite":** la regla de negocio (`MAX_PASOS`) corta antes que el `recursion_limit` del runtime. Verificá que el número de supersteps de tu camino más largo cabe en el límite configurado.
- **Para ampliar en clase:** pedí que lean `app.get_state_history(cfg)` del hilo `cliente-42` y expliquen cada snapshot (ver ejercicio 2).

---

## 5. Puntos de verificación

| Pregunta | Respuesta esperada |
|---|---|
| ¿Un servidor MCP más potente puede decidir cuándo terminar el bucle? | No. MCP expone herramientas; el control de flujo, los ciclos y el estado viven en el agente. |
| ¿Dónde van las credenciales de la base del cliente? | Dentro del servidor MCP o su entorno seguro. El LLM y el prompt nunca las ven. |
| ¿Qué pasa si reanudas con `Command(resume=...)` y otro `thread_id`? | El checkpointer no encuentra la sesión suspendida: el grafo no retoma la pausa original. |
| ¿Qué transportes estándar define hoy MCP? | `stdio` y Streamable HTTP. HTTP+SSE es el transporte anterior. |
| ¿Qué ocurre con el código previo a `interrupt` al reanudar? | Se ejecuta de nuevo, porque el nodo reinicia desde su inicio. Debe ser libre de efectos secundarios. |
| ¿`readOnlyHint` garantiza que el cliente no escriba? | No. Es una pista; el control real es la aprobación humana y los permisos del servidor. |

---

## 6. Errores frecuentes

| Error | Consecuencia |
|---|---|
| Confundir MCP con la lógica del agente | MCP es transporte y exposición; la planificación vive en LangGraph |
| Servidor MCP monolítico con decenas de tools | El modelo elige mal y alucina parámetros. Mejor servidores por dominio |
| Guardar documentos enteros en el `State` | Contexto inflado en cada paso. Guardar referencias o fragmentos acotados |
| Sin límite de pasos | Bucles infinitos, costo y latencia descontrolados |
| Confiar en el `recursion_limit` por defecto | Varía según runtime y versión; fijalo explícitamente y como clave de primer nivel del config |
| Bifurcaciones sin validar | Si el LLM devuelve un camino inexistente, error en runtime. Validar con Pydantic |
| Escribir antes de `interrupt` | La aprobación humana no tiene efecto real, y al reanudar el nodo se reejecuta |
| `interrupt` dentro de `try/except` genérico o de `while True` | Se rompe la pausa o se repiten iteraciones al reanudar |
| Mostrar solo el camino aprobado | Queda incompleto el criterio de mayor peso (30%) |
| Tools sin tipos o con descripciones ambiguas | Argumentos inválidos o confusión entre lectura y escritura |
| Tools de escritura marcadas como solo lectura | El cliente puede omitir la confirmación |
| Usar `SSE` como transporte HTTP nuevo | Es el transporte anterior; usar Streamable HTTP |
| `MAX_PASOS` arbitrario | Debe justificarse según las herramientas y el recorrido esperado |

---

## 7. Ejercicios y ejemplos

Todos usan Python y se pueden correr tal cual (salvo el ejercicio 5, que son dos archivos).

### Ejercicio 1 — Límite de pasos en dos capas
**Enunciado:** armá un grafo de un solo nodo que cuente pasos y se detenga al llegar a `MAX_PASOS`. Después forzá el error del runtime con un `recursion_limit` menor a lo necesario.

**Resolución (python):**
```python
from typing import TypedDict
from langgraph.graph import END, START, StateGraph
from langgraph.errors import GraphRecursionError

MAX_PASOS = 3

class Estado(TypedDict):
    pasos: int

def contar(state: Estado) -> dict:
    return {"pasos": state["pasos"] + 1}

def seguir(state: Estado) -> str:
    return "fin" if state["pasos"] >= MAX_PASOS else "contar"

builder = StateGraph(Estado)
builder.add_node("contar", contar)
builder.add_edge(START, "contar")
builder.add_conditional_edges("contar", seguir, {"contar": "contar", "fin": END})
grafo = builder.compile()

# Capa 1: regla de negocio
print(grafo.invoke({"pasos": 0}))  # {'pasos': 3}

# Capa 2: red de seguridad del runtime (clave de primer nivel del config)
try:
    grafo.invoke({"pasos": 0}, {"recursion_limit": 2})
except GraphRecursionError:
    print("Cortado por recursion_limit")
```

### Ejercicio 2 — Guardar partida y mirar el historial
**Enunciado:** compilá el grafo del ejercicio 1 con `MemorySaver`, corré dos hilos distintos y mostrá el estado final y el historial de uno de ellos.

**Resolución (python):**
```python
from langgraph.checkpoint.memory import MemorySaver

app = builder.compile(checkpointer=MemorySaver())
cfg_a = {"configurable": {"thread_id": "a"}}
cfg_b = {"configurable": {"thread_id": "b"}}

app.invoke({"pasos": 0}, cfg_a)

print(app.get_state(cfg_a).values)   # estado final del hilo "a"
print(app.get_state(cfg_b).values)   # hilo "b" nunca corrió: estado vacío

for snap in app.get_state_history(cfg_a):
    print(snap.values, "-> siguiente:", snap.next)
```

### Ejercicio 3 — Aprobar o rechazar una devolución
**Enunciado:** un nodo debe pedir aprobación antes de "escribir". Mostrá la pausa y reanudá con la decisión. Después probá reanudar con otro `thread_id` y anotá qué devuelve.

**Resolución (python):**
```python
from typing import TypedDict
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

class Estado(TypedDict):
    pedido: str
    resultado: str

def pedir_aprobacion(state: Estado) -> dict:
    # Antes del interrupt: solo lectura, nada de efectos secundarios
    decision = interrupt({"accion": "crear_devolucion", "pedido": state["pedido"]})
    if decision == "aprobar":
        return {"resultado": "devolucion ejecutada"}
    return {"resultado": "operacion cancelada"}

b = StateGraph(Estado)
b.add_node("aprobar", pedir_aprobacion)
b.add_edge(START, "aprobar")
b.add_edge("aprobar", END)
app = b.compile(checkpointer=MemorySaver())

cfg = {"configurable": {"thread_id": "cliente-1"}}
pausa = app.invoke({"pedido": "A-1043", "resultado": ""}, cfg)
print(pausa["__interrupt__"][0].value)

print(app.invoke(Command(resume="aprobar"), cfg)["resultado"])

# Para experimentar: reanudar con otro thread_id y observar el resultado
# app.invoke(Command(resume="aprobar"), {"configurable": {"thread_id": "otro"}})
```

### Ejercicio 4 — Validar la decisión del LLM
**Enunciado:** el LLM devuelve un diccionario con el próximo paso. Escribí una función que acepte solo caminos válidos y, ante cualquier otra cosa, derive a `responder`.

**Resolución (python):**
```python
from typing import Literal
from pydantic import BaseModel, ValidationError

class Decision(BaseModel):
    siguiente: Literal["buscar", "ejecutar", "responder"]

def validar(salida_llm: dict) -> str:
    try:
        return Decision(**salida_llm).siguiente
    except ValidationError:
        return "responder"  # camino seguro

print(validar({"siguiente": "buscar"}))        # buscar
print(validar({"siguiente": "borrar_todo"}))   # responder
print(validar({}))                              # responder
```

### Ejercicio 5 — Servidor MCP con una tool de lectura y una de escritura
**Enunciado:** exponé dos herramientas tipadas sobre pedidos. La credencial debe quedar en el servidor y la tool que escribe debe declararse como no solo lectura. Luego consumilas desde un cliente por `stdio`.

**Resolución (python):** la ruta de importación depende de la versión del SDK (`pip install "mcp[cli]"`); verificá contra la que instales.

`server.py`
```python
import os
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

mcp = FastMCP("pedidos")
API_KEY = os.environ.get("PEDIDOS_API_KEY", "")  # vive en el servidor, el LLM no la ve

PEDIDOS = {"A-1043": "enviado"}

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def consultar_pedido(pedido_id: str) -> str:
    """Devuelve el estado de un pedido."""
    return PEDIDOS.get(pedido_id, "no encontrado")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False))
def crear_devolucion(pedido_id: str, motivo: str) -> str:
    """Crea una devolucion. Escribe: el agente debe pedir aprobacion antes."""
    return f"devolucion creada para {pedido_id} ({motivo})"

if __name__ == "__main__":
    mcp.run(transport="stdio")
```

`cliente.py`
```python
import asyncio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    params = StdioServerParameters(command="python", args=["server.py"])
    async with stdio_client(params) as (leer, escribir):
        async with ClientSession(leer, escribir) as sesion:
            await sesion.initialize()                       # handshake
            herramientas = await sesion.list_tools()        # tools/list
            print([t.name for t in herramientas.tools])
            r = await sesion.call_tool("consultar_pedido", {"pedido_id": "A-1043"})  # tools/call
            print(r.content[0].text)

asyncio.run(main())
```

### Ejercicio 6 — El RAG como una herramienta más, con permisos
**Enunciado:** simulá `buscar_documentos` con una lista en memoria y filtrá por rol. El nodo del grafo solo guarda fragmentos acotados en el estado, nunca documentos enteros.

**Resolución (python):**
```python
DOCS = [
    {"id": 1, "texto": "Devoluciones dentro de los 30 dias.", "rol": "publico"},
    {"id": 2, "texto": "Margen interno de reembolsos.", "rol": "interno"},
]

def buscar_documentos(consulta: str, rol: str, max_fragmentos: int = 2) -> list[str]:
    visibles = [d for d in DOCS if d["rol"] in ("publico", rol)]
    hallados = [d["texto"][:200] for d in visibles if consulta.lower() in d["texto"].lower()]
    return hallados[:max_fragmentos]  # fragmentos acotados, no documentos enteros

def nodo_buscar(state: dict) -> dict:
    fragmentos = buscar_documentos("devoluciones", rol="publico")
    return {"info": " ".join(fragmentos)}

print(nodo_buscar({}))  # {'info': 'Devoluciones dentro de los 30 dias.'}
```

---

## Resumen de brechas y qué corregir

| Punto | Brecha detectada | Riesgo | Prioridad |
|---|---|---|---|
| 3.4 Transportes | Dice `SSE`; hoy es Streamable HTTP (SSE es legado) | Alto | 1 |
| 3.4 Tabla de pasos | Falta `notifications/initialized` y cabecera de versión | Medio | 2 |
| 3.2 Checkpointer | "Después de cada nodo" es en realidad por super-step | Medio | 3 |
| 3.3 `interrupt` | Falta explicar la reejecución del nodo y las reglas de uso | Alto | 1 |
| 3.1 / 6 Límite | No distingue `MAX_PASOS` de `recursion_limit` ni su default | Medio | 2 |
| 3.4 Tools | Sin anotaciones `readOnlyHint` / `destructiveHint` | Medio | 3 |

**Pendientes:** no encontré una fuente oficial que confirme el default de `recursion_limit` en Python para la versión que usen en clase (hay fuentes en conflicto). Verificalo ejecutando un bucle de prueba con tu versión instalada. Tampoco verifiqué con fuente oficial la firma exacta de `ToolAnnotations` en la versión del SDK que usen.

---

##  Mirada de Forward Deployed Engineer: por qué esto importa

En las semanas anteriores construimos un sistema que **responde**. Esta semana construimos uno que **actúa**. Para un FDE ese es el salto que más riesgo y más valor tiene frente al cliente: un error de lectura es una mala respuesta; un error de escritura es un reembolso duplicado o un registro corrupto.

### Conclusiones clave

1. **La confianza se diseña, no se promete.** Ningún cliente va a dejar que un LLM escriba en su sistema sin control. `interrupt` + aprobación trazable es lo que convierte "nos da miedo la IA" en "probémoslo en producción". Por eso pesa 30%.

2. **Separar cerebro de conectores es lo que hace el trabajo reutilizable.** El agente (LangGraph) decide; el servidor MCP encapsula accesos y credenciales. Así, cambiar la base simulada por la API real del cliente (Semana 5) no toca la lógica del agente. Ese desacople es lo que permite desplegar en varios clientes sin reescribir.

3. **Las credenciales nunca pasan por el modelo.** Que vivan dentro del servidor MCP elimina una clase entera de riesgos (prompt injection que exfiltra tokens, logs con secretos). Es un argumento de seguridad que el equipo de IT del cliente entiende de inmediato.

4. **Un agente sin límite es una factura sin techo.** `MAX_PASOS` no es un detalle técnico: es control de costo y de latencia. Justificarlo según las herramientas disponibles demuestra que entendés el proceso del cliente.

5. **La persistencia es auditoría.** El checkpointer no solo permite reanudar: deja registro de qué vio el agente y por qué eligió cada herramienta. Cuando algo sale mal, ese historial es lo que responde la pregunta del cliente: "¿por qué hizo eso?".

6. **Menos herramientas, mejor descritas.** Un servidor MCP por dominio, con pocas tools y descripciones precisas, rinde más que uno gigante. Diseñar la superficie de herramientas es diseñar qué puede (y qué no puede) hacer el agente.

7. **La bitácora del asistente de código entrena criterio.** Pedir 3 prompts y 1 error corregido no es burocracia: un FDE usa asistentes todo el tiempo y su valor está en detectar cuándo se equivocan. La sección 8.4 es un ejemplo real de eso.

### 8.2 Cómo encaja en el recorrido

| Semana | Pieza | Qué aporta | Rol en el agente |
|---|---|---|---|
| 1 | Caso del cliente | Contexto y corpus | Define qué problema resuelve |
| 2 | Motor Pydantic | Salidas validadas | Valida las decisiones de enrutamiento |
| 3 | RAG con permisos | Evidencia segura | Tool `buscar_documentos` |
| **4** | **LangGraph + MCP** | **Decisión, acción y freno** | **El agente en sí** |
| 5 | API legacy + OAuth2 | Integración real | Reemplaza el sistema simulado detrás del MCP |

Cada semana deja un componente que la siguiente usa. El agente es el primer lugar donde todos se combinan, y por eso también donde se notan los errores de las etapas anteriores.

### Lo que te llevás como herramienta reutilizable

- Un **patrón de grafo supervisado** (decidir → herramienta → aprobación → responder) aplicable a cualquier proceso con lecturas y escrituras.
- Un **servidor MCP de plantilla** que se puede apuntar a cualquier sistema del cliente cambiando solo la implementación interna.
- Un **criterio de gobernanza**: qué acciones son libres, cuáles requieren aprobación y cuántos pasos se toleran.
- Un **método de prueba por escenarios** (consulta, aprobada, rechazada, límite) para validar cualquier agente antes de entregarlo.


## Glosario

| Término | Definición |
|---|---|
| StateGraph | Clase de LangGraph para construir agentes con estado compartido y transiciones condicionales. |
| Checkpointer | Persistencia que guarda el estado del grafo después de cada nodo (`MemorySaver` en desarrollo). |
| Thread ID | Identificador de sesión que aísla la memoria de cada conversación y permite reanudarla. |
| `interrupt` / `Command` | Pausa un nodo esperando una decisión externa / reanuda con esa decisión. |
| MCP Server / Client | El servidor encapsula el acceso seguro al sistema; el agente consume sus esquemas como cliente. |
| `stdio` / `SSE` | Transportes de MCP: procesos locales / HTTP remoto. |
| `MAX_PASOS` | Tope de iteraciones del bucle de razonamiento. |

## Bibliografia

- LangChain, "Interrupts" (LangGraph, Python): https://docs.langchain.com/oss/python/langgraph/interrupts
- LangChain, "Interrupts" (LangGraph, JavaScript): https://docs.langchain.com/oss/javascript/langgraph/interrupts
- LangChain, "Human-in-the-loop": https://docs.langchain.com/oss/python/langgraph/human-in-the-loop
- LangChain, "Persistence / Checkpointers" (Python): https://docs.langchain.com/oss/python/langgraph/checkpointers
- LangChain, "Persistence / Checkpointers" (JavaScript): https://docs.langchain.com/oss/javascript/langgraph/checkpointers
- Model Context Protocol, "Transports" (especificación 2025-03-26, 2025-06-18 y 2025-11-25): https://modelcontextprotocol.io/specification/2025-11-25/basic/transports
- Model Context Protocol, "Lifecycle" (especificación 2025-06-18 y 2025-11-25): https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle
- MCP Python SDK, "Tools": https://py.sdk.modelcontextprotocol.io/servers/tools/
- Salesforce, "MCP general best practices" (granularidad y anotaciones de tools): https://developer.salesforce.com/docs/platform/hosted-mcp-servers/guide/general-best-practices.html
- Salesforce, "MCP best practices" (las anotaciones son pistas): https://developer.salesforce.com/docs/platform/hosted-mcp-servers/guide/best-practices.html
- Google Cloud, "Agent Registry JSON schemas" (campos de annotations): https://docs.cloud.google.com/agent-registry/json-schemas.md.txt
- uncoil, "LangGraph's recursion limit is 25 in JavaScript and 10,007 in Python" (DEV Community): https://dev.to/uncoil/langgraphs-recursion-limit-is-25-in-javascript-and-10007-in-python-15nn
- Fast.io, "LangGraph Recursion Limit: GraphRecursionError and State Fixes": https://fast.io/resources/langgraph-recursion-limit/
- Issue sobre migración de SSE a Streamable HTTP (alexei-led/cloud-mcp-server): https://github.com/alexei-led/cloud-mcp-server/issues/33

