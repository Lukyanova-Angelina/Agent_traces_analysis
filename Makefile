.PHONY: install lint test format notebook

install:
	uv sync

lint:
	uv run ruff check .

format:
	uv run ruff format .

test:
	uv run pytest

notebook:
	uv run jupyter lab
	