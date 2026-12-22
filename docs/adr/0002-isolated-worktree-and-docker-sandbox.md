# ADR 0002: Isolated Git Worktrees & Hardened Docker Sandbox

- **Status**: Accepted
- **Context**: Running untrusted repository code and tests on the host exposes secrets and filesystem state.
- **Decision**: Execute all patch applications in detached Git worktrees and run quality commands inside `--network none`, non-root, read-only Docker containers (with `LocalRestrictedSandboxRunner` fallback when Docker daemon is unavailable).
- **Consequences**: Host repositories and user working trees are never modified; sandbox resource limits prevent fork bombs and runaway processes.
