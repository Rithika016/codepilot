# CodePilot

**Autonomous, Sandboxed AI Software Engineering Platform**

![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688?logo=fastapi&logoColor=white)
![React + TypeScript](https://img.shields.io/badge/React-18%20%7C%20TypeScript-61DAFB?logo=react&logoColor=black)
![Tests](https://img.shields.io/badge/CodePilot%20Tests-18%20Passing-2ea44f)
![Frontend Build](https://img.shields.io/badge/Vite%20Build-Passing-2ea44f)

CodePilot is a production-oriented AI software engineering platform designed around **explicit state persistence**, **isolated patch execution**, **objective quality gates**, and **human-in-the-loop governance**. Rather than wrapping an LLM in an unguarded chat loop, CodePilot treats repository inputs as untrusted data, validates every diff before application, runs verification in isolated workspaces/containers, bounds automated repairs, and produces an evidence-backed review report prior to human approval.

---

## Core Engineering Principles

| Principle | Implementation | Why It Matters |
|---|---|---|
| **Modular Monolith** | Strict package boundaries (`ingestion`, `indexing`, `retrieval`, `planner`, `orchestrator`, `patching`, `sandbox`, `quality`, `reporting`) | ACID transactions across state, patches, and audit logs without distributed-system complexity; clean seams for future worker extraction. |
| **Untrusted Input Isolation** | `<UNTRUSTED_DATA>` framing, prompt-injection detection, secret/binary/vendor exclusions, typed allowlisted tools | Prevents repository files from hijacking tool execution or exfiltrating host secrets. |
| **Zero Host-Repo Mutation** | Detached Git worktrees + unified diff pre-validation + automatic syntax-error rollback | Guarantees user working trees are never corrupted and invalid patches are rejected before disk commit. |
| **Bounded Repair with Loop Guard** | Max 3 repair attempts (configurable), `patch_hash` deduplication, token/cost/time budgets | Eliminates infinite retry loops and runaway LLM spend. |
| **Honest Quality Reporting** | Explicit `PASS` / `FAIL` / `NOT_FOUND` / `SKIPPED` / `ERROR` / `TIMEOUT` gate statuses | Never reports unexecuted checks as passing; surfaces exact tool output to human reviewers. |

---

## System Architecture

```mermaid
flowchart LR
    UI["React / TypeScript Dashboard"] -->|"REST + Bearer / API Key"| API["FastAPI (/api/v1)"]
    API -->|"RBAC + Rate Limit + Idempotency"| Sec["Security & Audit Layer"]
    API -->|"ACID State + 15 Normalized Tables"| DB[("PostgreSQL 17 + pgvector / SQLite")]
    API -->|"Git Safe Wrapper"| Ing["Ingestion & Worktree Manager"]
    Ing -->|"AST + Tree-sitter Fallback"| Idx["Commit-Versioned Indexer"]
    Idx --> DB
    API -->|"Lexical + Symbol + Dependency + Semantic"| Ret["Budgeted Hybrid Retriever"]
    Ret --> Plan["Planner (Gemini / Mock LLM)"]
    Plan -->|"Human Plan Approval"| Orch["19-State Orchestrator"]
    Orch --> Patch["Unified Diff Validator & Applier"]
    Patch --> Sbx["Docker (--network none) / Restricted Sandbox"]
    Sbx --> Qual["Quality Gates (Tests, Lint, Typing, Security)"]
    Qual -->|"On Critical Failure (<=3)"| Rep["Bounded Repair Controller"]
    Rep --> Patch
    Qual -->|"On Pass"| Report["Evidence Report -> Human Approval"]
    API -->|"/metrics"| Prom["Prometheus"]
```

### Explicit 19-State Task Lifecycle

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> VALIDATED
    VALIDATED --> INDEXED
    INDEXED --> ANALYZED
    ANALYZED --> PLAN_READY
    PLAN_READY --> PLAN_APPROVED: Human Plan Approval
    PLAN_APPROVED --> PATCH_GENERATED
    PATCH_GENERATED --> PATCH_VALIDATED
    PATCH_VALIDATED --> PATCH_APPLIED
    PATCH_APPLIED --> TESTING
    TESTING --> REVIEW_READY: Critical Gates Pass
    TESTING --> FAILURE_ANALYSIS: Critical Gate Fails
    FAILURE_ANALYSIS --> REPAIRING: repair < max_repairs
    REPAIRING --> PATCH_GENERATED
    REVIEW_READY --> HUMAN_APPROVAL
    HUMAN_APPROVAL --> COMPLETED: Final Human Approval
```

Abort/terminal states reachable under policy or budget enforcement: `FAILED`, `CANCELLED`, `TIMED_OUT`, `SECURITY_REJECTED`.

---

## Verified Test & Benchmark Results

### Automated Test Suite (`18/18` Passing)
Executed via `pytest -q` in `codepilot/backend/`:
- **Phase 2 ([test_phase2_scaffold.py](backend/tests/unit/test_phase2_scaffold.py))**: Health/readiness, Prometheus `/metrics`, Alembic `upgrade head` across all 15 tables, ORM roundtrips, secret redaction.
- **Phase 3 ([test_phase3_intelligence.py](backend/tests/unit/test_phase3_intelligence.py))**: Git ref injection blocking, `.env`/binary/`node_modules`/`.gitignore` filtering, incremental commit-hash indexing, hybrid retrieval within token budgets.
- **Phase 4 ([test_phase4_orchestration.py](backend/tests/unit/test_phase4_orchestration.py))**: State machine transitions, token/cost budget enforcement, prompt-injection detection, typed tool path/secret blocking.
- **Phases 5–6 ([test_phase5_6_patch_sandbox.py](backend/tests/unit/test_phase5_6_patch_sandbox.py))**: Diff traversal/secret rejection, syntax-error auto-rollback, `DockerSandboxRunner` isolation flags (`--network none`, `--read-only`, `--user`, `--pids-limit`), quality gate statuses.
- **Phase 10 ([test_phase10_e2e.py](backend/tests/integration/test_phase10_e2e.py))**: Full E2E task lifecycle (`CREATED` → `COMPLETED`), `Idempotency-Key` replay & `409` conflict detection, cross-user RBAC isolation (`403`), cancellation, and bounded repair identical-patch termination.

### Measured Benchmark Results (`benchmarks/run_benchmarks.py`)
Executed against live temporary Git repositories (`provider=mock`, `sandbox=local_restricted`):

| Metric | Measured Value |
|---|---|
| Total Cases (`bugfix`, `feature`, `refactor`, `test_generation`) | `4` |
| Task Success Rate (`COMPLETED`) | `100%` (`4/4`) |
| Target File Localization Rate | `100%` (`4/4`) |
| Tests Pass Rate | `100%` (`4/4`) |
| Average End-to-End Latency | `7715.5 ms` |
| Total Tokens / Cost | `6200` tokens / `$0.0052` |

---

## Quick Start

### Option A: Docker Compose (Recommended for Full Stack)
```bash
cd codepilot
cp .env.example .env
docker compose up --build
```
- **Dashboard**: `http://localhost:5173`
- **API & OpenAPI Docs**: `http://localhost:8010/docs`
- **Prometheus**: `http://localhost:9091`

### Option B: Local Development
```bash
# 1. Backend API
cd codepilot/backend
uvicorn app.main:app --host 127.0.0.1 --port 8010

# 2. Frontend Dashboard
cd codepilot/frontend
pnpm install && pnpm run dev
```

---

## Project Layout

```text
codepilot/
├── backend/
│   ├── app/
│   │   ├── api/v1/          # Auth, repositories, tasks, health, metrics
│   │   ├── core/            # Config, JSON logging, secret redaction, RBAC, rate limits
│   │   ├── db/              # 15 SQLAlchemy 2.x models & session management
│   │   ├── ingestion/       # Safe Git wrappers & isolated worktrees
│   │   ├── indexing/        # Python AST + Tree-sitter fallback + incremental indexer
│   │   ├── retrieval/       # Hybrid lexical/symbol/dependency/semantic retriever
│   │   ├── llm/             # Gemini & Mock providers, injection guard, budgets
│   │   ├── orchestrator/    # 19-state machine & execution pipeline
│   │   ├── planner/         # Structured plan generation & approval
│   │   ├── tools/           # Typed allowlisted tool runner
│   │   ├── patching/        # Unified diff validator, applier, rollback
│   │   ├── sandbox/         # Docker & restricted local sandbox runners
│   │   ├── quality/         # Patch, syntax, pytest, ruff, mypy, security gates
│   │   ├── repair/          # Bounded repair controller
│   │   ├── reporting/       # Evidence-based Markdown/JSON review reports
│   │   └── observability/   # Prometheus metrics
│   ├── alembic/             # Database migrations
│   └── tests/               # Unit & E2E integration tests
├── frontend/                # React + TypeScript + Vite dashboard
├── sandbox/                 # Hardened non-root sandbox Dockerfile
├── benchmarks/              # Issue dataset & reproducible benchmark runner
├── docs/                    # Architecture, Security, API, Testing, ADRs
└── docker-compose.yml
```

---

## Documentation & ADRs
- [Architecture](docs/ARCHITECTURE.md)
- [Security Model](docs/SECURITY.md)
- [API Reference](docs/API.md)
- [Development Guide](docs/DEVELOPMENT.md)
- [Testing Strategy](docs/TESTING.md)
- [Benchmarks](docs/BENCHMARKS.md)
- [ADR 0001: Modular Monolith](docs/adr/0001-modular-monolith.md)
- [ADR 0002: Isolated Worktrees & Docker Sandbox](docs/adr/0002-isolated-worktree-and-docker-sandbox.md)

## Known Limitations
- Live `DockerSandboxRunner` execution requires a reachable Docker daemon; environments without Docker socket access use `LocalRestrictedSandboxRunner`.
- `ruff` and `mypy` quality gates report `NOT_FOUND` when those binaries are absent from the active Python environment (both run in GitHub Actions CI).
