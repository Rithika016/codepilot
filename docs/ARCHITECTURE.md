# CodePilot Architecture

CodePilot is structured as a **modular monolith** with explicit module boundaries and PostgreSQL-persisted state.

```mermaid
flowchart LR
    UI["React/TS Dashboard"] --> API["FastAPI /api/v1"]
    API --> Auth["Auth / RBAC / Rate Limit"]
    API --> Ingestion["Git Safe Ingestion"]
    Ingestion --> Indexing["AST & Structural Indexer"]
    Indexing --> DB[("PostgreSQL 17 / SQLite")]
    API --> Planner["Planner + Hybrid Retrieval"]
    Planner --> LLM["LLMProvider (Gemini / Mock)"]
    API --> Orchestrator["19-State Machine & Pipeline"]
    Orchestrator --> Patch["Unified Diff Validator & Applier"]
    Orchestrator --> Sandbox["Docker / Restricted Sandbox"]
    Sandbox --> Quality["Quality Gates Engine"]
    Quality --> Repair["Bounded Repair Controller (max 3)"]
    Orchestrator --> Report["Evidence Report Generator"]
```

## Explicit Task State Machine

`CREATED → VALIDATED → INDEXED → ANALYZED → PLAN_READY → PLAN_APPROVED → PATCH_GENERATED → PATCH_VALIDATED → PATCH_APPLIED → TESTING → FAILURE_ANALYSIS → REPAIRING → REVIEW_READY → HUMAN_APPROVAL → COMPLETED`

Terminal abort states: `FAILED`, `CANCELLED`, `TIMED_OUT`, `SECURITY_REJECTED`.
