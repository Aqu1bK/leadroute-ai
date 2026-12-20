# LeadRoute AI — common commands.
#
# Every target delegates to a package script or a uv command, so on Windows without GNU make
# you can run the underlying command directly. Lint, format, typecheck and test cover the API
# only until the web app arrives (Phase 11).

.DEFAULT_GOAL := help

API_DIR := apps/api

.PHONY: help install lint format typecheck test build dev

help: ## List available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-12s %s\n", $$1, $$2}'

install: ## Install Node dependencies (pnpm)
	pnpm install

lint: ## Lint the API with ruff
	cd $(API_DIR) && uv run ruff check .

format: ## Format the API with ruff
	cd $(API_DIR) && uv run ruff format .

typecheck: ## Type-check the API with mypy in strict mode
	cd $(API_DIR) && uv run mypy app

test: ## Run the API tests with pytest
	cd $(API_DIR) && uv run pytest

build: ## Build all workspace packages
	pnpm build

dev: ## Start development servers
	pnpm dev
