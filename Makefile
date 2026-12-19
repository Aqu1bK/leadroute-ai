# LeadRoute AI — common commands.
#
# Every target delegates to a package script, so on Windows without GNU make
# you can run the underlying command directly (for example `pnpm lint`).
# Python targets are added when the API package arrives (Phase 2).

.DEFAULT_GOAL := help

.PHONY: help install lint format typecheck test build dev

help: ## List available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-12s %s\n", $$1, $$2}'

install: ## Install Node dependencies (pnpm)
	pnpm install

lint: ## Lint all workspace packages
	pnpm lint

format: ## Format code in all workspace packages
	pnpm format

typecheck: ## Type-check all workspace packages
	pnpm typecheck

test: ## Run tests in all workspace packages
	pnpm test

build: ## Build all workspace packages
	pnpm build

dev: ## Start development servers
	pnpm dev
