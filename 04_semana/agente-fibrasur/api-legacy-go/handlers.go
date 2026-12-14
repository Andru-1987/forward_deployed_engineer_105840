package main

import (
	"encoding/json"
	"errors"
	"net/http"
	"strconv"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

type App struct {
	db       *pgxpool.Pool
	secreto  []byte
	ttl      time.Duration
	latencia time.Duration // latencia artificial: simula un sistema lento
}

func NewApp(db *pgxpool.Pool, secreto []byte, ttl, latencia time.Duration) *App {
	return &App{db: db, secreto: secreto, ttl: ttl, latencia: latencia}
}

func (a *App) Routes() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("POST /oauth/token", a.token)
	mux.HandleFunc("GET /reglas", a.autenticar(a.reglas))
	mux.HandleFunc("GET /clientes/{id}", a.requiere("tickets:read", a.obtenerCliente))
	mux.HandleFunc("GET /tickets", a.requiere("tickets:read", a.listarTickets))
	mux.HandleFunc("GET /tickets/{id}", a.requiere("tickets:read", a.obtenerTicket))
	mux.HandleFunc("POST /tickets", a.requiere("tickets:write", a.crearTicket))
	mux.HandleFunc("PUT /tickets/{id}", a.requiere("tickets:write", a.actualizarTicket))
	mux.HandleFunc("DELETE /tickets/{id}", a.requiere("tickets:delete", a.borrarTicket))
	// Documentación pública (sin token): no expone datos, solo el contrato. Ver docs.go.
	mux.HandleFunc("GET /openapi.yaml", a.openapi)
	mux.HandleFunc("GET /docs", a.docs)
	return a.conLatencia(mux)
}

func (a *App) conLatencia(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if a.latencia > 0 {
			time.Sleep(a.latencia)
		}
		next.ServeHTTP(w, r)
	})
}

// --- Modelo ----------------------------------------------------------------

type Cliente struct {
	CodCliente  int     `json:"cod_cliente"`
	RazonSocial string  `json:"razon_social"`
	Plan        string  `json:"plan"`
	SLA         *string `json:"sla"`
}

type Ticket struct {
	ID          int     `json:"id"`
	CodCliente  int     `json:"cod_cliente"`
	Asunto      string  `json:"asunto"`
	Descripcion string  `json:"descripcion"`
	Prioridad   string  `json:"prioridad"`
	CodEstado   string  `json:"cod_estado"`
	Resolucion  *string `json:"resolucion"`
	FechaAlta   string  `json:"fecha_alta"` // dd/mm/yyyy (legacy)
	Version     int     `json:"version"`
}

const colsTicket = `id, cod_cliente, asunto, descripcion, prioridad, cod_estado, resolucion, to_char(fecha_alta, 'DD/MM/YYYY'), version`

func escanearTicket(row pgx.Row) (Ticket, error) {
	var t Ticket
	err := row.Scan(&t.ID, &t.CodCliente, &t.Asunto, &t.Descripcion, &t.Prioridad, &t.CodEstado, &t.Resolucion, &t.FechaAlta, &t.Version)
	return t, err
}

// --- Helpers HTTP ----------------------------------------------------------

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	json.NewEncoder(w).Encode(v)
}

// Envelope de error propio del legacy: {"codigo": "E-xxx", "mensaje": "..."}.
func writeErr(w http.ResponseWriter, status int, codigo, mensaje string) {
	writeJSON(w, status, map[string]string{"codigo": codigo, "mensaje": mensaje})
}

func idDeRuta(w http.ResponseWriter, r *http.Request) (int, bool) {
	id, err := strconv.Atoi(r.PathValue("id"))
	if err != nil {
		writeErr(w, 400, "E-107", "el id debe ser numerico")
		return 0, false
	}
	return id, true
}

