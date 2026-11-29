"""Playground de la Mesa de Ayuda IT: probá las reglas del contrato Pydantic sin escribir código.

Instalar una sola vez:   uv add streamlit
Correr:                  uv run streamlit run src/playground.py

Las pestañas 1 a 4 y el modo simulado de la 5 no usan ninguna API ni gastan tokens.
El modo "Proveedor real" usa la clave que cargues en la barra lateral o, si no cargaste
ninguna, la de .env. Las claves nunca se muestran ni se guardan en disco.
"""

import inspect
import json
import logging
import os
import threading

import streamlit as st
from pydantic import BaseModel, ValidationError

import contratos
from configuracion import CONFIG
from contratos import Entrada, Prioridad, Salida, TipoIncidente
from modelo_simulado import ModeloSimulado
from motor import armar_prompt_sistema, describir_errores, extraer_json, procesar
from proveedores import (PROVEEDORES, datos_proveedor, falta_clave, llamar_modelo,
                         proveedor_activo)

st.set_page_config(page_title="Playground · Mesa de Ayuda IT", page_icon="🛠️", layout="wide")

# Reglas que cruzan campos (model_validator de Salida). Si cambiás contratos.py, cambialas acá.
REGLAS_CRUZADAS = [
    "Si **prioridad** es `alta`, **escalar_a_n2** tiene que ser `true`.",
    "Si **confianza** es menor a `0.5`, **escalar_a_n2** tiene que ser `true`.",
]
SALIDA_OK = {
    "tipo": "accesos",
    "prioridad": "media",
    "resumen": "Usuario bloqueado en el sistema de sueldos",
    "pasos_sugeridos": ["Verificar el estado de la cuenta en el directorio",
                        "Desbloquear el usuario y pedir cambio de contraseña"],
    "escalar_a_n2": False,
    "confianza": 0.85,
}


# --- Ayudantes ----------------------------------------------------------------
def validar(modelo: type[BaseModel], datos: dict) -> tuple[BaseModel | None, list[dict]]:
    """Devuelve (objeto, []) si pasa, o (None, errores) si Pydantic lo rechaza."""
    try:
        return modelo.model_validate(datos), []
    except ValidationError as error:
        return None, error.errors(include_url=False)


def tabla_errores(errores: list[dict]) -> None:
    """Una tarjeta por error: qué campo, qué regla rompió y qué valor recibió."""
    for e in errores:
        campo = ".".join(str(p) for p in e["loc"]) or "regla que cruza campos"
        recibido = json.dumps(e.get("input"), ensure_ascii=False, default=str)
        if len(recibido) > 80:
            recibido = recibido[:80] + "…"
        with st.container(border=True):
            st.markdown(f"**{campo}** · `{e['type']}`  \n{e['msg']}")
            st.caption(f"Valor recibido: {recibido}")


def reglas_del_esquema(modelo: type[BaseModel]) -> list[dict]:
    """Lee el JSON Schema que genera Pydantic y lo traduce a una tabla en castellano."""
    esquema = modelo.model_json_schema()
    definiciones = esquema.get("$defs", {})
    obligatorios = set(esquema.get("required", []))
    filas = []
    for nombre, prop in esquema["properties"].items():
        puede_ser_null = False
        if "$ref" in prop:  # los Enum viven en $defs
            prop = {**definiciones[prop["$ref"].split("/")[-1]], **prop}
        if "anyOf" in prop:  # los campos opcionales: "str o null"
            opciones = [o for o in prop["anyOf"] if o.get("type") != "null"]
            puede_ser_null = len(opciones) < len(prop["anyOf"])
            prop = {**(opciones[0] if opciones else {}), **prop}

        reglas = []
        if "minLength" in prop or "maxLength" in prop:
            reglas.append(f"entre {prop.get('minLength', 0)} y {prop.get('maxLength', '∞')} caracteres")
        if "pattern" in prop:
            reglas.append(f"formato {prop['pattern']}")
        if "minimum" in prop or "maximum" in prop:
            reglas.append(f"entre {prop.get('minimum', '-∞')} y {prop.get('maximum', '∞')}")
        if "enum" in prop:
            reglas.append("solo: " + ", ".join(prop["enum"]))
        if "minItems" in prop or "maxItems" in prop:
            reglas.append(f"entre {prop.get('minItems', 0)} y {prop.get('maxItems', '∞')} elementos")

        tipo = prop.get("type", "texto") + (" o null" if puede_ser_null else "")
        filas.append({
            "campo": nombre,
            "tipo": tipo,
            "obligatorio": "sí" if nombre in obligatorios else "no",
            "restricción": " · ".join(reglas) or "—",
            "descripción": prop.get("description", ""),
        })
    return filas


