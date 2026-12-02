.PHONY: setup studio web-dev web-build mcp mcp-http test lint fmt docker-up docker-down docker-logs

setup:
	uv sync --all-groups
	cd web && npm install

studio:
	uv run voice-lab-studio serve --host 127.0.0.1 --port 8080 --reload

web-dev:
	cd web && npm run dev

web-build:
	cd web && npm run build

mcp:
	uv run voice-lab-mcp --transport stdio

mcp-http:
	uv run voice-lab-mcp --transport streamable-http --host 0.0.0.0 --port 8090

test:
	uv run pytest -q

lint:
	uv run ruff check src tests
	uv run ruff format --check src tests

fmt:
	uv run ruff format src tests
	uv run ruff check --fix src tests

docker-up:
	docker compose up -d --build

docker-down:
	docker compose down

docker-logs:
	docker compose logs -f
