# agente-fibrasur — Semana 4 (LangGraph + MCP + API legacy Go/Postgres)
Material de clase para alumnos de Forward Deployed Engineer. Continúa el caso FibraSur de `03_semana/rag-tiendasur` según `04_semana/README.md`.
Branch: `feat/semana4-agente-fibrasur`. Carpeta destino: `04_semana/agente-fibrasur/`.

## Specs
- S1: API legacy en Go (`net/http`, `pgx`, SQL a mano, sin ORM) sobre PostgreSQL con CRUD básico de `tickets` y lectura de `clientes`; simple, sin sobreingeniería.
- S2: OAuth2 `client_credentials` emitido por la propia API (`POST /oauth/token`, JWT HS256 corto con `scope`); scopes por rol: soporte read+write, rrhh ninguno, admin read+write+delete. Sin scope -> 403, token vencido -> 401.
- S3: Reglas de negocio en la API (no cerrar sin resolución; prioridad crítica solo SLA Oro/Plata; versión optimista -> 409) y `GET /reglas` que las describe. Rarezas legacy a propósito: `cod_estado` "A"/"C", fechas dd/mm/yyyy, envelope de error propio `{"codigo","mensaje"}`, latencia configurable.
- S4: Servidor MCP en Python + FastMCP, un solo código con `--transport stdio|http` (streamable HTTP). Tools lectura: `consultar_cliente`, `listar_tickets`, `consultar_ticket`. Escritura: `crear_ticket`, `actualizar_ticket`. Resource `reglas_api`. Sin tool delete. Passthrough del token: env en stdio, header `Authorization: Bearer` en HTTP; el LLM nunca ve secret ni token. Errores de la API traducidos a mensajes claros.
- S5: Cliente MCP en dos formas: script crudo con SDK `mcp` (initialize -> tools/list -> tools/call) y `langchain-mcp-adapters` dentro del grafo, stdio y streamable HTTP intercambiables por config.
- S6: Agente LangGraph: estado `mensajes`, `usuario`, `pasos`, `pendiente_aprobacion`; nodos decidir (LLM con salida Pydantic `Literal`), rag (RAG de la S3 con ACL), mcp_leer, pedir_aprobacion (`interrupt`), mcp_escribir, responder, limite; `MAX_PASOS` configurable; `MemorySaver` + `thread_id`; diagrama Mermaid.
- S7: Flujo: query -> LangGraph decide entre RAG o tools MCP -> el MCP permite verificar las reglas de la API, leer, y modificar solo con permisos. Siempre pausa humana antes de escribir; defensa en capas (interrupt + 403 de la API).
- S8: 7 escenarios con traza: RAG; lectura MCP; combinado RAG+lectura+escritura aprobada; rechazada; permiso denegado por la API pese a aprobación (rrhh); límite de pasos; token vencido (401 -> renovar) / 409 por versión. Escenarios 2 y 3 sobre stdio y sobre HTTP.
- S9: README de clase paso a paso (9 pasos, comandos, puntos de verificación, mirada FDE). Instructivo, docente, sin sobreingeniería, realista con legacy. Docker + Go instalados; `docker compose` para Postgres (y API).
- S10: Reutilizar `03_semana/rag-tiendasur` por import, sin duplicarlo; no leer ni copiar `.env`.

## Tasks
- [x] T1 (S1,S2,S3,S9) API Go + Postgres + OAuth2 + /reglas, compose, seed, tests httptest — inline — commit: (a) (ver git log: feat(api): ...)
- [x] T2 (S4,S5) Servidor MCP stdio + cliente crudo — inline — commit: (b) feat(mcp): stdio server + raw client
- [x] T3 (S4,S5) Mismo servidor por streamable HTTP con Bearer — inline — commit: (b) feat(mcp): streamable HTTP + Bearer per request
- [ ] T4 (S6) Grafo mínimo + RAG S3 + MAX_PASOS + Mermaid — inline — commit: (c)
- [ ] T5 (S5,S6) Tools MCP con langchain-mcp-adapters (stdio/HTTP por config) — inline — commit: (c)
- [ ] T6 (S6,S7) interrupt + MemorySaver + ramas aprobada/rechazada + errores 401/403/409 — inline — commit: (c)
- [ ] T7 (S6,S8) LLM decide con Pydantic; LLM falso en tests; escenarios — inline — commit: (c)
- [ ] T8 (S9) README de clase paso a paso — inline — commit: (d)

## Log
- L1 (usuario, original): "Necesito que revises el contenido de la clase @03_semana/ En donde estamos siguiendo con el mismo schema pero ahora lo queremos seguir en base al conocimiento del contenido de la clase @04_semana/README.md en donde me gustaria enomemente que hagas un plan de accion de que deberiamos hacer y como lo hariamos, pensando que lo queremos explicar para alumnos de Forward Deployed Engineer. Antes de hacer algo quiero que hagamos el planteamiento."
- L2 (usuario): "Me gustaria que tiendasur tenga una api a una base de datos, que tiene la opcion de CRUD algo basico y simple, pero que me permita tener com opcion para poder integrar un mcp para que pueda hacer como wrapper de la utilidad pensando de como acoplar a sistema de legado. mi idea es la siguiente, siempre enfocandome en la explicacion de uso de langgraph, uso de mcp, tanto usando stdio y streamable http, tanto mcp client y server. la api debe ser una api a una base de datos, de postgresql, la api que quiero es que se pueda hacer en golang, por lo tanto requiero algo simple sin sobre ingeniera de tal manera que el usuario cuando pregunte tenga el siguiente flujo: query -> langgraph divide a donde debe acceder a la inferencia del rag o hacer usar las tools del mcp -> el mcp debe poder darle acceso al modelo que pueda verificar las reglas de la api, principalmente para leer la informacion y si es que tiene los permisos necesarios realizar alguna modificacion en esa base de datos. Me gustaria que sea instructivo, sin sobre ingeniería; que sea directamente para docencia y para poder tener algo realista donde usamos servicios legacy, mas alla del caso ideal."
- L3 (usuario, decisiones): MCP en Python + FastMCP; OAuth2 ya en la S4; entorno Docker + Go instalados; entregable: README de clase paso a paso. Aprobó el plan v3 con "dale.".
- L4 (evidencia): mcp 2.x renombra FastMCP -> MCPServer; se fija `mcp>=1.9,<2` (v1.30). T1 cerrada: 10 tests Go + smoke docker. Slice (a) = 891 líneas (incluye tests, SQL y doc), por encima de ~400: queda como una sola unidad cohesiva (API completa); (b) se separa en commits más chicos.
- L5 (evidencia T3): en mcp 1.30 un resource con parámetro `ctx` se registra como template -> se usa `mcp.get_context()`. `streamablehttp_client` está deprecado (`streamable_http_client`), se mantiene por compatibilidad con los adapters; anotar en README. En HTTP el token sale SOLO del header (nunca del entorno): probado.