class CapturadorDeLogs(logging.Handler):
    """Junta los WARNING y ERROR que escribe el motor para mostrarlos en pantalla."""

    def __init__(self):
        super().__init__()
        self.registros: list[dict] = []

    def emit(self, registro: logging.LogRecord) -> None:
        self.registros.append({"nivel": registro.levelname, "mensaje": registro.getMessage()})


def correr_motor(datos: dict, proveedor: str, llamar=None) -> tuple[dict, list[dict]]:
    capturador = CapturadorDeLogs()
    logger = logging.getLogger("motor")
    logger.addHandler(capturador)
    try:
        return procesar(datos, proveedor, llamar=llamar), capturador.registros
    finally:
        logger.removeHandler(capturador)


class ConexionCaida:
    """Un 'modelo' que siempre falla como si se cortara internet."""

    def __call__(self, sistema, mensajes, proveedor):
        raise ConnectionError("no se pudo conectar con el proveedor")


# --- Claves cargadas desde la interfaz ---------------------------------------------
# La clave vive solo en st.session_state (la memoria de esta pestaña del navegador).
# No se escribe en .env ni en ningún archivo, y se pierde al recargar la página.
_CANDADO = threading.Lock()


def clave_de_interfaz(proveedor: str) -> str:
    return st.session_state.get(f"clave_{proveedor}", "").strip()


def origen_clave(proveedor: str) -> str | None:
    """De dónde sale la clave: 'interfaz' tiene prioridad sobre '.env'. None si no hay."""
    if clave_de_interfaz(proveedor):
        return "interfaz"
    if not falta_clave(proveedor):
        return ".env"
    return None


def borrar_claves() -> None:
    for nombre in PROVEEDORES:
        st.session_state[f"clave_{nombre}"] = ""


def llamar_con_clave(clave: str):
    """Devuelve una función como llamar_modelo() que usa la clave de la interfaz.

    Los SDK leen la clave del entorno al crear el cliente. Por eso la ponemos en el
    entorno solo durante la llamada y después dejamos todo como estaba. El candado evita
    que dos pestañas abiertas al mismo tiempo se mezclen las claves.
    """
    def llamar(sistema, mensajes, proveedor):
        cambios = {datos_proveedor(proveedor)["variable_clave"]: clave}
        if proveedor == "google":
            cambios["GOOGLE_API_KEY"] = None  # el SDK de Google la prefiere a GEMINI_API_KEY
        with _CANDADO:
            anteriores = {variable: os.environ.get(variable) for variable in cambios}
            try:
                for variable, valor in cambios.items():
                    if valor is None:
                        os.environ.pop(variable, None)
                    else:
                        os.environ[variable] = valor
                return llamar_modelo(sistema, mensajes, proveedor)
            finally:
                for variable, valor in anteriores.items():
                    if valor is None:
                        os.environ.pop(variable, None)
                    else:
                        os.environ[variable] = valor
    return llamar


# --- Barra lateral --------------------------------------------------------------
with st.sidebar:
    st.header("🛠️ Mesa de Ayuda IT")
    st.caption("Motor LLM base · Preentrega 2")
    st.markdown(
        "**Cómo usarlo:** cambiá valores y mirá qué regla de Pydantic los acepta o los "
        "rechaza. Todo se valida en vivo con el mismo `contratos.py` que usa el motor."
    )
    st.divider()
    st.subheader("Proveedores")
    with st.expander("🔑 Cargar mis API keys"):
        st.caption("Pegá solo las que tengas. Quedan en la memoria de esta pestaña: no se "
                   "guardan en disco ni en .env, y se borran al recargar la página. Si cargás "
                   "una, se usa en lugar de la de .env.")
        for nombre in PROVEEDORES:
            st.text_input(f"{nombre} · {datos_proveedor(nombre)['variable_clave']}",
                          key=f"clave_{nombre}", type="password",
                          placeholder="Pegá tu clave acá", autocomplete="off")
        st.button("Borrar las claves cargadas", on_click=borrar_claves, width="stretch")
    ESTADOS = {"interfaz": "✅ clave de la interfaz", ".env": "✅ clave de .env",
               None: "❌ sin clave"}
    for nombre in PROVEEDORES:
        datos = datos_proveedor(nombre)
        st.markdown(f"**{nombre}** · `{datos['modelo']}`  \n"
                    f"{datos['plan']} · {ESTADOS[origen_clave(nombre)]}")
    st.caption("Las claves nunca se muestran en pantalla.")
    st.divider()
    st.caption(f"Prompt: `{CONFIG['prompt']['version']}` · "
               f"reintentos: {CONFIG['motor']['max_reintentos_validacion']}")

