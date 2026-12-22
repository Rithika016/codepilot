# API Reference (`/api/v1`)

OpenAPI interactive docs are served at `/docs` and `/openapi.json`.

## Endpoints
- `GET /api/v1/health`, `GET /api/v1/health/ready`, `GET /api/v1/metrics`
- `POST /api/v1/auth/token`, `GET /api/v1/auth/me`
- `POST /api/v1/repositories`, `GET /api/v1/repositories`, `GET /api/v1/repositories/{repo_id}`
- `POST /api/v1/repositories/{repo_id}/index`, `GET /api/v1/repositories/{repo_id}/files`
- `POST /api/v1/tasks` *(supports `Idempotency-Key`)*, `GET /api/v1/tasks` *(paginated)*, `GET /api/v1/tasks/{task_id}`
- `POST /api/v1/tasks/{task_id}/plan/approve`
- `POST /api/v1/tasks/{task_id}/execute`
- `POST /api/v1/tasks/{task_id}/approve`
- `POST /api/v1/tasks/{task_id}/cancel`
- `POST /api/v1/tasks/{task_id}/retry`
- `GET /api/v1/tasks/{task_id}/diff`, `/report`, `/events`, `/tool-calls`
- `GET /api/v1/audit-events`

All domain errors return:
```json
{"error": {"code": "error_code", "message": "Human readable message", "details": {}}}
```
