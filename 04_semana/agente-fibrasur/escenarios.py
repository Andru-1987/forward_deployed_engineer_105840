"""Los 7 escenarios de la clase, con traza: qué nodos recorrió el grafo, dónde pausó y qué respondió.

    uv run python escenarios.py                                  # stdio, RAG auto, decisor por reglas
    uv run python escenarios.py --transporte http                # levanta el servidor MCP HTTP solo
    uv run python escenarios.py --rag demo --salida traza.md     # además guarda la traza en markdown
    uv run python escenarios.py --decisor groq                   # decide el LLM (necesita GROQ_API_KEY)

Necesita la API legacy arriba (docker compose up -d --build). Los escenarios que escriben borran
lo que crean: al terminar, la base queda con los 3 tickets del seed.
Sale con código 1 si algún escenario falla.
"""
import argparse
import asyncio
import importlib.util
import re
import sys
from contextlib import nullcontext
from dataclasses import dataclass, field
from typing import Callable

from agente.apoyo_demo import admin, ids_de_tickets, servidor_mcp_http, tickets_nuevos_se_borran, token_vencido
from agente.app import agente_con_mcp, decisor_llm_para, iniciar, nuevo_agente, reanudar
from agente.decision import Accion, Decision
from agente.estado import EstadoAgente
from agente.grafo import MAX_PASOS
from agente.login import API_URL, obtener_token
from agente.mcp_cliente import herramientas_para
from agente.usuarios import rol_de

MARCA = "[escenario]"  # los tickets que crean los escenarios llevan esta marca en el asunto

# --- RAG DEMO: 3 fragmentos copiados del documento real de la Semana 3 ------------------------
# 03_semana/rag-tiendasur/docs_cliente/protocolo_escalamiento_soporte.md (roles: soporte, admin)
DOC = "protocolo_escalamiento_soporte.md"
FRAGMENTOS_DEMO = [
    {"fragmento_id": "protocolo_escalamiento_soporte-2a", "documento": DOC,
     "seccion": "2. Tiempos de resolución por plan (SLA)", "claves": ("sla", "oro", "plata", "tarda", "horas"),
     "texto": "Plan Hogar: 48 horas hábiles. Plan Pyme: 24 horas hábiles. Plan Empresas SLA Plata: 8 horas "
              "corridas. Plan Empresas SLA Oro: 4 horas corridas, todos los días del año."},
    {"fragmento_id": "protocolo_escalamiento_soporte-2b", "documento": DOC,
     "seccion": "2. Tiempos de resolución por plan (SLA)", "claves": ("sla", "rojo", "supervisor"),
     "texto": "Si un caso supera el 75% de su SLA sin resolución, el sistema lo marca en rojo y el supervisor "
              "de turno tiene que asignarlo personalmente."},
    {"fragmento_id": "protocolo_escalamiento_soporte-4", "documento": DOC,
     "seccion": "4. Excepción: cortes masivos", "claves": ("corte", "masivo", "masivos", "nodo"),
     "texto": "Si más de 50 clientes del mismo nodo reportan falta de servicio en una ventana de 30 minutos, se "
              "trata como corte masivo. En ese caso NO se escala a Nivel 2: el agente abre directamente un "
              "incidente para el NOC (Nivel 3) y responde a los clientes con el mensaje de incidente general."},
]
ROLES_DEL_DOC = ("soporte", "admin")


def rag_demo(consulta: str, usuario: str) -> list[dict]:
    """RAG DEMO (simulado, sin Cohere): busca palabras clave en 3 fragmentos fijos. Respeta la ACL por rol."""
    if rol_de(usuario) not in ROLES_DEL_DOC:  # como el RAG real: rrhh no ve este documento
        return []
    palabras = set(re.findall(r"\w+", consulta.lower()))
    return [{k: v for k, v in f.items() if k != "claves"} for f in FRAGMENTOS_DEMO if palabras & set(f["claves"])]


