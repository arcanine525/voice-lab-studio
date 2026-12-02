# Voice Lab Studio (BE + FE + MCP)

Multi-user Vietnamese TTS **Web Studio + Admin Panel**, **FastAPI + SQLite Control Plane**, and **MCP Server** (Stdio & Streamable HTTP).

This repository contains **zero AI/ONNX/PyTorch dependencies** — it connects over HTTP to one or more standalone **`voice-lab-worker`** nodes running on any machine (macOS Apple Silicon, Linux CPU, or NVIDIA CUDA GPU).

---

## Architecture Overview

- **Frontend (`web/`):** React 19 + TypeScript + Vite + Tailwind CSS + Nginx reverse proxy (`:3000`).
- **Studio Control Plane (`src/voice_lab_studio/`):** FastAPI + SQLite WAL (`:8080`) with user onboarding/approval, 3-tier voice governance (`Preset` / `Shared` / `Private`), browser mic recording, async Batch & SRT dubbing, Personal API Keys (`vlk_...`), and dynamic **Multi-Worker Pool** management (`Admin → Workers`).
- **MCP Server (`src/voice_lab_studio/mcp_server.py`):** MCP SDK v2 (`:8090/mcp` & Stdio `voice-lab-mcp`) with per-user `vlk_...` authentication and `synthesize_scenes` for video timelines (HyperFrames, Antigravity, Claude Code, Cursor).

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/architecture-components.svg](docs/architecture-components.svg) for full module details.

---

## Quick Start with Docker Compose

1. Start at least one **`voice-lab-worker`** node (natively on your Mac/GPU or via Docker in the `voice-lab-worker` repo).
2. Configure `.env` and start Studio:

```bash
cp .env.example .env
# Edit STUDIO_WORKER_URL (default: http://host.docker.internal:8000) & secrets
docker compose up -d --build
docker compose ps
```

| Service | Default URL | Description |
| --- | --- | --- |
| **Studio Web UI** | `http://localhost:3000` | Main Studio & Admin Panel |
| **Studio Backend API** | `http://localhost:8080/api/health` | FastAPI + SQLite REST API |
| **Voice MCP Server** | `http://localhost:8090/mcp` | Streamable HTTP MCP endpoint |

3. Sign in with the seeded Admin account (`admin` / `admin123` by default) and open **Admin → Workers** to add, test, enable/disable, or remove remote `voice-lab-worker` URLs dynamically without restarting.

---

## Local Development (Without Docker)

```bash
uv sync --all-groups
cd web && npm install && cd ..

# Terminal 1 — Studio Backend API (:8080)
uv run voice-lab-studio serve --host 127.0.0.1 --port 8080 --reload

# Terminal 2 — Frontend Dev Server (:5173 -> proxies /api to :8080)
cd web && npm run dev

# Terminal 3 (optional) — MCP Server (:8090/mcp)
uv run voice-lab-mcp --transport streamable-http --host 0.0.0.0 --port 8090
```

---

## Testing & Code Quality

```bash
# Python unit tests (Studio API, multi-worker pool, MCP — no AI model needed)
uv run pytest -q

# Lint & formatting
uv run ruff check src tests && uv run ruff format --check src tests

# Frontend type-check & production build
cd web && npm run build
```