func leerJSON(w http.ResponseWriter, r *http.Request, destino any) bool {
	dec := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<20))
	dec.DisallowUnknownFields()
	if err := dec.Decode(destino); err != nil {
		writeErr(w, 400, "E-107", "JSON invalido: "+err.Error())
		return false
	}
	return true
}

func (a *App) clientePorID(r *http.Request, id int) (Cliente, error) {
	var c Cliente
	err := a.db.QueryRow(r.Context(),
		`SELECT cod_cliente, razon_social, plan, sla FROM clientes WHERE cod_cliente = $1`, id).
		Scan(&c.CodCliente, &c.RazonSocial, &c.Plan, &c.SLA)
	return c, err
}

func errorInterno(w http.ResponseWriter, err error) {
	writeErr(w, 500, "E-500", "error interno: "+err.Error())
}

// --- Handlers --------------------------------------------------------------

func (a *App) obtenerCliente(w http.ResponseWriter, r *http.Request) {
	id, ok := idDeRuta(w, r)
	if !ok {
		return
	}
	c, err := a.clientePorID(r, id)
	if errors.Is(err, pgx.ErrNoRows) {
		writeErr(w, 404, "E-106", "cliente no encontrado")
		return
	} else if err != nil {
		errorInterno(w, err)
		return
	}
	writeJSON(w, 200, c)
}

func (a *App) listarTickets(w http.ResponseWriter, r *http.Request) {
	consulta := `SELECT ` + colsTicket + ` FROM tickets
	             WHERE ($1 = 0 OR cod_cliente = $1) AND ($2 = '' OR cod_estado = $2) ORDER BY id`
	cod, _ := strconv.Atoi(r.URL.Query().Get("cod_cliente"))
	filas, err := a.db.Query(r.Context(), consulta, cod, r.URL.Query().Get("cod_estado"))
	if err != nil {
		errorInterno(w, err)
		return
	}
	defer filas.Close()
	tickets := []Ticket{}
	for filas.Next() {
		t, err := escanearTicket(filas)
		if err != nil {
			errorInterno(w, err)
			return
		}
		tickets = append(tickets, t)
	}
	writeJSON(w, 200, tickets)
}

func (a *App) obtenerTicket(w http.ResponseWriter, r *http.Request) {
	id, ok := idDeRuta(w, r)
	if !ok {
		return
	}
	t, err := escanearTicket(a.db.QueryRow(r.Context(), `SELECT `+colsTicket+` FROM tickets WHERE id = $1`, id))
	if errors.Is(err, pgx.ErrNoRows) {
		writeErr(w, 404, "E-106", "ticket no encontrado")
		return
	} else if err != nil {
		errorInterno(w, err)
		return
	}
	writeJSON(w, 200, t)
}

func (a *App) crearTicket(w http.ResponseWriter, r *http.Request) {
	var in struct {
		CodCliente  int    `json:"cod_cliente"`
		Asunto      string `json:"asunto"`
		Descripcion string `json:"descripcion"`
		Prioridad   string `json:"prioridad"`
	}
	if !leerJSON(w, r, &in) {
		return
	}
	if in.Asunto == "" {
		writeErr(w, 400, "E-107", "asunto es obligatorio")
		return
	}
	if in.Prioridad == "" {
		in.Prioridad = "media"
	}
	cliente, err := a.clientePorID(r, in.CodCliente)
	if errors.Is(err, pgx.ErrNoRows) {
		writeErr(w, 422, "E-104", "el cliente no existe")
		return
	} else if err != nil {
		errorInterno(w, err)
		return
	}
	if msg, ok := reglaPrioridad(in.Prioridad, cliente.SLA); !ok {
		writeErr(w, 422, "E-104", msg)
		return
	}
	t, err := escanearTicket(a.db.QueryRow(r.Context(),
		`INSERT INTO tickets (cod_cliente, asunto, descripcion, prioridad) VALUES ($1,$2,$3,$4) RETURNING `+colsTicket,
		in.CodCliente, in.Asunto, in.Descripcion, in.Prioridad))
	if err != nil {
		errorInterno(w, err)
		return
	}
	writeJSON(w, 201, t)
}