def elegir_rag(modo: str) -> tuple[Callable, str]:
    """auto = el RAG real si está ingestado (chroma_db) y con dependencias; si no, el DEMO."""
    if modo in ("real", "auto"):
        from agente import tools_rag  # import perezoso: no carga el paquete `rag` hasta la primera búsqueda

        listo = tools_rag.RUTA_CHROMA.exists() and importlib.util.find_spec("chromadb") is not None
        if modo == "real" or listo:
            return tools_rag.buscar_documentos, "RAG real de la Semana 3 (Cohere + chroma_db)"
    return rag_demo, "RAG DEMO (simulado, sin Cohere)"


# --- Decisores de mentira para la clase ---------------------------------------------------
def decidir_guionado(guion: list[Decision]):
    """Devuelve la decisión N en la vuelta N por `decidir` (sale de `pasos`). Reemplaza al LLM en la demo."""
    def decidir(estado: EstadoAgente) -> Decision:
        paso = estado.get("pasos", 0)
        if paso < len(guion):
            return guion[paso]
        return Decision(camino="derivar", motivo="Se terminó el guion.")
    return decidir


def decidir_terco(estado: EstadoAgente) -> Decision:
    """Simula un LLM que insiste en buscar aunque no encuentre nada: solo lo frena max_pasos."""
    return Decision(camino="rag", motivo="Busco otra vez en la documentación.")


# --- Configuración y resultado ------------------------------------------------------------
@dataclass
class Config:
    transporte: str = "stdio"
    url: str | None = None           # solo HTTP
    buscar_docs: Callable = rag_demo
    decisor: str = "reglas"          # "reglas" | "groq"
    llm: Callable | None = None      # solo con decisor groq
    etiqueta_rag: str = "RAG DEMO (simulado, sin Cohere)"


@dataclass
class Resultado:
    numero: str
    titulo: str
    usuario: str
    transporte: str
    ok: bool = False
    detalle: str = ""
    pregunta: str = ""
    historial: list = field(default_factory=list)
    pausa: dict | None = None
    decision_humana: str | None = None
    respuesta: str = ""
    notas: list = field(default_factory=list)
    datos: dict = field(default_factory=dict)


def _chequear(r: Resultado, chequeos: list[tuple[str, bool]]) -> None:
    fallidos = [nombre for nombre, ok in chequeos if not ok]
    r.ok = not fallidos
    r.detalle = "ok: " + "; ".join(n for n, _ in chequeos) if r.ok else "FALLÓ: " + "; ".join(fallidos)


def _tickets_nuevos(antes: set[int]) -> list[dict]:
    with admin() as api:
        return [t for t in api.get("/tickets").json() if t["id"] not in antes]


async def _agente(cfg: Config, usuario: str, decidir=None, max_pasos: int = MAX_PASOS):
    llm = cfg.llm if cfg.decisor == "groq" and decidir is None else None
    return await nuevo_agente(usuario, cfg.transporte, cfg.url, cfg.buscar_docs, decidir=decidir, llm=llm,
                              max_pasos=max_pasos)


async def _conversar(agente, r: Resultado, pregunta: str, decision_humana: str = "rechazar", entre_medio=None):
    """Pregunta; si el grafo pausa, (opcional) pasa algo en el medio y el "humano" contesta."""
    r.pregunta = pregunta
    res = await iniciar(agente, "conv", pregunta)
    if res["pausado"]:
        r.pausa = res["interrupcion"]
        if entre_medio:
            entre_medio()
        r.decision_humana = decision_humana
        res = await reanudar(agente, "conv", decision_humana)
    r.historial, r.respuesta = res["historial"], res["respuesta"]


# --- Los escenarios ------------------------------------------------------------------------
async def escenario_1(cfg: Config, r: Resultado):
    await _conversar(await _agente(cfg, r.usuario), r, "¿Cuánto tarda el SLA Oro?")
    _chequear(r, [("fue al RAG", "rag" in r.historial), ("responde 4 horas corridas", "4 horas corridas" in r.respuesta),
                  ("cita la fuente", "[fuente:" in r.respuesta), ("termina en responder", r.historial[-1:] == ["responder"])])


async def escenario_2(cfg: Config, r: Resultado):
    await _conversar(await _agente(cfg, r.usuario), r, "¿Qué tickets tiene el cliente 2?")
    _chequear(r, [("leyó por MCP", "mcp_leer" in r.historial), ("trae el ticket 1 del cliente 2", "ERR_9921_X" in r.respuesta),
                  ("no escribió", "mcp_escribir" not in r.historial), ("sin tokens en la respuesta", "eyJ" not in r.respuesta)])