st.title("Playground del contrato · Mesa de Ayuda IT")
st.caption("Como técnico de la mesa de ayuda, quiero que cada pedido llegue clasificado, con "
           "prioridad y primeros pasos, para pasar a soporte N2 solo lo urgente o lo que no "
           "está claro.")

tab_contrato, tab_entrada, tab_salida, tab_mapa, tab_motor = st.tabs([
    "1 · El contrato", "2 · Validar la entrada", "3 · Validar la salida",
    "4 · Mapa de la regla de negocio", "5 · El motor completo",
])

# --- 1. El contrato -------------------------------------------------------------
with tab_contrato:
    st.markdown("Estas tablas salen **solas** del código: Pydantic genera un JSON Schema "
                "y el playground lo traduce. Si cambiás una regla en `contratos.py`, "
                "la tabla cambia.")
    st.subheader("Entrada · lo que manda el empleado")
    st.dataframe(reglas_del_esquema(Entrada), hide_index=True, width="stretch")
    st.subheader("Salida · lo que tiene que devolver el modelo")
    st.dataframe(reglas_del_esquema(Salida), hide_index=True, width="stretch")
    if Salida.model_config.get("extra") == "forbid":
        st.info("`extra=\"forbid\"`: si el modelo agrega un campo que no está en el "
                "contrato, la salida es inválida.")

    st.subheader("Reglas de negocio que cruzan campos (`model_validator`)")
    for regla in REGLAS_CRUZADAS:
        st.markdown(f"- {regla}")
    st.caption("Pydantic primero revisa cada campo por separado. Estas reglas se evalúan "
               "solo si todos los campos ya pasaron.")

    with st.expander("Ver el JSON Schema de Salida (es lo que viaja dentro del prompt)"):
        st.json(Salida.model_json_schema())
    with st.expander("Ver el código de contratos.py"):
        st.code(inspect.getsource(contratos), language="python")

# --- 2. Validar la entrada -----------------------------------------------------
EJEMPLOS_ENTRADA = {
    "✅ Válida": ("EMP-0142", "Desde esta mañana no puedo entrar al sistema de sueldos: "
                             "me dice usuario bloqueado."),
    "❌ Legajo mal escrito": ("142", "Desde esta mañana no puedo entrar al sistema de sueldos."),
    "❌ Sin legajo": ("", "La impresora del segundo piso no imprime desde ayer."),
    "❌ Mensaje muy corto": ("EMP-0315", "no anda"),
    "❌ Todo mal": ("emp-15", "ayuda"),
}
st.session_state.setdefault("legajo", EJEMPLOS_ENTRADA["✅ Válida"][0])
st.session_state.setdefault("mensaje", EJEMPLOS_ENTRADA["✅ Válida"][1])


def cargar_entrada(nombre: str) -> None:
    st.session_state.legajo, st.session_state.mensaje = EJEMPLOS_ENTRADA[nombre]


def datos_de_entrada() -> dict:
    """Si el legajo queda vacío no se manda: así se ve el error de campo obligatorio."""
    datos = {"mensaje": st.session_state.mensaje}
    if st.session_state.legajo.strip():
        datos["legajo"] = st.session_state.legajo.strip()
    return datos


