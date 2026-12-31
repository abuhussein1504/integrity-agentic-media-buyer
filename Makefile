COMPOSE ?= docker compose -f docker-compose.yml -f docker-compose.dev.yml
UV ?= uv

.DEFAULT_GOAL := help

.PHONY: help env setup up up-db down build logs ps migrate seed seed-real reset run test lint typecheck

help:
	@echo "Targets:"
	@echo "  make env        Ensure .env exists with POSTGRES_* variables"
	@echo "  make setup      Install Python dependencies with uv"
	@echo "  make up         Build and start full stack (db + migrate + app)"
	@echo "  make up-db      Start only PostgreSQL (for local uv dev)"
	@echo "  make down       Stop and remove Docker containers"
	@echo "  make build      Build the Docker image"
	@echo "  make logs       Follow Docker container logs"
	@echo "  make ps         Show Docker container status"
	@echo "  make migrate    Run Alembic migrations locally"
	@echo "  make seed       Seed demo data from data/demo"
	@echo "  make seed-real  Seed real data from data/real"
	@echo "  make reset      Truncate all database tables (APP_ENV=dev)"
	@echo "  make run        Run the Telegram bot locally"
	@echo "  make test       Run pytest"
	@echo "  make lint       Run ruff check"
	@echo "  make typecheck  Run mypy"

env:
	@if [ ! -f .env ]; then \
		cp .env.example .env; \
		echo "Created .env from .env.example"; \
	fi
	@if [ -s .env ] && [ -n "$$(tail -c 1 .env)" ]; then \
		printf '\n' >> .env; \
	fi
	@grep -q '^POSTGRES_USER=' .env || printf 'POSTGRES_USER=integrity\n' >> .env
	@grep -q '^POSTGRES_PASSWORD=' .env || printf 'POSTGRES_PASSWORD=integrity\n' >> .env
	@grep -q '^POSTGRES_DB=' .env || printf 'POSTGRES_DB=integrity\n' >> .env
	@echo ".env ready for docker compose."

setup:
	$(UV) sync

up: env
	$(COMPOSE) up -d --build

up-db: env
	$(COMPOSE) up -d db

down:
	$(COMPOSE) down

build:
	$(COMPOSE) build

logs:
	$(COMPOSE) logs -f

ps:
	$(COMPOSE) ps

migrate:
	$(UV) run alembic upgrade head

seed:
	$(UV) run python -m scripts.seed_demo_data

seed-real:
	$(UV) run python -m scripts.seed_demo_data data/real

reset:
	$(UV) run python -m scripts.reset_data --scope all

run:
	$(UV) run python -m app.main

test:
	$(UV) run pytest --import-mode=importlib

lint:
	$(UV) run ruff check .

typecheck:
	$(UV) run mypy app scripts