def _pregunta_combinada() -> tuple[str, str]:
    asunto = f"{MARCA} Sin servicio en la sede central"
    return f"Abrí un ticket para el cliente 2 con la prioridad que corresponda según su SLA: {asunto}", asunto


def _guion_combinado(asunto: str) -> list[Decision]:
    return [
        Decision(camino="rag", motivo="Busco en la documentación qué dice el SLA."),
        Decision(camino="mcp_leer", motivo="Leo en la API qué SLA tiene el cliente 2.",
                 accion=Accion(tool="consultar_cliente", args={"cod_cliente": 2})),
        Decision(camino="proponer_escritura", motivo="El cliente 2 tiene SLA Oro (4 horas): la regla permite 'critica'.",
                 accion=Accion(tool="crear_ticket", args={"cod_cliente": 2, "asunto": asunto, "prioridad": "critica"})),
        Decision(camino="responder", motivo="La escritura aprobada ya se ejecutó: informo el resultado."),
    ]


def _decisor_combinado(cfg: Config, r: Resultado, asunto: str):
    if cfg.decisor == "groq":
        return None  # decide el LLM libremente
    r.notas.append("decisor guionado en lugar del LLM: el router por reglas no arma un flujo RAG + lectura + "
                   "escritura (con --decisor groq decide el LLM).")
    return decidir_guionado(_guion_combinado(asunto))


async def escenario_3(cfg: Config, r: Resultado):
    pregunta, asunto = _pregunta_combinada()
    antes = ids_de_tickets()
    agente = await _agente(cfg, r.usuario, _decisor_combinado(cfg, r, asunto))
    await _conversar(agente, r, pregunta, "aprobar")
    nuevos = _tickets_nuevos(antes)
    r.datos["ticket_en_api"] = nuevos[0] if len(nuevos) == 1 else None
    if nuevos:
        r.notas.append(f"En la API: ticket #{nuevos[0]['id']} prioridad {nuevos[0]['prioridad']} (se borra al terminar).")
    previo = r.historial[:r.historial.index("pedir_aprobacion")] if "pedir_aprobacion" in r.historial else []
    _chequear(r, [("consultó documentos y API antes de proponer", "rag" in previo and "mcp_leer" in previo),
                  ("la respuesta trae la regla del SLA (documentos)", "4 horas corridas" in r.respuesta),
                  ("pausó con crear_ticket", (r.pausa or {}).get("tool") == "crear_ticket"),
                  ("escribió tras aprobar", "mcp_escribir" in r.historial and r.historial[-1] == "responder"),
                  ("el ticket existe en la API para el cliente 2", len(nuevos) == 1 and nuevos[0]["cod_cliente"] == 2)])


async def escenario_4(cfg: Config, r: Resultado):
    pregunta, asunto = _pregunta_combinada()
    antes = ids_de_tickets()
    agente = await _agente(cfg, r.usuario, _decisor_combinado(cfg, r, asunto))
    await _conversar(agente, r, pregunta, "rechazar")
    r.datos["tickets_nuevos"] = _tickets_nuevos(antes)
    _chequear(r, [("pausó con crear_ticket", (r.pausa or {}).get("tool") == "crear_ticket"),
                  ("no llamó a la escritura", "mcp_escribir" not in r.historial),
                  ("avisa que no se ejecutó", "NO se ejecutó" in r.respuesta),
                  ("la API no tiene tickets nuevos", r.datos["tickets_nuevos"] == [])])


async def escenario_5(cfg: Config, r: Resultado):
    antes = ids_de_tickets()
    await _conversar(await _agente(cfg, r.usuario), r,
                     f"Creá un ticket para el cliente 2: {MARCA} Pedido de RRHH", "aprobar")
    r.datos["tickets_nuevos"] = _tickets_nuevos(antes)
    _chequear(r, [("pausó y el humano aprobó", r.pausa is not None and r.decision_humana == "aprobar"),
                  ("la API respondió 403 [E-103]", "[E-103]" in r.respuesta),
                  ("termina derivando", r.historial[-1:] == ["derivar"]),
                  ("la API no tiene tickets nuevos", r.datos["tickets_nuevos"] == [])])


