# ui-streamlit — Visual UI for the FibraSur agent (Semana 4)
Streamlit app in `04_semana/agente-fibrasur/ui/` that shows, step by step, what the LangGraph agent decides and how it uses the MCP tools and the RAG. Branch: `feat/semana4-ui-streamlit`.
Delivery: ask-on-risk. Test runner: `uv run pytest` inside `04_semana/agente-fibrasur` (offline fakes in `tests/falsos_mcp.py`).

## Specs
- S1 (user, verbatim): "crear usando streamlit en un dir nuevo dentro de agente-fibrasur de como seria la parte visual de este agente y como se usaria"
- S2 (user, verbatim): "donde deberia estar el config para poder levantar todos estos servicios"
- S3 (user, verbatim): "que me permita ver paso a paso en las decisiones que hace el agente, y como implementa las tools del mcp de tal manera que sea visual todo lo que hace el agente y el mcp y el rag."
- S4 (approved plan, structure): new dir `agente-fibrasur/ui/` with `app.py` (entry: `uv run streamlit run ui/app.py`), `traza.py` (Event model + traced wrappers for RAG, MCP and LLM), `runner.py` (runs the graph with `astream(stream_mode="updates")`, start/resume), `paneles/` (`chat.py`, `grafo.py`, `decision.py`, `mcp.py`, `rag.py`).
- S5 (approved plan, layout): sidebar with user (from `[usuarios]` of the Semana 3 config), decider (rules / Groq LLM), MCP transport (stdio/http), service status (API health, MCP, Chroma collection, keys present). Left column: chat; when the graph pauses on `interrupt`, a card shows `resumen_de(...)` with Approve/Reject buttons. Right column: timeline, one `st.expander` per step, numbered with duration: `decidir` (camino, motivo, raw LLM output), `rag` (query, role that filtered, fragments), `mcp_leer`/`mcp_escribir` (tool, args, JSON response or translated error), `pedir_aprobacion` (proposal and human answer). Extra tabs: Graph (Mermaid from `get_graph().draw_mermaid()`), MCP catalog (`mcp.catalogo()`), State (full `EstadoAgente` in `st.json`).
- S6 (approved plan, minimal core changes): `tools_rag.py` gets `buscar_documentos_con_traza()` that also returns the RAG `Traza` (vector, lexical, RRF); `buscar_documentos` behavior unchanged. `app.py` exposes a hook so `agente_con_mcp` accepts a wrapped `llamar_mcp`; default behavior unchanged. Safety rules (`tools_lectura`, `APROBAR`, lock) stay in the graph, never in the UI.
- S7 (approved plan, config): `agente-fibrasur/config.toml` (versioned, non-secrets: `api_url`, `mcp.transporte`, `mcp.url`, `agente.max_pasos`, `llm.modelo`, `rag.ruta`); `agente-fibrasur/.env` (ignored, secrets: `GROQ_API_KEY`, `COHERE_API_KEY`) read with pydantic-settings, `.env.example` committed. `docker-compose.yml` keeps only `db` + `api`; Streamlit launches MCP over stdio. Existing env vars (`API_URL`, `AGENTE_MAX_PASOS`) keep working.
- S8 (startup, rewritten by L5): `Taskfile.yml` with `task up` (`docker compose up -d --build`), `task ui` (`uv run --group ui streamlit run ui/app.py`), `task down`; no Makefile. Streamlit in new `[dependency-groups] ui`.
- S9 (approved plan, risks): `Agente` and `MemorySaver` live in `st.session_state` so the HITL pause survives reruns; one dedicated event loop in a background thread (`st.cache_resource`) with `run_coroutine_threadsafe`, never `asyncio.run` per click; Approve button disabled after click.
- S10 (approved plan, tests): `runner.py` and `traza.py` tested with existing fakes; UI tested with `streamlit.testing.AppTest` (timeline and approval card appear). README section on how to run and use the UI.
- S11 (user, verbatim): "una consulta adicional sobre mi @agente-fibrasur/api-legacy-go/ esta tiene su documetacion, similar a lo que tiene fastapi? /docs ? si no existe se lo podriamos crear?" Chosen: hand-written `openapi.yaml` embedded with `//go:embed`, `GET /docs` (Swagger UI from CDN) and `GET /openapi.yaml`, public (no token), no new Go deps; a test fails if a route is undocumented.

