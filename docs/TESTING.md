# Testing Strategy

CodePilot's test suite (`codepilot/backend/tests/`) verifies:
- **Unit tests**:
  - `test_phase2_scaffold.py`: Config, ORM roundtrips, Alembic migrations, `/health`, `/metrics`, secret redaction.
  - `test_phase3_intelligence.py`: Git ref validation, secret/binary/vendor filtering, incremental indexing, hybrid retrieval.
  - `test_phase4_orchestration.py`: 19-state transitions, token/cost budget enforcement, prompt-injection detection, typed tool path/secret blocking.
  - `test_phase5_6_patch_sandbox.py`: Unified diff validation, apply, syntax-error auto-rollback, Docker sandbox flags, quality gates (`PASS`/`FAIL`/`NOT_FOUND`).
- **Integration & E2E tests**:
  - `test_phase10_e2e.py`: Full workflow (`CREATED` → `COMPLETED`), `Idempotency-Key` replay/conflict, cross-user RBAC isolation, cancellation, and bounded repair identical-patch termination.
