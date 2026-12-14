package main

// Documentación de la API, al estilo de FastAPI: GET /docs (Swagger UI) y GET /openapi.yaml (la especificación).
// A diferencia de FastAPI, net/http no genera el OpenAPI desde el código: openapi.yaml se escribe a mano
// y docs_test.go verifica que cada ruta de handlers.go esté documentada.

import (
	_ "embed"
	"net/http"
)

//go:embed openapi.yaml
var especificacion []byte

// Swagger UI se carga desde un CDN (no agrega dependencias a go.mod); necesita internet al abrir /docs.
const paginaDocs = `<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <title>API legacy FibraSur - docs</title>
  <link rel="stylesheet" href="https://unpkg.com/swagger-ui-dist@5/swagger-ui.css">
</head>
<body>
  <div id="swagger-ui"></div>
  <script src="https://unpkg.com/swagger-ui-dist@5/swagger-ui-bundle.js"></script>
  <script>
    window.ui = SwaggerUIBundle({ url: "/openapi.yaml", dom_id: "#swagger-ui" });
  </script>
</body>
</html>
`

func (a *App) openapi(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "application/yaml")
	w.Write(especificacion)
}

func (a *App) docs(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Write([]byte(paginaDocs))
}
