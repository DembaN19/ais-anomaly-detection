.PHONY: up down logs test lint dbt frontend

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