with tab_entrada:
    st.markdown("La entrada se valida **antes** de llamar al modelo. Si no pasa, el motor "
                "corta acá y no gasta ni un token.")
    st.caption("Probá un ejemplo:")
    for col, nombre in zip(st.columns(len(EJEMPLOS_ENTRADA)), EJEMPLOS_ENTRADA):
        col.button(nombre, on_click=cargar_entrada, args=(nombre,), width="stretch")

    col_form, col_resultado = st.columns([3, 2])
    with col_form:
        st.text_input("legajo", key="legajo", placeholder="EMP-1234")
        st.caption("Patrón `^EMP-\\d{4}$`: las letras EMP en mayúscula, un guion y exactamente "
                   "4 números. Es obligatorio: dejalo vacío para ver el error.")
        st.text_area("mensaje", key="mensaje", height=140)
        largo = len(st.session_state.mensaje)
        st.caption(f"{largo} caracteres · permitido: entre 15 y 1500")
        st.progress(min(largo / 1500, 1.0))
    with col_resultado:
        try:
            entrada, error = Entrada.model_validate(datos_de_entrada()), None
        except ValidationError as e:
            entrada, error = None, e
        if entrada:
            st.success("Entrada válida: el motor la manda al modelo.")
            st.json(entrada.model_dump())
        else:
            st.error(f"Entrada inválida · etapa VALIDACION_ENTRADA · 0 tokens · "
                     f"{error.error_count()} error(es)")
            tabla_errores(error.errors(include_url=False))
            with st.expander("Lo que devuelve el motor en `errores`"):
                st.json(describir_errores(error))

# --- 3. Validar la salida ------------------------------------------------------
def a_texto(datos: dict) -> str:
    return json.dumps(datos, ensure_ascii=False, indent=2)


EJEMPLOS_TEXTO = {
    "✅ Correcta": a_texto(SALIDA_OK),
    "✅ Con ```json": "Acá está la ficha:\n```json\n" + a_texto(
        {**SALIDA_OK, "tipo": "hardware", "resumen": "La impresora del segundo piso no imprime",
         "pasos_sugeridos": ["Revisar la cola de impresión", "Reiniciar la impresora"],
         "prioridad": "baja"}) + "\n```",
    "❌ Alta sin escalar": a_texto({**SALIDA_OK, "tipo": "red", "prioridad": "alta",
                                   "resumen": "Se cayó el wifi del piso 3"}),
    "❌ Cinco pasos": a_texto({**SALIDA_OK, "pasos_sugeridos": [
        "Paso 1", "Paso 2", "Paso 3", "Paso 4", "Paso 5"]}),
    "❌ Varios errores": a_texto({"tipo": "impresora", "prioridad": "urgente", "resumen": "Mal",
                                 "pasos_sugeridos": [], "escalar_a_n2": False,
                                 "confianza": 1.4}),
    "❌ Campo extra": a_texto({**SALIDA_OK, "area": "Recursos Humanos"}),
    "❌ JSON roto": '{"tipo": "accesos", "prioridad": "media", "resumen": "Usuario',
}
st.session_state.setdefault("texto_modelo", EJEMPLOS_TEXTO["✅ Correcta"])


def cargar_texto(nombre: str) -> None:
    st.session_state.texto_modelo = EJEMPLOS_TEXTO[nombre]


