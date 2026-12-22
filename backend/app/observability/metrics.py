"""Prometheus metrics for CodePilot."""

from prometheus_client import Counter, Histogram

TASKS_TOTAL = Counter(
    "codepilot_tasks_total",
    "Total tasks reaching a state",
    labelnames=("status",),
)

TASK_LATENCY_SECONDS = Histogram(
    "codepilot_task_latency_seconds",
    "Task execution latency in seconds",
)

REPAIR_ATTEMPTS_TOTAL = Counter(
    "codepilot_repair_attempts_total",
    "Total bounded repair attempts executed",
)

TOKENS_USED_TOTAL = Counter(
    "codepilot_tokens_used_total",
    "Total LLM tokens consumed",
)

SECURITY_REJECTIONS_TOTAL = Counter(
    "codepilot_security_rejections_total",
    "Total security violations or rejections",
    labelnames=("reason",),
)
