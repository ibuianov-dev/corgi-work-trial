# One place to format and check the whole repo.
#   make format   rewrite files: ruff (backend) + Prettier (frontend)
#   make check    verify without changing anything: formatting, lint, types (what CI should run)
#   make test     backend tests (needs the local test Postgres, see backend/README.md)

BACKEND_PATHS := src tests migrations

.PHONY: format check test format-backend format-frontend check-backend check-frontend

format: format-backend format-frontend

check: check-backend check-frontend

format-backend:
	cd backend && uv run ruff check --fix $(BACKEND_PATHS) && uv run ruff format $(BACKEND_PATHS)

format-frontend:
	cd frontend && npm run format --silent

check-backend:
	cd backend && uv run ruff format --check $(BACKEND_PATHS) && uv run ruff check $(BACKEND_PATHS)

check-frontend:
	cd frontend && npm run format:check --silent && npm run lint --silent && npx tsc -b

test:
	cd backend && uv run pytest -q