async def escenario_6(cfg: Config, r: Resultado):
    max_pasos = 3
    r.notas.append(f"decisor 'terco' (simula un LLM que insiste en buscar sin encontrar nada); max_pasos={max_pasos}.")
    await _conversar(await _agente(cfg, r.usuario, decidir_terco, max_pasos), r, "¿Qué opina el NOC del clima de mañana?")
    _chequear(r, [("cortó en el nodo limite", r.historial[-1:] == ["limite"]),
                  (f"decidió {max_pasos} veces", r.historial.count("decidir") == max_pasos),
                  ("deriva a una persona", f"No pude resolverlo en {max_pasos} pasos" in r.respuesta)])


async def escenario_7a(cfg: Config, r: Resultado):
    renovaciones = []

    def renovar() -> str:
        renovaciones.append(1)
        return obtener_token(rol_de(r.usuario))

    # La app arranca con un token YA VENCIDO (firmado con el secreto de demo): la API responde 401 [E-108].
    mcp = await herramientas_para(r.usuario, cfg.transporte, cfg.url, renovar_token=renovar,
                                  token=token_vencido(rol_de(r.usuario)))
    decidir = decisor_llm_para(mcp, cfg.llm) if cfg.decisor == "groq" else None
    await _conversar(agente_con_mcp(r.usuario, mcp, cfg.buscar_docs, decidir), r, "¿Cómo está el ticket 1?")
    r.datos["renovaciones"] = len(renovaciones)
    r.notas.append(f"El token arrancó vencido; renovaciones: {len(renovaciones)}.")
    _chequear(r, [("renovó el token una sola vez", len(renovaciones) == 1),
                  ("la lectura funcionó", "ERR_9921_X" in r.respuesta and r.historial[-1:] == ["responder"])])


async def escenario_7b(cfg: Config, r: Resultado):
    with admin() as api:  # un ticket propio para el escenario (nunca se tocan los del seed)
        ticket = api.post("/tickets", json={"cod_cliente": 1, "asunto": f"{MARCA} Conflicto de versión",
                                            "prioridad": "media"}).raise_for_status().json()

    def otro_lo_modifica():
        with admin() as api:  # mientras el humano decide, otra persona edita el ticket (versión 1 -> 2)
            api.put(f"/tickets/{ticket['id']}", json={"version": 1, "descripcion": "cambio concurrente"}).raise_for_status()
        r.notas.append(f"Durante la pausa, un admin modificó el ticket #{ticket['id']} (versión 1 -> 2).")

    await _conversar(await _agente(cfg, r.usuario), r, f"Cerrá el ticket {ticket['id']} con resolución Se reinició el equipo",
                     "aprobar", entre_medio=otro_lo_modifica)
    with admin() as api:
        ahora = api.get(f"/tickets/{ticket['id']}").json()
    _chequear(r, [("leyó el ticket antes de proponer", "mcp_leer" in r.historial),
                  ("propuso con la versión leída (1)", (r.pausa or {}).get("args", {}).get("version") == 1),
                  ("la API respondió 409 [E-105]", "[E-105]" in r.respuesta),
                  ("el ticket no se cerró", ahora["cod_estado"] == "A" and ahora["version"] == 2)])


ESCENARIOS = {  # número -> (título, usuario, función)
    "1": ("Pregunta documental (RAG)", "ana.soporte", escenario_1),
    "2": ("Lectura por MCP", "ana.soporte", escenario_2),
    "3": ("RAG + lectura + escritura aprobada", "ana.soporte", escenario_3),
    "4": ("Escritura rechazada", "ana.soporte", escenario_4),
    "5": ("La API niega pese a la aprobación (rrhh)", "lucia.rrhh", escenario_5),
    "6": ("Límite de pasos", "ana.soporte", escenario_6),
    "7a": ("Token vencido: renueva una vez", "ana.soporte", escenario_7a),
    "7b": ("Conflicto de versión (409)", "ana.soporte", escenario_7b),
}