## Tasks
- [x] T1 (S2,S7) config.toml + .env.example + settings loader, env vars still win — delegated (sonnet, user request) — commit: 38d051a
- [x] T2 (S3,S6,S10) traza.py + runner.py + core hooks (tools_rag, app) with tests, no UI — delegated — commit: d84ac79
- [x] T3 (S1,S4,S5,S9) UI: chat + timeline + HITL buttons — delegated — commit: b8fe0f7
- [x] T4 (S3,S5) Panels MCP, RAG, graph, state tabs + AppTest — delegated — commit: c3bfcc6
- [x] T5 (S8,S10) Makefile + README section (Makefile replaced by Taskfile.yml in T6) — delegated — commit: 11c04f5

- [x] T6 (S8) Replace Makefile with Taskfile.yml — inline — commit: see git log (chore: replace Makefile with Taskfile)
- [x] T7 (S11) API Go docs: openapi.yaml + GET /docs + GET /openapi.yaml, docs_test.go — inline — commit: see git log (feat(api): add OpenAPI spec and Swagger UI)
- [x] T8 (S5) Graph tab: Graphviz (st.graphviz_chart, offline) with numbered path instead of Mermaid via CDN iframe — inline — commit: see git log (fix(ui): ...)

## Log
- L1 (user, original 2026-12-14): "ME gustaria que hagas un plan en el @agente-fibrasur/  de crear usando streamlit  en un dir nuevo dentro de agente-fibrasur de como seria la parte visual de este agente y como se usaria, ademas de donde deberia estar el config para poder levantar todos estos servicios  y que me permita ver paso a paso en las decisiones que hace el agente, y como implementa las tools del mcp de tal manera que sea visual todo lo que hace el agente y el mcp y el rag."
- L2 (user, 2026-12-14): "si, guardalo y usa el modelo sonnet para poder aplicar esos cambios." Route: one Sonnet writer runs T1-T5 sequentially (user-requested model).
- L3: Key facts from exploration: `construir_grafo` already takes injected `buscar_docs`, `llamar_mcp`, `decidir`; each MCP call opens its own session (`agente/mcp_cliente.py:70-76`); `tools_rag.buscar_documentos` drops the RAG `Traza`; `agente_con_mcp` passes `mcp.llamar_tool` directly (no hook).
- L4: Implemented T1-T5 by one Sonnet writer. Deviations: extra files `ui/fabrica.py` (real session factory, swapped by fakes in tests) and `ui/servicios.py` (sidebar data); sidebar also offers RAG real/demo (demo = `escenarios.rag_demo`); config uses stdlib `tomllib` + `os.environ` (no pydantic-settings), secrets still read by `llm.py` via python-dotenv; core hooks are `al_actualizar` in `iniciar`/`reanudar` and `envolver_mcp` in `agente_con_mcp`/`nuevo_agente`; streamlit pinned `>=1.68` (`st.iframe`, `st.components.v1.html` is deprecated).
- L5 (user, 2026-12-14): "En lugar de usar make podriamos agregar un Taskfile que se encargue de eso?" Makefile replaced by Taskfile.yml (inline).
- L6 (user, 2026-12-14): "si, avanza con el openapi.yaml y /docs". RED: 3 tests failed (404, missing openapi.yaml). GREEN: 14/14 Go tests with Postgres; spec valid with openapi-spec-validator.
- L7 (user, 2026-12-14): "algo e la interrfaz que no me gusta es la muestra del grafo [screenshot: blank area, only the Mermaid code expander] se podra mejorar eso?" Cause: Mermaid loaded from CDN inside st.iframe, and `<p>__start__</p>` labels inside `<pre>` parsed as HTML. Fix: DOT from get_graph() rendered by bundled st.graphviz_chart; visited green, last orange, traversed edges numbered by step; Mermaid code kept in expander.
