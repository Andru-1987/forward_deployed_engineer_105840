# Atajos del proyecto. Las recetas se indentan con TAB.
.PHONY: up ui down

up:   ## Postgres + API Go (puertos 5433 y 8080)
	docker compose up -d --build

ui:   ## La UI de Streamlit (lanza el servidor MCP por stdio); necesita `make up` antes
	uv run --group ui streamlit run ui/app.py

down: ## Apaga Postgres y la API
	docker compose down
