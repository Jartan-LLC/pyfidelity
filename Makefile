# Task runner for the local dev loop. Run `make` or `make help` to list targets.
.PHONY: help install lint fix typecheck test test-integration build docs check all

# Every target uses this checkout's .venv, which `make install` creates. It is put on
# PATH unconditionally, so a recipe finds the tools the moment the .venv exists, even in
# the run that creates it. UV_SYSTEM_PYTHON would send `uv pip install` to the system
# Python instead.
export VIRTUAL_ENV := $(CURDIR)/.venv
export PATH := $(VIRTUAL_ENV)/bin:$(PATH)
unexport UV_SYSTEM_PYTHON

help:  ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  %-17s %s\n", $$1, $$2}'

# --inexact keeps what the second step installs (the gate tools) across later syncs.
# A linked worktree shares the main checkout's hooks. Installing from there would
# point the shared hook at a .venv that disappears when the worktree is removed.
install:  ## Install dependencies and gate tools into .venv and wire pre-commit in the main checkout
	uv sync --locked --all-groups --inexact
	uv pip install --python .venv -r ci/requirements.txt
	@if ! git_dir="$$(git rev-parse --git-dir 2>/dev/null)"; then :; \
	elif [ -n "$$(git config core.hooksPath)" ]; then echo "core.hooksPath is set; skipping pre-commit install"; \
	elif [ "$$git_dir" != "$$(git rev-parse --git-common-dir)" ]; then echo "Linked worktree, skipping pre-commit install"; \
	else pre-commit install; fi

lint:  ## Lint all files via pre-commit
	pre-commit run --all-files

# A hook run that rewrites files exits 1; the rerun passes unless a finding or error remains.
fix:  ## Apply ruff's safe fixes and formatting via its pre-commit hooks (git-tracked files: `git add` new ones first)
	pre-commit run ruff-check --all-files || pre-commit run ruff-check --all-files
	pre-commit run ruff-format --all-files || pre-commit run ruff-format --all-files

typecheck:  ## Static type check (pyright, strict)
	pyright

# The least branch coverage of the package, in percent, that `make test` accepts: the highest
# whole percent at least 0.25 below the total with the browser tests running, on whichever
# supported Python gives the lower one. The margin lets an unrelated change of a few lines pass.
COVERAGE_FLOOR = 96
# --cov-precision=2 compares the total to the hundredth; without it, one that rounds up to the
# floor passes.
COVERAGE_ARGS = --cov --cov-report=term:skip-covered --cov-precision=2 --cov-fail-under=$(COVERAGE_FLOOR)

test:  ## Run the unit suite with its coverage floor (matches CI; excludes the integration tests)
	pytest $(COVERAGE_ARGS)

test-integration:  ## Run the integration tests against Fidelity, by hand only: make test-integration ARGS='--test-ticker X'
	python run_integration_tests.py $(ARGS)

# dist/ is emptied first, because the file check refuses what an earlier version left there. It
# refuses dot-files too, so the .gitignore uv writes there goes.
build:  ## Build the wheel and sdist into an emptied dist/ from the hash-locked backend, and check them
	rm -rf dist
	uv build --build-constraints ci/build-requirements.txt --require-hashes
	rm -f dist/.gitignore
	python -m twine check --strict dist/*
	python ci/dist_shape.py dist

docs:  ## Build the docs site, warnings-as-errors
	sphinx-build -W -b html docs docs/_build/html

check:  ## Run CI's lint, typecheck, test, build and docs checks, and the advisory audit
	$(MAKE) lint typecheck test build
# Advisory, as in CI: known vulnerabilities are reported without failing the gate.
	-pip-audit
	$(MAKE) docs

all: check  ## Alias for `check`