async def correr_escenario(numero: str, cfg: Config) -> Resultado:
    titulo, usuario, funcion = ESCENARIOS[numero]
    r = Resultado(numero, titulo, usuario, cfg.transporte)
    with tickets_nuevos_se_borran():  # pase lo que pase, la base queda como estaba
        try:
            await funcion(cfg, r)
        except Exception as e:  # un escenario roto se informa como FAIL, no corta los demás
            r.ok, r.detalle = False, f"FALLÓ con excepción {type(e).__name__}: {e}"
    return r


# --- Salida ----------------------------------------------------------------------------------
def traza(r: Resultado, cfg: Config) -> str:
    lineas = [f"## Escenario {r.numero}: {r.titulo}",
              f"- Usuario: {r.usuario} (rol {rol_de(r.usuario)}) | Transporte: {r.transporte} | "
              f"Decisor: {cfg.decisor} | {cfg.etiqueta_rag}",
              f"- Pregunta: {r.pregunta}"]
    lineas += [f"- Nota: {n}" for n in r.notas]
    lineas.append(f"- Traza: {' -> '.join(r.historial) or '(vacía)'}")
    if r.pausa:
        lineas.append(f"- PAUSA (aprobación humana): {r.pausa['tool']} {r.pausa['args']}")
        lineas.append(f"  Resumen para el humano: {r.pausa['resumen']}")
        lineas.append(f"- Decisión humana: {r.decision_humana}")
    else:
        lineas.append("- Sin pausa (no hubo escritura propuesta)")
    lineas.append("- Respuesta final:")
    lineas += [f"    {linea}" for linea in (r.respuesta or "(sin respuesta)").splitlines()]
    lineas.append(f"- Resultado: {'PASS' if r.ok else 'FAIL'} ({r.detalle})")
    return "\n".join(lineas) + "\n"


def tabla_resumen(resultados: list[Resultado]) -> str:
    filas = ["| Escenario | Título | Resultado | Transporte |", "|---|---|---|---|"]
    filas += [f"| {r.numero} | {r.titulo} | {'PASS' if r.ok else 'FAIL'} | {r.transporte} |" for r in resultados]
    return "\n".join(filas) + "\n"


def codigo_de_salida(resultados: list[Resultado]) -> int:
    return 0 if all(r.ok for r in resultados) else 1


def main() -> int:
    p = argparse.ArgumentParser(description="Los 7 escenarios del agente FibraSur, con traza.")
    p.add_argument("--transporte", choices=["stdio", "http"], default="stdio")
    p.add_argument("--rag", choices=["auto", "real", "demo"], default="auto")
    p.add_argument("--decisor", choices=["reglas", "groq"], default="reglas")
    p.add_argument("--salida", help="guarda la traza en este archivo markdown (p. ej. traza.md)")
    args = p.parse_args()

    buscar_docs, etiqueta_rag = elegir_rag(args.rag)
    llm = None
    if args.decisor == "groq":
        from agente.llm import llm_groq  # la clave se lee recién acá (entorno o agente-fibrasur/.env)
        llm = llm_groq()

    # Con HTTP, el script levanta el servidor MCP en un puerto libre y lo apaga al final.
    servidor = servidor_mcp_http() if args.transporte == "http" else nullcontext(None)
    with servidor as url:
        cfg = Config(args.transporte, url, buscar_docs, args.decisor, llm, etiqueta_rag)
        encabezado = (f"# Escenarios del agente FibraSur\nAPI: {API_URL} | Transporte: {args.transporte}"
                      f"{' (' + url + ')' if url else ''} | Decisor: {args.decisor} | {etiqueta_rag}\n")
        print(encabezado, flush=True)
        partes = [encabezado]
        resultados = []
        for numero in ESCENARIOS:
            r = asyncio.run(correr_escenario(numero, cfg))
            resultados.append(r)
            partes.append(traza(r, cfg))
            print(partes[-1], flush=True)
    partes.append("## Resumen\n" + tabla_resumen(resultados))
    print(partes[-1])
    if args.salida:
        with open(args.salida, "w", encoding="utf-8") as f:
            f.write("\n".join(partes))
    return codigo_de_salida(resultados)


if __name__ == "__main__":
    sys.exit(main())
