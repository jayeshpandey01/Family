.PHONY: up down logs ps test lint build-frontend

up:
	@if [ ! -f .env ]; then cp .env.example .env; fi
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f --tail=100

ps:
	docker compose ps

test:
	cd backend/api && uv run pytest
	cd backend/worker && uv run pytest

lint:
	cd backend/api && uv run ruff check .
	cd backend/worker && uv run ruff check .

build-frontend:
	cd frontend && npm run build
