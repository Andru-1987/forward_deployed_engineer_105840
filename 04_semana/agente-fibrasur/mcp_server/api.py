"""Wrapper de la API legacy de FibraSur.

Esta capa es el "pegamento anticorrupción": convierte las rarezas del legacy
(cod_estado 'A'/'C', fechas dd/mm/yyyy, envelope de error propio) en datos limpios
y errores accionables para el modelo. No decide permisos: eso lo hace la API.
"""
from __future__ import annotations

from typing import Any

import httpx

ESTADO_A_LEGACY = {"abierto": "A", "cerrado": "C"}
ESTADO_DE_LEGACY = {v: k for k, v in ESTADO_A_LEGACY.items()}

# código de error de la API -> consejo para el agente (el LLM lee esto)
CONSEJOS = {
    "E-101": "Credenciales invalidas.",
    "E-102": "Token ausente o invalido: hay que autenticarse de nuevo.",
    "E-103": "Permiso denegado para este rol: no reintentar, informar al usuario.",
    "E-104": "Regla de negocio violada: corregir los datos o informar al usuario.",
    "E-105": "Conflicto de version: volver a consultar el ticket y reintentar con la version nueva.",
    "E-106": "Recurso no encontrado.",
    "E-107": "Pedido mal formado: revisar los argumentos.",
    "E-108": "Token vencido: hay que renovar el token y reintentar una vez.",
}


class ApiError(Exception):
    """Error de la API legacy, ya traducido a un mensaje que el agente pueda usar."""

    def __init__(self, codigo: str, mensaje: str):
        self.codigo, self.mensaje = codigo, mensaje
        super().__init__(f"[{codigo}] {CONSEJOS.get(codigo, 'Error de la API.')} Detalle: {mensaje}")


def _fecha_iso(dd_mm_yyyy: str) -> str:
    dia, mes, anio = dd_mm_yyyy.split("/")
    return f"{anio}-{mes}-{dia}"


def _normalizar_ticket(t: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in t.items() if k not in ("cod_estado", "fecha_alta")}
    out["estado"] = ESTADO_DE_LEGACY.get(t["cod_estado"], t["cod_estado"])
    out["fecha_alta"] = _fecha_iso(t["fecha_alta"])
    return out


class ClienteApi:
    def __init__(self, base_url: str, transport: httpx.AsyncBaseTransport | None = None, timeout: float = 5.0):
        self._http = httpx.AsyncClient(base_url=base_url, transport=transport, timeout=timeout)

    async def _pedir(self, metodo: str, ruta: str, token: str, **kw: Any) -> Any:
        try:
            r = await self._http.request(metodo, ruta, headers={"Authorization": f"Bearer {token}"}, **kw)
        except httpx.HTTPError as e:  # caída, timeout, DNS...
            raise ApiError("E-NET", f"la API legacy no responde ({type(e).__name__})") from e
        if r.is_success:
            return r.json()
        try:
            cuerpo = r.json()
            raise ApiError(cuerpo["codigo"], cuerpo["mensaje"])
        except (ValueError, KeyError):
            raise ApiError(f"HTTP-{r.status_code}", r.text[:200]) from None

    # --- lectura ---------------------------------------------------------
    async def consultar_cliente(self, token: str, cod_cliente: int) -> dict[str, Any]:
        return await self._pedir("GET", f"/clientes/{cod_cliente}", token)

    async def listar_tickets(self, token: str, cod_cliente: int | None = None, estado: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {}
        if cod_cliente is not None:
            params["cod_cliente"] = cod_cliente
        if estado is not None:
            params["cod_estado"] = ESTADO_A_LEGACY[estado]
        return [_normalizar_ticket(t) for t in await self._pedir("GET", "/tickets", token, params=params)]

    async def consultar_ticket(self, token: str, ticket_id: int) -> dict[str, Any]:
        return _normalizar_ticket(await self._pedir("GET", f"/tickets/{ticket_id}", token))

    async def reglas(self, token: str) -> dict[str, Any]:
        return await self._pedir("GET", "/reglas", token)

    # --- escritura -------------------------------------------------------
    async def crear_ticket(self, token: str, cod_cliente: int, asunto: str, descripcion: str = "", prioridad: str = "media") -> dict[str, Any]:
        cuerpo = {"cod_cliente": cod_cliente, "asunto": asunto, "descripcion": descripcion, "prioridad": prioridad}
        return _normalizar_ticket(await self._pedir("POST", "/tickets", token, json=cuerpo))

    async def actualizar_ticket(self, token: str, ticket_id: int, version: int, *, asunto: str | None = None,
                                descripcion: str | None = None, prioridad: str | None = None,
                                estado: str | None = None, resolucion: str | None = None) -> dict[str, Any]:
        cuerpo: dict[str, Any] = {"version": version}
        for campo, valor in (("asunto", asunto), ("descripcion", descripcion), ("prioridad", prioridad), ("resolucion", resolucion)):
            if valor is not None:
                cuerpo[campo] = valor
        if estado is not None:
            cuerpo["cod_estado"] = ESTADO_A_LEGACY[estado]
        return _normalizar_ticket(await self._pedir("PUT", f"/tickets/{ticket_id}", token, json=cuerpo))
