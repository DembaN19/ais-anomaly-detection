.PHONY: up down logs test lint dbt frontend requirements duckdb-ui

up:
	docker compose up --build -d

down:
	docker compose down

logs:
	docker compose logs -f --tail=200

test:
	python -m pytest

lint:
	ruff check .

dbt:
	cd dbt/ais_analytics && dbt build --target postgres

frontend:
	cd apps/web && npm install && npm run dev

# SQL UI on the MinIO bucket (FROM bronze(), FROM cold()), read only: needs `brew install duckdb`.
duckdb-ui:
	./scripts/duckdb/ui.sh

# Regenerate the runtime deps installed by the service images (run after editing pyproject.toml).
requirements:
	uv export --frozen --no-dev --no-emit-project --no-hashes --no-header -o requirements.txt