with tab_salida:
    st.markdown("Hacé de cuenta que **vos sos el modelo**: armá una respuesta y mirá si el "
                "contrato la acepta. Esto es exactamente lo que pasa después de cada llamada.")
    modo = st.radio("¿Cómo querés armar la respuesta?",
                    ["Con controles", "Pegando el texto que devolvió el modelo"],
                    horizontal=True)

    if modo == "Con controles":
        col_form, col_resultado = st.columns([3, 2])
        with col_form:
            c1, c2 = st.columns(2)
            tipo = c1.selectbox("tipo", [t.value for t in TipoIncidente] + ["impresora"],
                                index=2, help="'impresora' no existe en el Enum: probalo")
            prioridad = c2.selectbox("prioridad", [p.value for p in Prioridad] + ["urgente"],
                                     index=1, help="'urgente' no existe en el Enum: probalo")
            resumen = st.text_input("resumen", SALIDA_OK["resumen"])
            st.caption(f"{len(resumen)} caracteres · permitido: entre 10 y 120")
            pasos_texto = st.text_area("pasos_sugeridos (uno por línea)",
                                       "\n".join(SALIDA_OK["pasos_sugeridos"]), height=120)
            pasos = [p.strip() for p in pasos_texto.splitlines() if p.strip()]
            st.caption(f"{len(pasos)} paso(s) · permitido: entre 1 y 4")
            escalar = st.toggle("escalar_a_n2", value=False)
            confianza = st.slider("confianza", -0.5, 1.5, 0.85, 0.05,
                                  help="El contrato acepta de 0 a 1. Probá salirte.")
            agregar_extra = st.checkbox("Agregar un campo que no está en el contrato (area)")
            omitir = st.checkbox("Olvidarse de resumen")

        salida_dict = {"tipo": tipo, "prioridad": prioridad, "resumen": resumen,
                       "pasos_sugeridos": pasos, "escalar_a_n2": escalar,
                       "confianza": round(confianza, 2)}
        if agregar_extra:
            salida_dict["area"] = "Recursos Humanos"
        if omitir:
            salida_dict.pop("resumen")

        with col_resultado:
            st.caption("JSON que 'devolvió el modelo':")
            st.code(json.dumps(salida_dict, ensure_ascii=False, indent=2), language="json")
            salida, errores = validar(Salida, salida_dict)
            if salida:
                st.success("Salida válida: el motor la devuelve con ok = true.")
            else:
                st.error(f"Salida inválida · {len(errores)} error(es) · el motor reintentaría")
                tabla_errores(errores)
                if all(e["loc"] for e in errores):
                    st.caption("Ojo: si arreglás estos campos, todavía falta pasar las reglas "
                               "que cruzan campos.")

    else:
        st.caption("Probá un ejemplo:")
        for col, nombre in zip(st.columns(len(EJEMPLOS_TEXTO)), EJEMPLOS_TEXTO):
            col.button(nombre, on_click=cargar_texto, args=(nombre,), width="stretch")
        col_form, col_resultado = st.columns(2)
        with col_form:
            st.text_area("Texto crudo del modelo", key="texto_modelo", height=260)
        with col_resultado:
            limpio = extraer_json(st.session_state.texto_modelo)
            st.caption("Paso 1 · `extraer_json()` se queda con lo que está entre { y }:")
            st.code(limpio, language="json")
            st.caption("Paso 2 · `Salida.model_validate_json()`:")
            try:
                Salida.model_validate_json(limpio)
                st.success("Salida válida.")
            except ValidationError as error:
                errores = error.errors(include_url=False)
                st.error(f"Salida inválida · {len(errores)} error(es)")
                tabla_errores(errores)

# --- 4. Mapa de la regla de negocio -------------------------------------------
with tab_mapa:
    st.markdown("¿Cuándo puede el modelo responder **`escalar_a_n2: false`**? "
                "Cada celda es una validación real contra `Salida`.")
    niveles = [round(x * 0.1, 1) for x in range(11)]
    filas = []
    for prio in Prioridad:
        fila = {"prioridad": prio.value}
        for nivel in niveles:
            ok, _ = validar(Salida, {**SALIDA_OK, "prioridad": prio.value,
                                     "escalar_a_n2": False, "confianza": nivel})
            fila[f"{nivel:.1f}"] = "✅" if ok else "🔒"
        filas.append(fila)
    st.dataframe(filas, hide_index=True, width="stretch")
    st.markdown("✅ el técnico lo resuelve sin N2 · 🔒 Pydantic obliga a escalar "
                "(`escalar_a_n2: true`)")
    st.caption("Columnas: confianza. La frontera en 0.5 y la fila 'alta' salen del "
               "model_validator de contratos.py. El tipo de incidente no cambia nada: la regla "
               "solo mira prioridad y confianza. Con escalar_a_n2: true, todas las celdas son "
               "válidas.")

# --- 5. El motor completo ------------------------------------------------------
# Prioridad alta sin escalar: rompe la regla de negocio (igual que src/demo_reintento.py).
MAL = a_texto({**SALIDA_OK, "tipo": "red", "prioridad": "alta",
               "resumen": "Se cayó el wifi del piso 3",
               "pasos_sugeridos": ["Reiniciar el access point del piso 3"]})
BIEN = MAL.replace('"escalar_a_n2": false', '"escalar_a_n2": true')
ESCENARIOS = {
    "Responde bien al primer intento": [BIEN],
    "Responde mal y el reintento lo corrige": [MAL, BIEN],
    "Responde mal dos veces: error estructurado": [MAL, MAL],
    "Se corta la conexión con el proveedor": None,
}

