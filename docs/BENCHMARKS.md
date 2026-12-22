# CodePilot Benchmarks

Reproducible benchmark suite: `benchmarks/run_benchmarks.py` over `benchmarks/dataset.json`.

## Latest Measured Results (`mock` provider, `local_restricted` sandbox)

- **Command**: `python codepilot/benchmarks/run_benchmarks.py`
- **Total Cases**: 4 (`bugfix`, `feature`, `refactor`, `test_generation`)
- **Task Success Rate**: `100%` (4/4 `COMPLETED`)
- **File Localization Rate**: `100%` (4/4)
- **Tests Pass Rate**: `100%` (4/4 `PASS`)
- **Average Latency**: `7715.5 ms`
- **Total Tokens / Cost**: `6200` tokens / `$0.0052`

| Case ID | Category | Status | Localized | Tests | Repairs | Latency (ms) |
|---|---|---|---|---|---:|---:|
| `bench-bug-01` | bugfix | `COMPLETED` | Yes | `PASS` | 0 | 7582 |
| `bench-feat-02` | feature | `COMPLETED` | Yes | `PASS` | 0 | 7083 |
| `bench-refactor-03` | refactor | `COMPLETED` | Yes | `PASS` | 0 | 9317 |
| `bench-test-04` | test_generation | `COMPLETED` | Yes | `PASS` | 0 | 6880 |

> Note: These numbers reflect deterministic `MockLLMProvider` runs. To benchmark with live Gemini, set `LLM_PROVIDER=gemini` and `GEMINI_API_KEY`.
