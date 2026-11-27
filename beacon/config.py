"""All settings come from environment variables (12-factor config).

The same code and the same Docker image run on a laptop, in CI, in staging
and in production. Only the environment changes.
"""

import os


def _require(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        # Fail fast: refuse to start instead of crashing on the first request.
        raise SystemExit(f"missing required env var: {name}")
    return value


DATABASE_URL = _require("DATABASE_URL")
REDIS_URL = _require("REDIS_URL")

# Only the API needs this; it checks for it itself (see api.py).
API_KEY = os.environ.get("API_KEY", "")

# Optional: where outage alerts are POSTed (a Discord webhook URL).
ALERT_WEBHOOK_URL = os.environ.get("ALERT_WEBHOOK_URL", "")

LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")
CHECK_TIMEOUT_SECONDS = float(os.environ.get("CHECK_TIMEOUT_SECONDS", "5"))
SCHEDULER_INTERVAL_SECONDS = float(os.environ.get("SCHEDULER_INTERVAL_SECONDS", "10"))
METRICS_PORT = int(os.environ.get("METRICS_PORT", "9100"))

QUEUE_KEY = "beacon:checks"
PENDING_TTL_SECONDS = 600


def pending_key(monitor_id: int) -> str:
    """Redis key that marks a monitor as 'already waiting in the queue'."""
    return f"beacon:pending:{monitor_id}"

