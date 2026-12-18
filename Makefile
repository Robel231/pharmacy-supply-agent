# Run from the repository root. Backend commands run inside backend/ through uv.
BACKEND := cd backend &&
UV := uv run

SEED ?= 42
DATE ?=
BUDGET ?= 150000

.PHONY: help install db dbsetup migrate reset-db seed check lint format typecheck test plan api

help:
	@echo "make db         start local Postgres (docker compose, port 5544)"
	@echo "make migrate    create the app role and databases, then alembic upgrade head"
	@echo "make reset-db   drop every table in the dev database and migrate again"
	@echo "make seed       load the deterministic demo data (SEED=$(SEED))"
	@echo "make check      ruff + mypy + pytest"
	@echo "make plan       print the buying plan (DATE=YYYY-MM-DD BUDGET=birr)"
	@echo "make api        run the API on :8077"

install:
	$(BACKEND) uv sync

db:
	docker compose up -d --wait db

dbsetup: install
	$(BACKEND) $(UV) python -m app.dbsetup

migrate: dbsetup
	$(BACKEND) $(UV) alembic upgrade head

reset-db: install
	$(BACKEND) $(UV) python -m app.dbsetup --reset && $(UV) alembic upgrade head

seed:
	$(BACKEND) $(UV) python -m app.seed --seed $(SEED)

lint:
	$(BACKEND) $(UV) ruff check . && $(UV) ruff format --check .

format:
	$(BACKEND) $(UV) ruff format . && $(UV) ruff check --fix .

typecheck:
	$(BACKEND) $(UV) mypy

test:
	$(BACKEND) $(UV) pytest

check: lint typecheck test

plan:
	$(BACKEND) $(UV) python -m app.cli plan $(if $(DATE),--date $(DATE)) --budget $(BUDGET)

api:
	$(BACKEND) $(UV) uvicorn app.main:app --reload --port 8077
