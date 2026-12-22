# ADR 0001: Modular Monolith Architecture

- **Status**: Accepted
- **Context**: CodePilot needs strong transactional consistency across task state, plans, patches, quality results, and audit events without distributed coordination overhead.
- **Decision**: Implement a modular monolith in `codepilot/backend/app/` with clear package boundaries (`ingestion`, `indexing`, `retrieval`, `planner`, `orchestrator`, `patching`, `sandbox`, `quality`, `reporting`) backed by PostgreSQL + Alembic.
- **Consequences**: Simple local/Compose deployment and atomic transactions today; clean service interfaces allow extracting `sandbox` or `indexing` workers later if needed.
