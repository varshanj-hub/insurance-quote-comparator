.PHONY: install lint test check eval demo dev api up down data reset

install:          ## install all dependencies
	uv sync --all-extras

lint:             ## ruff + format check + mypy + architecture rules
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy
	uv run lint-imports

test:             ## unit, integration and e2e tests (offline, no API key needed)
	uv run pytest

check: lint test  ## everything CI runs

eval:             ## evaluation report -> evals/reports/latest.json
	uv run qc eval --output evals/reports/latest.json

demo:             ## process the 4 demo buildings from the command line
	uv run qc demo

dev:              ## run the app on 127.0.0.1 and print its URL (port from API_PORT; next free one if busy)
	uv run qc dev

api:              ## run the server in the foreground on 127.0.0.1:8010 (API_PORT), no busy-port handling
	uv run qc serve

up:               ## full stack in Docker (Postgres, app on http://localhost:8000)
	docker compose up --build -d

down:
	docker compose down

data:             ## regenerate the synthetic specs and PDFs
	uv run python tools/synthetic/build_specs.py
	uv run python tools/synthetic/generate.py

reset:            ## delete local data
	uv run qc reset --yes
