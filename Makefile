# LeadRoute AI — common commands.
#
# Every target delegates to a package script or a uv command, so on Windows without GNU make
# you can run the underlying command directly. Lint, format, typecheck and test cover the API
# only until the web app arrives (Phase 11).
#
# Pre-push: run `make check` (or its four commands by hand). The type check is deliberately
# cold every time — see scripts/typecheck_cold.py.

.DEFAULT_GOAL := help

API_DIR := apps/api

.PHONY: help install check lint format typecheck test build dev

help: ## List available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-12s %s\n", $$1, $$2}'

install: ## Install Node dependencies (pnpm)
	pnpm install

# The exact CI gate, in CI's order. `typecheck` is the cold one — never swap it for a
# warm `mypy` run (run #31, 2026-12-25).
check: lint format-check typecheck test ## Run every CI gate locally, in order

lint: ## Lint the API with ruff
	cd $(API_DIR) && uv run --locked ruff check .
	cd $(API_DIR) && uv run --locked ruff check ../../scripts

format: ## Format the API with ruff
	cd $(API_DIR) && uv run --locked ruff format .

format-check: ## Verify formatting without changing anything
	cd $(API_DIR) && uv run --locked ruff format --check .

typecheck: ## Type-check the API with mypy against a fresh cache (always cold)
	uv run --locked --directory $(API_DIR) python ../../scripts/typecheck_cold.py

test: ## Run the API tests with pytest
	cd $(API_DIR) && uv run --locked pytest

build: ## Build all workspace packages
	pnpm build

dev: ## Start development servers
	pnpm dev
