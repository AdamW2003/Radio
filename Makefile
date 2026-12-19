# radiokit developer tasks. Requires uv (https://docs.astral.sh/uv/).
UV ?= uv

.PHONY: setup test test-hardware lint fmt typecheck check fixtures linux-setup clean

setup:            ## Create the virtualenv and install everything (incl. dev tools)
	$(UV) sync

test:             ## Run the test suite (no hardware needed)
	$(UV) run pytest

test-hardware:    ## Also run tests that need a real RTL-SDR attached
	$(UV) run pytest --hardware

lint:             ## Lint and check formatting
	$(UV) run ruff check src tests examples scripts
	$(UV) run ruff format --check src tests examples scripts

fmt:              ## Auto-format and apply safe lint fixes
	$(UV) run ruff format src tests examples scripts
	$(UV) run ruff check --fix src tests examples scripts

typecheck:        ## Static type checking (mypy --strict on src/)
	$(UV) run mypy

check: lint typecheck test  ## Everything CI runs

fixtures:         ## Regenerate the small synthetic recordings in data/samples/
	$(UV) run python scripts/make_fixtures.py

linux-setup:      ## Driver blacklist + udev rules + rtl-sdr-blog librtlsdr (uses sudo)
	scripts/setup-linux.sh

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache out recordings dist build
	find . -name __pycache__ -type d -prune -exec rm -rf {} +

help:
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | sed 's/:.*## /\t/'
