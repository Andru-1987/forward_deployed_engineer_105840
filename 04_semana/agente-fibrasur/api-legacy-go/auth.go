package main

import (
	"context"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"errors"
	"net/http"
	"strings"
	"time"

	"github.com/golang-jwt/jwt/v5"
)

type claims struct {
	Scope string `json:"scope"`
	Rol   string `json:"rol"`
	jwt.RegisteredClaims
}

type ctxKey struct{}

// POST /oauth/token  (grant_type=client_credentials)
func (a *App) token(w http.ResponseWriter, r *http.Request) {
	if err := r.ParseForm(); err != nil || r.PostForm.Get("grant_type") != "client_credentials" {
		writeErr(w, 400, "E-107", "grant_type debe ser client_credentials (form-urlencoded)")
		return
	}
	id, secreto := r.PostForm.Get("client_id"), r.PostForm.Get("client_secret")

	var hashEsperado, rol, scopes string
	err := a.db.QueryRow(r.Context(),
		`SELECT secret_sha256, rol, scopes FROM oauth_clients WHERE client_id = $1`, id).
		Scan(&hashEsperado, &rol, &scopes)
	suma := sha256.Sum256([]byte(secreto))
	hashRecibido := hex.EncodeToString(suma[:])
	// Comparación en tiempo constante; si el cliente no existe, hashEsperado es "" y falla igual.
	if err != nil || subtle.ConstantTimeCompare([]byte(hashEsperado), []byte(hashRecibido)) != 1 {
		writeErr(w, 401, "E-101", "credenciales invalidas")
		return
	}

	ahora := time.Now()
	firmado, err := jwt.NewWithClaims(jwt.SigningMethodHS256, claims{
		Scope: scopes,
		Rol:   rol,
		RegisteredClaims: jwt.RegisteredClaims{
			Subject:   id,
			IssuedAt:  jwt.NewNumericDate(ahora),
			ExpiresAt: jwt.NewNumericDate(ahora.Add(a.ttl)),
		},
	}).SignedString(a.secreto)
	if err != nil {
		writeErr(w, 500, "E-500", "no se pudo firmar el token")
		return
	}
	writeJSON(w, 200, map[string]any{
		"access_token": firmado,
		"token_type":   "Bearer",
		"expires_in":   int(a.ttl.Seconds()),
		"scope":        scopes,
	})
}

// autenticar valida el Bearer token y deja los claims en el contexto.
func (a *App) autenticar(next http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		cabecera := r.Header.Get("Authorization")
		if !strings.HasPrefix(cabecera, "Bearer ") {
			writeErr(w, 401, "E-102", "falta el token Bearer")
			return
		}
		c := &claims{}
		_, err := jwt.ParseWithClaims(strings.TrimPrefix(cabecera, "Bearer "), c,
			func(*jwt.Token) (any, error) { return a.secreto, nil },
			jwt.WithValidMethods([]string{"HS256"}))
		switch {
		case errors.Is(err, jwt.ErrTokenExpired):
			writeErr(w, 401, "E-108", "token vencido: pedir uno nuevo en /oauth/token")
			return
		case err != nil:
			writeErr(w, 401, "E-102", "token invalido")
			return
		}
		next(w, r.WithContext(context.WithValue(r.Context(), ctxKey{}, c)))
	}
}

// requiere = autenticar + verificar que el token trae el scope pedido.
func (a *App) requiere(scope string, next http.HandlerFunc) http.HandlerFunc {
	return a.autenticar(func(w http.ResponseWriter, r *http.Request) {
		c := r.Context().Value(ctxKey{}).(*claims)
		for _, s := range strings.Fields(c.Scope) {
			if s == scope {
				next(w, r)
				return
			}
		}
		writeErr(w, 403, "E-103", "el rol '"+c.Rol+"' no tiene el scope "+scope)
	})
}
