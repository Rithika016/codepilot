# Security Model

1. **Authentication & RBAC**: Signed HMAC-SHA256 Bearer tokens and constant-time `X-API-Key` validation; roles `viewer`, `developer`, `admin`; per-owner repository/task isolation.
2. **Untrusted Repository Isolation**:
   - Repository content is wrapped in `<UNTRUSTED_DATA>` markers and scanned for prompt-injection patterns.
   - No arbitrary model-generated shell commands on host; all agent actions use typed allowlisted tools (`TypedToolRunner`).
   - `.env`, `*.pem`, `*.key`, `id_rsa`, binaries, and symlinks escaping root are excluded from indexing and rejected by patch validation.
3. **Secrets Redaction**: API keys, bearer tokens, private keys, and Google/GitHub token patterns are redacted in logs, snippets, and sandbox outputs (`redact_secrets`).
4. **Patch & Sandbox Controls**:
   - Unified diffs reject `..` traversal, `.git/` writes, symlinks, and oversized diffs.
   - `DockerSandboxRunner` enforces `--network none`, non-root `--user 10002:10002`, `--read-only`, `--cpus`, `--memory`, `--pids-limit`, timeout cleanup, and output byte caps.
5. **Audit Trail**: Every repository connection, indexing, task creation, plan approval, execution, cancellation, and final approval is recorded in `audit_events`.
