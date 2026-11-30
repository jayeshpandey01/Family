# Personal AI World (Family)

A consent-first, hybrid AI companion platform for creating personalized digital representations of consenting family members—combining source-grounded memories, Indic and English voice interaction, and lip-synced 3D/2D avatars in a virtual environment.

---

## Core Capabilities

- **Identity, Tenant Isolation & Granular Consent** (`backend/api/app/modules/identity`): Workspace-scoped row-level isolation with separate, revocable consent controls for visual likeness, voice reproduction, and memory ingestion, backed by cascade deletion across object storage, transcripts, and embeddings.
- **Media Ingestion & ASR** (`backend/api/app/modules/media`, `backend/worker/worker/asr`): Presigned S3/MinIO uploads, media validation and quality gates, speech transcription, and timestamped provenance tracking.
- **Grounded Memory (Hybrid RAG)** (`backend/api/app/modules/memory`): PostgreSQL + `pgvector` hybrid semantic and keyword retrieval (`0004_memory_rag_hybrid_search.sql`) with permission filtering enforced before context enters the LLM.
- **Agent Runtime** (`backend/api/app/modules/agent`): Memory-aware conversation orchestration emitting allowlisted structured actions for avatar expressions, gaze, and animations.
- **Voice Engine** (`backend/api/app/modules/voice`, `backend/worker/worker/voice`): Voice profile management, speech generation jobs, and WebSocket audio streaming with latency/stream metrics.
- **3D / 2D Avatar Client** (`frontend/`): React + Three.js / React Three Fiber client supporting VRM 1.0 avatars (`@pixiv/three-vrm`), lip-sync and facial animation controllers, 2D portrait fallback (`Portrait2DCanvas`), and Tauri (desktop) / Capacitor (mobile) targets.
- **VRM Avatar Maker** (`vrm-avatar-maker/`): Browser-based CC0 VRM 1.0 avatar creator and photo-assisted avatar builder integrated in this repository (see [`vrm-avatar-maker/README.md`](vrm-avatar-maker/README.md) and [`vrm-avatar-maker/LICENSE`](vrm-avatar-maker/LICENSE)).

---

## Repository Structure

```text
Family/
├── backend/
│   ├── api/                 # FastAPI modular monolith, SQL migrations, RAG evals & tests
│   └── worker/              # Async Python workers (ASR, media quality, avatar, voice)
├── frontend/                # React 19 + Vite + Three.js / R3F + Tauri & Capacitor setup
├── vrm-avatar-maker/        # Browser-based VRM 1.0 avatar editor & photo-fit pipeline
├── packages/
│   └── shared-types/        # Shared schemas (e.g. job schemas)
├── infra/
│   └── postgres/            # Database init scripts
├── Docs/                    # Architecture specs, phased milestones, and technical research
├── experiments/             # Week-1 feasibility and Phase-2 ASR benchmark reports
├── docker-compose.yml       # Local stack (Postgres/pgvector, Redis, MinIO, API, Worker, Frontend)
├── Makefile                 # Common dev, test, lint, and build commands
└── .env.example             # Default local environment configuration
```

---

## Tech Stack

- **Backend API:** Python 3.11+, FastAPI, Pydantic v2, `asyncpg`, `redis`, `boto3`, `structlog`, `pyjwt`
- **Workers & Media:** Python background workers (`uv`), ASR, media quality checks, avatar & voice pipelines
- **Data & Storage:** PostgreSQL 16 (`pgvector`), Redis 7, MinIO (S3-compatible private object storage)
- **Frontend:** React 19, TypeScript, Vite 6, Three.js, React Three Fiber (`@react-three/fiber`, `@react-three/drei`), `@pixiv/three-vrm`, `@met4citizen/talkinghead`, Tauri, Capacitor

---

## Getting Started

### Prerequisites

- Docker & Docker Compose
- Node.js & npm (for local frontend builds/tests outside Docker)
- [`uv`](https://docs.astral.sh/uv/) (for running backend tests and linting locally)

### Run the Full Stack with Docker

The `Makefile` copies `.env.example` to `.env` automatically if `.env` does not exist yet:

```bash
make up
```

Useful stack commands:

```bash
make ps      # Check running services
make logs    # Tail container logs
make down    # Stop and remove containers
```

Once running, local services are exposed at:

| Service | URL / Port |
|---|---|
| Frontend (Vite) | http://localhost:5173 |
| Backend API (FastAPI) | http://localhost:8000 |
| MinIO API / Console | http://localhost:9000 / http://localhost:9001 |
| PostgreSQL (`pgvector`) | `localhost:5432` |
| Redis | `localhost:6379` |

---

## Testing, Linting & Builds

```bash
# Backend unit & integration tests (backend/api and backend/worker)
make test

# Backend lint checks (ruff)
make lint

# Frontend TypeScript check & production build
make build-frontend

# Frontend unit tests (Vitest)
cd frontend && npm test
```

---

## Documentation

- [Consolidated Architecture & Product Spec](Docs/personal_ai_world_consolidated.md)
- [Phased Roadmap & Milestones](Docs/milestone.md)
- [3D Avatar & Lip-Sync Pipeline](Docs/avatar_3d_lipsync_pipeline.md)
- [Tech & License Research](Docs/personal_ai_world_tech_research.md)
- [GitHub Repository Shortlist](Docs/github_research.md)
- [Image-to-VRM Research](Docs/image_to_vrm_research.md)
- [Tauri Local Audio & AEC Notes](Docs/tauri_local_audio_aec.md)
- [Week 1 Feasibility Report](experiments/week1_feasibility/FEASIBILITY_REPORT.md)
- [Phase 2 ASR Benchmark Report](experiments/phase2_asr_bench/ASR_BENCHMARK_REPORT.md)