func (a *App) actualizarTicket(w http.ResponseWriter, r *http.Request) {
	id, ok := idDeRuta(w, r)
	if !ok {
		return
	}
	var in struct {
		Version     *int    `json:"version"`
		Asunto      *string `json:"asunto"`
		Descripcion *string `json:"descripcion"`
		Prioridad   *string `json:"prioridad"`
		CodEstado   *string `json:"cod_estado"`
		Resolucion  *string `json:"resolucion"`
	}
	if !leerJSON(w, r, &in) {
		return
	}
	if in.Version == nil {
		writeErr(w, 400, "E-107", "version es obligatoria (la version actual del ticket)")
		return
	}
	t, err := escanearTicket(a.db.QueryRow(r.Context(), `SELECT `+colsTicket+` FROM tickets WHERE id = $1`, id))
	if errors.Is(err, pgx.ErrNoRows) {
		writeErr(w, 404, "E-106", "ticket no encontrado")
		return
	} else if err != nil {
		errorInterno(w, err)
		return
	}
	if *in.Version != t.Version {
		writeErr(w, 409, "E-105", "conflicto de version: el ticket esta en la version "+strconv.Itoa(t.Version))
		return
	}

	// Aplicar los cambios pedidos sobre el estado actual y validar el resultado.
	if in.Asunto != nil {
		t.Asunto = *in.Asunto
	}
	if in.Descripcion != nil {
		t.Descripcion = *in.Descripcion
	}
	if in.Prioridad != nil {
		t.Prioridad = *in.Prioridad
	}
	if in.CodEstado != nil {
		t.CodEstado = *in.CodEstado
	}
	if in.Resolucion != nil {
		t.Resolucion = in.Resolucion
	}
	if t.Asunto == "" {
		writeErr(w, 400, "E-107", "asunto no puede quedar vacio")
		return
	}
	if t.CodEstado != "A" && t.CodEstado != "C" {
		writeErr(w, 422, "E-104", "cod_estado debe ser A o C")
		return
	}
	if t.CodEstado == "C" && (t.Resolucion == nil || *t.Resolucion == "") {
		writeErr(w, 422, "E-104", "no se puede cerrar un ticket sin resolucion")
		return
	}
	cliente, err := a.clientePorID(r, t.CodCliente)
	if err != nil {
		errorInterno(w, err)
		return
	}
	if msg, ok := reglaPrioridad(t.Prioridad, cliente.SLA); !ok {
		writeErr(w, 422, "E-104", msg)
		return
	}

	// El WHERE version = $n protege de una escritura concurrente entre el SELECT y el UPDATE.
	actualizado, err := escanearTicket(a.db.QueryRow(r.Context(),
		`UPDATE tickets SET asunto=$1, descripcion=$2, prioridad=$3, cod_estado=$4, resolucion=$5, version=version+1
		 WHERE id=$6 AND version=$7 RETURNING `+colsTicket,
		t.Asunto, t.Descripcion, t.Prioridad, t.CodEstado, t.Resolucion, id, *in.Version))
	if errors.Is(err, pgx.ErrNoRows) {
		writeErr(w, 409, "E-105", "conflicto de version: el ticket cambio mientras se actualizaba")
		return
	} else if err != nil {
		errorInterno(w, err)
		return
	}
	writeJSON(w, 200, actualizado)
}

func (a *App) borrarTicket(w http.ResponseWriter, r *http.Request) {
	id, ok := idDeRuta(w, r)
	if !ok {
		return
	}
	res, err := a.db.Exec(r.Context(), `DELETE FROM tickets WHERE id = $1`, id)
	if err != nil {
		errorInterno(w, err)
		return
	}
	if res.RowsAffected() == 0 {
		writeErr(w, 404, "E-106", "ticket no encontrado")
		return
	}
	w.WriteHeader(204)
}
