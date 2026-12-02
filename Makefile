.PHONY: help install install-emodel compile-deps upgrade-deps doctor lint format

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

doctor:  ## Check everything a cloud launch needs
	uv run bin/doctor.py

lint:  ## Lint (pyflakes errors only; the older task scripts are not yet clean beyond that)
	uv run ruff check --select F,E9 .

format:  ## Format files given as FILES=..., e.g. make format FILES=obi_one_scripts/scripts/obi_launch.py
	uv run ruff format $(FILES)
