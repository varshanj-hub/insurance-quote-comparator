.PHONY: install lint test check eval demo dev api ui up down data reset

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

dev:              ## run the API and the UI together on 127.0.0.1 (ports from .env; Ctrl+C stops both)
	uv run qc dev

api:              ## run only the API locally on 127.0.0.1:8010 (API_PORT)
	uv run qc serve

ui:               ## run only the Streamlit UI (expects the API at API_URL)
	uv run streamlit run ui/app.py --server.address 127.0.0.1

up:               ## full stack in Docker (Postgres, API, UI)
	docker compose up --build -d

down:
	docker compose down

data:             ## regenerate the synthetic specs and PDFs
	uv run python tools/synthetic/build_specs.py
	uv run python tools/synthetic/generate.py

reset:            ## delete local data
	uv run qc reset --yes
