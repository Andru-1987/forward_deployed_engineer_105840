package main

// Tests de integración contra un Postgres real (docker compose up -d db).
//   TEST_DATABASE_URL=postgres://fibrasur:fibrasur@localhost:5433/fibrasur go test ./...
// Sin la variable, los tests se saltan. Cada test reinicia la base con la migración.

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

const secretoTest = "secreto-de-test"

func nuevoServidor(t *testing.T, ttl time.Duration) *httptest.Server {
	t.Helper()
	dsn := os.Getenv("TEST_DATABASE_URL")
	if dsn == "" {
		t.Skip("TEST_DATABASE_URL no definida")
	}
	ctx := context.Background()
	pool, err := pgxpool.New(ctx, dsn)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	sql, err := os.ReadFile("migrations/001_init.sql")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, string(sql)); err != nil {
		t.Fatal(err)
	}
	srv := httptest.NewServer(NewApp(pool, []byte(secretoTest), ttl, 0).Routes())
	t.Cleanup(srv.Close)
	return srv
}

func pedirToken(t *testing.T, srv *httptest.Server, rol string) string {
	t.Helper()
	form := url.Values{"grant_type": {"client_credentials"}, "client_id": {"fibrasur-" + rol}, "client_secret": {rol + "-secret"}}
	resp, err := http.PostForm(srv.URL+"/oauth/token", form)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	var out struct {
		AccessToken string `json:"access_token"`
	}
	json.NewDecoder(resp.Body).Decode(&out)
	if resp.StatusCode != 200 || out.AccessToken == "" {
		t.Fatalf("token %s: status %d", rol, resp.StatusCode)
	}
	return out.AccessToken
}

func llamar(t *testing.T, srv *httptest.Server, metodo, ruta, token string, cuerpo any) (int, map[string]any) {
	t.Helper()
	var rd io.Reader
	if cuerpo != nil {
		b, _ := json.Marshal(cuerpo)
		rd = bytes.NewReader(b)
	}
	req, _ := http.NewRequest(metodo, srv.URL+ruta, rd)
	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	raw, _ := io.ReadAll(resp.Body)
	var m map[string]any
	json.Unmarshal(raw, &m) // los listados no son objeto: m queda nil
	return resp.StatusCode, m
}

func esperarError(t *testing.T, status int, m map[string]any, quiero int, codigo string) {
	t.Helper()
	if status != quiero || m["codigo"] != codigo {
		t.Fatalf("quería %d/%s, obtuve %d/%v", quiero, codigo, status, m)
	}
}

func TestTokenCredencialesInvalidas(t *testing.T) {
	srv := nuevoServidor(t, time.Minute)
	form := url.Values{"grant_type": {"client_credentials"}, "client_id": {"fibrasur-soporte"}, "client_secret": {"mala"}}
	resp, _ := http.PostForm(srv.URL+"/oauth/token", form)
	var m map[string]any
	json.NewDecoder(resp.Body).Decode(&m)
	esperarError(t, resp.StatusCode, m, 401, "E-101")
}

func TestSinTokenOTokenBasura(t *testing.T) {
	srv := nuevoServidor(t, time.Minute)
	s, m := llamar(t, srv, "GET", "/tickets/1", "", nil)
	esperarError(t, s, m, 401, "E-102")
	s, m = llamar(t, srv, "GET", "/tickets/1", "no-es-un-jwt", nil)
	esperarError(t, s, m, 401, "E-102")
}

func TestTokenVencido(t *testing.T) {
	srv := nuevoServidor(t, time.Millisecond) // TTL mínimo
	tok := pedirToken(t, srv, "soporte")
	time.Sleep(1100 * time.Millisecond) // exp se mide en segundos
	s, m := llamar(t, srv, "GET", "/tickets/1", tok, nil)
	esperarError(t, s, m, 401, "E-108")
}

func TestRRHHSinScopeRecibe403(t *testing.T) {
	srv := nuevoServidor(t, time.Minute)
	tok := pedirToken(t, srv, "rrhh")
	s, m := llamar(t, srv, "GET", "/tickets", tok, nil)
	esperarError(t, s, m, 403, "E-103")
	s, m = llamar(t, srv, "POST", "/tickets", tok, map[string]any{"cod_cliente": 1, "asunto": "x"})
	esperarError(t, s, m, 403, "E-103")
}

func TestSoporteLeeTicketConFormatoLegacy(t *testing.T) {
	srv := nuevoServidor(t, time.Minute)
	tok := pedirToken(t, srv, "soporte")
	s, m := llamar(t, srv, "GET", "/tickets/1", tok, nil)
	if s != 200 || m["cod_estado"] != "A" || m["version"] != float64(1) {
		t.Fatalf("got %d %v", s, m)
	}
	fecha, _ := m["fecha_alta"].(string)
	if len(fecha) != 10 || fecha[2] != '/' || fecha[5] != '/' {
		t.Fatalf("fecha_alta debe ser dd/mm/yyyy, vino %q", fecha)
	}
	s, m = llamar(t, srv, "GET", "/tickets/999", tok, nil)
	esperarError(t, s, m, 404, "E-106")
}

