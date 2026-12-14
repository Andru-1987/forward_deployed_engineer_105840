## Pre-Entrega 4: "Mi agente supervisado"

**Objetivo:** agente en LangGraph conectado al RAG de la PE3 y a un servidor MCP propio sobre un sistema simulado del cliente. Decide entre buscar documentos, leer datos o proponer cambios, y **siempre** se detiene antes de escribir.

### Requisitos
| Bloque | Debe incluir |
|---|---|
| **Grafo** | Estado con `mensajes`, `usuario`, `pasos`, `pendiente_aprobacion`. Nodos `decidir`, `ejecutar herramienta`, `pedir aprobación`, `responder`. `MAX_PASOS` configurable con mensaje de derivación. Diagrama Mermaid. |
| **Persistencia + HITL** | `MemorySaver` para pausar y reanudar con el mismo `thread_id`. `interrupt` antes de toda escritura, mostrando acción y parámetros. Ramas aprobada y rechazada. |
| **Servidor MCP** | Al menos 2 tools tipadas (1 lectura, 1 escritura) con descripciones claras. Datos en SQLite o archivo estructurado. Script cliente que haga `tools/list` y `tools/call`. |
| **Pruebas** | 5 conversaciones con traza: 2 de consulta, 1 aprobada, 1 rechazada, 1 por límite de pasos. |
| **Bitácora** | 3 prompts usados con el asistente de código para el servidor MCP + 1 error del asistente detectado y corregido. |

### PDF `FDE_PE4_Apellido_Nombre.pdf` (2-3 páginas)
1. Diagrama Mermaid del grafo.
2. Traza de las 5 conversaciones.
3. Salida real del script cliente MCP (`tools/list` + `tools/call`).
4. Evidencia de una conversación pausada y retomada con el mismo `thread_id`.
5. Bitácora del asistente (3 prompts + 1 error corregido).
6. Decisiones y trade-offs (media página): por qué un agente y no un flujo fijo, qué acciones requieren aprobación y cómo se definió `MAX_PASOS`.


### Orden sugerido
1. Base simulada (SQLite/JSON) con pedidos, tickets o turnos del caso.
2. Servidor MCP con type hints y docstrings, probado **aislado** con el script cliente.
3. Exponer `buscar_documentos` (PE3) como tool de consulta.
4. Grafo con el `State` requerido, nodos, `MAX_PASOS` y `MemorySaver()`.
5. Correr los 5 escenarios, verificar la reanudación y exportar el Mermaid.
6. Escribir el PDF y la bitácora.

---
