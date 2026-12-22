# Development & Testing Guide

## Backend Setup
- Python 3.12+ (`pyproject.toml`, `requirements.txt`)
- Run migrations: `alembic upgrade head`
- Run tests: `pytest -q` (uses isolated SQLite temp DBs and `MockLLMProvider` by default)
- Opt-in Gemini provider: set `LLM_PROVIDER=gemini` and `GEMINI_API_KEY=...`

## Frontend Setup
- Node 22+ with `pnpm` or `npm`
- `pnpm install && pnpm run build`

## Limitations & Known Gaps
- `DockerSandboxRunner` requires a reachable Docker daemon; environments without Docker daemon access (such as restricted sandboxes) use `LocalRestrictedSandboxRunner`.
- `TreeSitterFallbackParser` uses structural regex fallback when `tree-sitter` language grammars are not installed.
- `ruff` and `mypy` gates report `NOT_FOUND` honestly when those binaries are not installed in the active environment.
