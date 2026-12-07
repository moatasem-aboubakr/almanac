# Developer, build and deployment tasks. `make help` lists them.
# Backend commands run through uv inside backend/, frontend commands through npm inside frontend/.

BACKEND := backend
FRONTEND := frontend
DEV_ENV := var/dev.env
IMAGE ?= almanac:local
COMPOSE := docker compose -f deploy/docker-compose.yml
# Python files outside backend/ that follow the backend's lint and type rules.
TOOLING_PY := ../scripts ../deploy/healthcheck.py

# Loads the settings written by `make dev-db`; used from inside backend/.
LOAD_DEV_ENV := test -f ../$(DEV_ENV) || { echo "$(DEV_ENV) is missing: run make dev-db first" >&2; exit 1; }; \
	set -a; . ../$(DEV_ENV); set +a

.DEFAULT_GOAL := help
.PHONY: help setup dev-db dev-db-stop migrate api worker web test test-backend test-frontend e2e lint typecheck \
	format audit docker-build up down

help: ## List the targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

setup: ## Install backend (uv) and frontend (npm) dependencies from the lock files
	cd $(BACKEND) && uv sync --locked
	cd $(FRONTEND) && npm ci

dev-db: ## Start a local PostgreSQL (pgserver), migrate it and write var/dev.env
	cd $(BACKEND) && uv run python ../scripts/dev_db.py

dev-db-stop: ## Stop the local PostgreSQL
	cd $(BACKEND) && uv run python ../scripts/dev_db.py --stop

migrate: ## Apply migrations to the local database
	cd $(BACKEND) && $(LOAD_DEV_ENV) && uv run almanac-migrate

api: ## Run the API on http://localhost:8000 against the local database
	cd $(BACKEND) && $(LOAD_DEV_ENV) && uv run almanac-api

worker: ## Run a background worker against the local database
	cd $(BACKEND) && $(LOAD_DEV_ENV) && uv run almanac-worker

web: ## Run the Vite dev server on http://localhost:5173 (proxies /api to the API)
	cd $(FRONTEND) && npm run dev

test: test-backend test-frontend ## Run all tests

test-backend: ## Run backend tests (starts a throwaway PostgreSQL unless ALMANAC_TEST_ADMIN_URL is set)
	cd $(BACKEND) && uv run pytest

test-frontend: ## Run frontend tests
	cd $(FRONTEND) && npm test

e2e: ## Run the Playwright journeys against a throwaway local stack (scripts/e2e_server.py)
	cd $(FRONTEND) && npm run e2e

lint: ## Check lint and formatting
	cd $(BACKEND) && uv run ruff check && uv run ruff format --check
	cd $(BACKEND) && uv run ruff check --config pyproject.toml $(TOOLING_PY) \
		&& uv run ruff format --check --config pyproject.toml $(TOOLING_PY)
	cd $(FRONTEND) && npm run lint

typecheck: ## Run mypy (strict) and tsc
	cd $(BACKEND) && uv run mypy && uv run mypy --strict $(TOOLING_PY)
	cd $(FRONTEND) && npm run typecheck

format: ## Format and auto-fix
	cd $(BACKEND) && uv run ruff format && uv run ruff check --fix
	cd $(BACKEND) && uv run ruff format --config pyproject.toml $(TOOLING_PY) \
		&& uv run ruff check --fix --config pyproject.toml $(TOOLING_PY)
	cd $(FRONTEND) && npm run format

audit: ## Audit locked runtime Python dependencies (pip-audit) and npm dependencies
	cd $(BACKEND) && requirements=$$(mktemp) \
		&& uv export --locked --no-dev --no-emit-project --format requirements-txt --output-file "$$requirements" \
			> /dev/null \
		&& { uv run pip-audit --strict --disable-pip --require-hashes --requirement "$$requirements"; \
			status=$$?; rm -f "$$requirements"; exit $$status; }
	cd $(FRONTEND) && npm audit --audit-level=high

docker-build: ## Build the image (IMAGE=almanac:local)
	docker build -f deploy/Dockerfile -t $(IMAGE) .

up: ## Start the compose stack (needs .env and deploy/.env)
	$(COMPOSE) up --detach

down: ## Stop the compose stack (volumes are kept)
	$(COMPOSE) down
