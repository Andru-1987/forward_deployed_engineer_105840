// API legacy de FibraSur: CRUD de tickets sobre PostgreSQL con OAuth2 (client_credentials).
// Es deliberadamente simple y con "manchas de legacy" (ver reglas.go): el MCP las normaliza.
package main

import (
	"context"
	"log"
	"net/http"
	"os"
	"strconv"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

func envOr(clave, defecto string) string {
	if v := os.Getenv(clave); v != "" {
		return v
	}
	return defecto
}

func envInt(clave string, defecto int) int {
	if n, err := strconv.Atoi(os.Getenv(clave)); err == nil {
		return n
	}
	return defecto
}

func main() {
	secreto := os.Getenv("JWT_SECRET")
	if secreto == "" {
		log.Fatal("JWT_SECRET es obligatorio")
	}
	pool, err := pgxpool.New(context.Background(), envOr("DATABASE_URL", "postgres://fibrasur:fibrasur@localhost:5433/fibrasur"))
	if err != nil {
		log.Fatal(err)
	}
	defer pool.Close()

	app := NewApp(pool, []byte(secreto),
		time.Duration(envInt("TOKEN_TTL_SECONDS", 300))*time.Second,
		time.Duration(envInt("LATENCIA_MS", 0))*time.Millisecond)

	srv := &http.Server{
		Addr:              ":" + envOr("PORT", "8080"),
		Handler:           app.Routes(),
		ReadHeaderTimeout: 5 * time.Second,
	}
	log.Printf("API legacy escuchando en %s", srv.Addr)
	log.Fatal(srv.ListenAndServe())
}
