.PHONY: demo test check evaluate
demo:
	python3 scripts/dev.py
test:
	.venv/bin/python -m pytest
check:
	.venv/bin/ruff check src tests scripts
	.venv/bin/ruff format --check src tests scripts
evaluate:
	PYTHONPATH=src .venv/bin/python -m regqa.cli evaluate
