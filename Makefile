.PHONY: run test demo clean lint format install db-upgrade db-revision db-downgrade help

# Default target showing help
help:
	@echo "Available commands:"
	@echo "  make install          - Install requirements in the active python environment"
	@echo "  make run              - Run the FastAPI server locally with auto-reload"
	@echo "  make test             - Run the automated pytest suite"
	@echo "  make demo             - Run the end-to-end money movement walkthrough demo"
	@echo "  make lint             - Run code quality linting checks using Ruff"
	@echo "  make format           - Automatically format code using Ruff"
	@echo "  make clean            - Remove local SQLite databases and python cache files"
	@echo "  make db-upgrade       - Apply all pending Alembic migrations (upgrade head)"
	@echo "  make db-downgrade     - Rollback the last Alembic migration (downgrade -1)"
	@echo "  make db-revision msg  - Generate a new Alembic migration: make db-revision msg=\"description\""

# Install dependencies
install:
	pip install -r requirements.txt

# Run the FastAPI web server
run:
	PYTHONPATH=. ./env/bin/uvicorn app.main:app --reload

# Run pytest tests
test:
	PYTHONPATH=. ./env/bin/pytest -v

# Run the E2E demo script
demo:
	PYTHONPATH=. ./env/bin/python demo.py

# Lint files
lint:
	PYTHONPATH=. ./env/bin/ruff check .

# Format files
format:
	PYTHONPATH=. ./env/bin/ruff format .

# Apply all pending Alembic migrations and ensure the SQLite file is writable
db-upgrade:
	PYTHONPATH=. ./env/bin/alembic upgrade head
	@test -f db.sqlite3 && chmod 664 db.sqlite3 || true

# Rollback the last migration
db-downgrade:
	PYTHONPATH=. ./env/bin/alembic downgrade -1

# Generate a new migration (usage: make db-revision msg="add user table")
db-revision:
	PYTHONPATH=. ./env/bin/alembic revision --autogenerate -m "$(msg)"

# Clean up build artifacts, cache, and database files
clean:
	find . -type d -name "__pycache__" -exec rm -rf {} +
	find . -type f -name "*.py[co]" -delete
	rm -f *.sqlite3
	rm -rf .pytest_cache
	rm -rf .ruff_cache