with tab_motor:
    st.markdown("El recorrido completo de `procesar()`: validar la entrada → revisar la "
                "configuración → llamar al modelo → validar la salida → un reintento.")
    st.caption("Usa el pedido de la pestaña 2. Cambiala ahí para probar una entrada inválida.")
    st.json(datos_de_entrada())

    modo_motor = st.radio("Modelo", ["Simulado (sin API, sin costo)", "Proveedor real"],
                          horizontal=True)
    llamar = None
    if modo_motor.startswith("Simulado"):
        escenario = st.selectbox("Escenario", list(ESCENARIOS))
        proveedor = proveedor_activo()
        respuestas = ESCENARIOS[escenario]
        llamar = ModeloSimulado(respuestas) if respuestas else ConexionCaida()
        st.caption(f"Tokens simulados: 900 de entrada y 120 de salida por intento. "
                   f"El costo se calcula con la tarifa de {proveedor}.")
    else:
        proveedor = st.selectbox("Proveedor", PROVEEDORES,
                                 index=PROVEEDORES.index(proveedor_activo()))
        datos = datos_proveedor(proveedor)
        origen = origen_clave(proveedor)
        st.caption(f"Modelo `{datos['modelo']}` · plan {datos['plan']}")
        if origen == "interfaz":
            llamar = llamar_con_clave(clave_de_interfaz(proveedor))
            st.caption("🔑 Usa la clave que cargaste en la barra lateral.")
        elif origen == ".env":
            st.caption("🔑 Usa la clave de .env.")
        else:
            st.warning(f"Falta la clave de {proveedor}. Cargala en la barra lateral "
                       f"(🔑 Cargar mis API keys) o en .env como {datos['variable_clave']}. "
                       "Igual podés correrlo: vas a ver el error estructurado de CONFIGURACION.")

    if st.button("▶ Correr el motor", type="primary"):
        resultado, logs = correr_motor(datos_de_entrada(), proveedor, llamar)
        usadas = llamar.respuestas[:llamar.llamadas] if isinstance(llamar, ModeloSimulado) else []
        st.session_state.corrida = (resultado, logs, usadas)

    if "corrida" in st.session_state:
        resultado, logs, usadas = st.session_state.corrida
        etapa = resultado["etapa"]

        pasos = {
            "1 · Validar entrada": "❌" if etapa == "VALIDACION_ENTRADA" else "✅",
            "2 · Configuración y clave": ("⏭️" if etapa == "VALIDACION_ENTRADA"
                                          else "❌" if etapa == "CONFIGURACION"
                                          and resultado["intentos"] == 0 else "✅"),
            "3 · Llamar al modelo": ("⏭️" if resultado["intentos"] == 0
                                     else "✅" if etapa in ("OK", "VALIDACION_SALIDA")
                                     else "❌"),
            "4 · Validar salida": ("✅" if etapa == "OK" else "❌" if etapa == "VALIDACION_SALIDA"
                                   else "⏭️"),
        }
        for col, (paso, icono) in zip(st.columns(4), pasos.items()):
            col.markdown(f"### {icono}\n{paso}")

        if resultado["ok"]:
            st.success(f"ok = true · etapa {etapa}")
        else:
            st.error(f"ok = false · etapa {etapa}")

        m = st.columns(5)
        m[0].metric("Intentos", resultado["intentos"])
        m[1].metric("Tokens entrada", resultado["tokens_entrada"])
        m[2].metric("Tokens salida", resultado["tokens_salida"])
        m[3].metric("Costo USD", f"{resultado['costo_usd']:.6f}")
        m[4].metric("Latencia ms", resultado["latencia_ms"])

        col_izq, col_der = st.columns(2)
        with col_izq:
            if usadas:
                st.subheader("Lo que respondió el modelo simulado")
                for n, texto in enumerate(usadas, start=1):
                    st.caption(f"Intento {n}")
                    st.code(texto, language="json")
            st.subheader("Logs del motor")
            if logs:
                st.dataframe(logs, hide_index=True, width="stretch")
            else:
                st.caption("Sin advertencias ni errores.")
        with col_der:
            st.subheader("Lo que devuelve procesar()")
            st.json(resultado)

    with st.expander("Ver el prompt de sistema que recibe el modelo"):
        st.code(armar_prompt_sistema(), language="markdown")
