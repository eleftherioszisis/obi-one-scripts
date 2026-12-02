.PHONY: help install install-emodel compile-deps upgrade-deps login doctor lint test format clean

help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-14s\033[0m %s\n", $$1, $$2}'

install:  ## Install the dependencies into .venv
	uv sync

install-emodel:  ## Also install obi-one's emodel extra (bluepyemodel, bluecellulab), for emodel optimization
	uv sync --extra emodel

compile-deps:  ## Create or update the lock file, without upgrading the dependencies
	uv lock

upgrade-deps:  ## Update the lock file to the latest versions of the dependencies
	uv lock --upgrade

login:  ## Get a platform token through obi_auth (browser login if needed; OBI_AUTH_MODE=daf for a device-code URL)
	uv run python -m scripts.platform_token

doctor:  ## Check everything a cloud launch needs (OBI_ONE_URL=... to check another service)
	uv run bin/doctor.py

lint:  ## Lint (pyflakes and syntax errors)
	uv run ruff check --select F,E9 .

test:  ## Run the tests (offline: no service, token or cloud job is used)
	uv run pytest -q

format:  ## Format files given as FILES=..., e.g. make format FILES=scripts/obi_launch.py
	uv run ruff format $(FILES)

clean:  ## Remove Python caches (e.g. left over from older layouts)
	find . -path ./.venv -prune -o -name __pycache__ -type d -print -exec rm -rf {} +
