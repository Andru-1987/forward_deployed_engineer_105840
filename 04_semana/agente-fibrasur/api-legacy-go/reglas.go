package main

import (
	"net/http"
	"slices"
)

// Las "manchas de legacy" de esta API, a propósito (el MCP las normaliza):
//   - cod_estado es 'A'/'C' en vez de un texto o booleano.
//   - fecha_alta viaja como dd/mm/yyyy.
//   - los errores usan su propio envelope {"codigo","mensaje"}, no el estándar.
//   - la concurrencia se maneja con un campo "version" que el cliente debe devolver.

var prioridades = []string{"baja", "media", "alta", "critica"}

// reglaPrioridad: "critica" solo para clientes con SLA Oro o Plata.
func reglaPrioridad(prioridad string, sla *string) (string, bool) {
	if !slices.Contains(prioridades, prioridad) {
		return "prioridad invalida: use baja, media, alta o critica", false
	}
	if prioridad == "critica" && (sla == nil || (*sla != "Oro" && *sla != "Plata")) {
		return "la prioridad critica solo aplica a clientes con SLA Oro o Plata", false
	}
	return "", true
}

// GET /reglas: el contrato de negocio y de permisos, legible por humanos y por el agente.
func (a *App) reglas(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, 200, map[string]any{
		"estados":     map[string]string{"A": "abierto", "C": "cerrado"},
		"prioridades": prioridades,
		"permisos": map[string]string{
			"GET /clientes/{id}":   "tickets:read",
			"GET /tickets":         "tickets:read",
			"GET /tickets/{id}":    "tickets:read",
			"POST /tickets":        "tickets:write",
			"PUT /tickets/{id}":    "tickets:write",
			"DELETE /tickets/{id}": "tickets:delete",
			"rol soporte":          "tickets:read tickets:write",
			"rol rrhh":             "sin acceso a tickets",
			"rol admin":            "tickets:read tickets:write tickets:delete",
		},
		"reglas": []string{
			"La prioridad critica solo se permite para clientes con SLA Oro o Plata.",
			"Un ticket no se puede cerrar (cod_estado=C) sin una resolucion no vacia.",
			"Para actualizar un ticket hay que enviar la version actual; si cambio, la API responde 409 (E-105).",
			"Los tokens vencen: ante 401 E-108 hay que pedir un token nuevo.",
		},
		"errores": map[string]string{
			"E-101": "credenciales invalidas", "E-102": "token ausente o invalido", "E-103": "scope insuficiente (403)",
			"E-104": "regla de negocio violada (422)", "E-105": "conflicto de version (409)",
			"E-106": "no encontrado (404)", "E-107": "pedido mal formado (400)", "E-108": "token vencido (401)",
		},
	})
}