func TestListarYClientes(t *testing.T) {
	srv := nuevoServidor(t, time.Minute)
	tok := pedirToken(t, srv, "soporte")
	req, _ := http.NewRequest("GET", srv.URL+"/tickets?cod_cliente=2&cod_estado=A", nil)
	req.Header.Set("Authorization", "Bearer "+tok)
	resp, _ := http.DefaultClient.Do(req)
	var lista []map[string]any
	json.NewDecoder(resp.Body).Decode(&lista)
	if resp.StatusCode != 200 || len(lista) != 1 || lista[0]["cod_cliente"] != float64(2) {
		t.Fatalf("listado inesperado: %d %v", resp.StatusCode, lista)
	}
	s, m := llamar(t, srv, "GET", "/clientes/2", tok, nil)
	if s != 200 || m["sla"] != "Oro" {
		t.Fatalf("got %d %v", s, m)
	}
}

func TestCrearTicketYReglaPrioridadCritica(t *testing.T) {
	srv := nuevoServidor(t, time.Minute)
	tok := pedirToken(t, srv, "soporte")
	// Cliente 1 es plan Hogar sin SLA: "critica" no está permitida.
	s, m := llamar(t, srv, "POST", "/tickets", tok, map[string]any{"cod_cliente": 1, "asunto": "Sin servicio", "prioridad": "critica"})
	esperarError(t, s, m, 422, "E-104")
	// Cliente 2 es SLA Oro: sí.
	s, m = llamar(t, srv, "POST", "/tickets", tok, map[string]any{"cod_cliente": 2, "asunto": "Sin servicio", "prioridad": "critica"})
	if s != 201 || m["cod_estado"] != "A" || m["version"] != float64(1) {
		t.Fatalf("got %d %v", s, m)
	}
	// Cliente inexistente y campo desconocido.
	s, m = llamar(t, srv, "POST", "/tickets", tok, map[string]any{"cod_cliente": 99, "asunto": "x"})
	esperarError(t, s, m, 422, "E-104")
	s, m = llamar(t, srv, "POST", "/tickets", tok, map[string]any{"cod_cliente": 2, "asunto": "x", "inventado": 1})
	esperarError(t, s, m, 400, "E-107")
}

func TestCerrarRequiereResolucionYVersion(t *testing.T) {
	srv := nuevoServidor(t, time.Minute)
	tok := pedirToken(t, srv, "soporte")
	s, m := llamar(t, srv, "PUT", "/tickets/2", tok, map[string]any{"version": 1, "cod_estado": "C"})
	esperarError(t, s, m, 422, "E-104")
	s, m = llamar(t, srv, "PUT", "/tickets/2", tok, map[string]any{"version": 1, "cod_estado": "C", "resolucion": "Se reinicio el router"})
	if s != 200 || m["cod_estado"] != "C" || m["version"] != float64(2) {
		t.Fatalf("got %d %v", s, m)
	}
	// Versión vieja: alguien más lo modificó -> 409.
	s, m = llamar(t, srv, "PUT", "/tickets/2", tok, map[string]any{"version": 1, "asunto": "otro"})
	esperarError(t, s, m, 409, "E-105")
	// Sin versión -> 400.
	s, m = llamar(t, srv, "PUT", "/tickets/2", tok, map[string]any{"asunto": "otro"})
	esperarError(t, s, m, 400, "E-107")
}

func TestBorrarSoloAdmin(t *testing.T) {
	srv := nuevoServidor(t, time.Minute)
	soporte := pedirToken(t, srv, "soporte")
	admin := pedirToken(t, srv, "admin")
	s, m := llamar(t, srv, "DELETE", "/tickets/3", soporte, nil)
	esperarError(t, s, m, 403, "E-103")
	s, _ = llamar(t, srv, "DELETE", "/tickets/3", admin, nil)
	if s != 204 {
		t.Fatalf("admin debería borrar, got %d", s)
	}
	s, m = llamar(t, srv, "GET", "/tickets/3", admin, nil)
	esperarError(t, s, m, 404, "E-106")
}

func TestReglasDescribePermisosYReglas(t *testing.T) {
	srv := nuevoServidor(t, time.Minute)
	tok := pedirToken(t, srv, "rrhh") // cualquier token válido puede consultar las reglas
	s, m := llamar(t, srv, "GET", "/reglas", tok, nil)
	if s != 200 || m["reglas"] == nil || m["permisos"] == nil {
		t.Fatalf("got %d %v", s, m)
	}
	if !strings.Contains(toJSON(m), "critica") {
		t.Fatal("las reglas deben mencionar la prioridad critica")
	}
	s, m = llamar(t, srv, "GET", "/reglas", "", nil)
	esperarError(t, s, m, 401, "E-102")
}

func toJSON(v any) string { b, _ := json.Marshal(v); return string(b) }
