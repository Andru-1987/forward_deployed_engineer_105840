package main

// Tests de la documentación (/docs y /openapi.yaml). No necesitan Postgres: estas rutas no tocan la base.

import (
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"regexp"
	"strings"
	"testing"
	"time"
)

func servidorSinBase(t *testing.T) *httptest.Server {
	t.Helper()
	srv := httptest.NewServer(NewApp(nil, []byte(secretoTest), time.Minute, 0).Routes())
	t.Cleanup(srv.Close)
	return srv
}

func getSinToken(t *testing.T, url string) (*http.Response, string) {
	t.Helper()
	resp, err := http.Get(url)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	cuerpo, _ := io.ReadAll(resp.Body)
	return resp, string(cuerpo)
}

func TestOpenAPISinToken(t *testing.T) {
	srv := servidorSinBase(t)
	resp, cuerpo := getSinToken(t, srv.URL+"/openapi.yaml")
	if resp.StatusCode != 200 {
		t.Fatalf("status %d, quería 200", resp.StatusCode)
	}
	if ct := resp.Header.Get("Content-Type"); !strings.HasPrefix(ct, "application/yaml") {
		t.Fatalf("Content-Type %q, quería application/yaml", ct)
	}
	if !strings.HasPrefix(cuerpo, "openapi: 3.") {
		t.Fatalf("el cuerpo no es un OpenAPI 3: %.40q", cuerpo)
	}
}

func TestDocsSinToken(t *testing.T) {
	srv := servidorSinBase(t)
	resp, cuerpo := getSinToken(t, srv.URL+"/docs")
	if resp.StatusCode != 200 {
		t.Fatalf("status %d, quería 200", resp.StatusCode)
	}
	if ct := resp.Header.Get("Content-Type"); !strings.HasPrefix(ct, "text/html") {
		t.Fatalf("Content-Type %q, quería text/html", ct)
	}
	for _, esperado := range []string{"swagger-ui", `url: "/openapi.yaml"`} {
		if !strings.Contains(cuerpo, esperado) {
			t.Fatalf("/docs no contiene %q", esperado)
		}
	}
}

// Las rutas existentes siguen protegidas: documentar no abre la API.
func TestRutaProtegidaSigueSinTokenRechazada(t *testing.T) {
	srv := servidorSinBase(t)
	resp, cuerpo := getSinToken(t, srv.URL+"/reglas")
	if resp.StatusCode != 401 || !strings.Contains(cuerpo, "E-102") {
		t.Fatalf("status %d cuerpo %s, quería 401 E-102", resp.StatusCode, cuerpo)
	}
}

// Cada ruta de la API (handlers.go) tiene que estar en openapi.yaml con su método:
// si alguien agrega un endpoint y no lo documenta, este test falla.
func TestOpenAPICubreTodasLasRutas(t *testing.T) {
	fuente, err := os.ReadFile("handlers.go")
	if err != nil {
		t.Fatal(err)
	}
	spec, err := os.ReadFile("openapi.yaml")
	if err != nil {
		t.Fatal(err)
	}
	rutas := regexp.MustCompile(`mux\.HandleFunc\("(\w+) (/[^"]*)"`).FindAllStringSubmatch(string(fuente), -1)
	if len(rutas) == 0 {
		t.Fatal("no encontré rutas en handlers.go")
	}
	bloques := bloquesDePaths(string(spec))
	for _, r := range rutas {
		metodo, ruta := strings.ToLower(r[1]), r[2]
		bloque, ok := bloques[ruta]
		if !ok {
			t.Errorf("falta la ruta %s en openapi.yaml", ruta)
			continue
		}
		if !strings.Contains(bloque, "\n    "+metodo+":") {
			t.Errorf("falta %s %s en openapi.yaml", r[1], ruta)
		}
	}
}

// bloquesDePaths devuelve, por cada path de `paths:`, el texto YAML que lo describe.
func bloquesDePaths(spec string) map[string]string {
	bloques := map[string]string{}
	actual, enPaths := "", false
	for _, linea := range strings.Split(spec, "\n") {
		switch {
		case linea == "paths:":
			enPaths = true
		case enPaths && linea != "" && !strings.HasPrefix(linea, " "):
			enPaths = false
		case enPaths && strings.HasPrefix(linea, "  /") && strings.HasSuffix(linea, ":"):
			actual = strings.TrimSuffix(strings.TrimSpace(linea), ":")
			bloques[actual] = ""
		case enPaths && actual != "":
			bloques[actual] += "\n" + linea
		}
	}
	return bloques
}
