"""Beacon's HTTP API and public status page.

Run with: uvicorn beacon.api:app --host 0.0.0.0 --port 8000
"""

import secrets
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import redis
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel, ConfigDict, Field, HttpUrl
from sqlalchemy import Integer, cast, func, select, text
from sqlalchemy.orm import Session

from beacon import config, log
from beacon.db import SessionLocal, engine
from beacon.models import Check, Incident, Monitor

if not config.API_KEY:
    raise SystemExit("missing required env var: API_KEY")

logger = log.setup("beacon.api")
app = FastAPI(title="Beacon")
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
queue = redis.Redis.from_url(config.REDIS_URL, socket_timeout=2)

# --- Metrics -----------------------------------------------------------------

REQUESTS = Counter("http_requests_total", "HTTP requests", ["method", "path", "status"])
LATENCY = Histogram("http_request_duration_seconds", "HTTP request latency", ["method", "path"])


@app.middleware("http")
async def metrics_middleware(request: Request, call_next):
    start = time.perf_counter()
    status = 500  # if the handler raises, we still count the request as a 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        # Label by route *template* (/monitors/{monitor_id}), not the real path
        # (/monitors/17). Real paths would create one time series per id and
        # blow up Prometheus memory ("high cardinality").
        route = request.scope.get("route")
        path = route.path if route else "unmatched"
        LATENCY.labels(request.method, path).observe(time.perf_counter() - start)
        REQUESTS.labels(request.method, path, str(status)).inc()


@app.get("/metrics", include_in_schema=False)
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


# --- Health --------------------------------------------------------------------


@app.get("/healthz")
def healthz():
    # Liveness: "is this process alive?" Deliberately checks nothing else.
    # If it checked the database, a DB outage would make Kubernetes restart
    # every API pod, which fixes nothing.
    return {"status": "ok"}


@app.get("/readyz")
def readyz(response: Response):
    # Readiness: "can this instance serve traffic right now?" Kubernetes stops
    # routing requests to the pod while this fails, but doesn't kill it.
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        queue.ping()
    except Exception as exc:
        response.status_code = 503
        return {"status": "not ready", "error": str(exc)}
    return {"status": "ready"}


# --- Dependencies ----------------------------------------------------------------


def get_session():
    with SessionLocal() as session:
        yield session


def require_api_key(x_api_key: str = Header(default="")):
    # compare_digest takes the same time whether the first or last character
    # differs, so attackers can't guess the key one character at a time.
    if not secrets.compare_digest(x_api_key, config.API_KEY):
        raise HTTPException(status_code=401, detail="invalid or missing X-API-Key")


# --- Monitors API -----------------------------------------------------------------


class MonitorIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    url: HttpUrl
    interval_seconds: int = Field(default=60, ge=10, le=3600)
    expected_status: int = Field(default=200, ge=100, le=599)


class MonitorOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    url: str
    interval_seconds: int
    expected_status: int
    current_state: str
    next_check_at: datetime


class CheckOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    checked_at: datetime
    ok: bool
    status_code: int | None
    latency_ms: int
    error: str | None


def _get_monitor(session: Session, monitor_id: int) -> Monitor:
    monitor = session.get(Monitor, monitor_id)
    if monitor is None:
        raise HTTPException(status_code=404, detail="monitor not found")
    return monitor


@app.post(
    "/monitors", status_code=201, response_model=MonitorOut, dependencies=[Depends(require_api_key)]
)
def create_monitor(body: MonitorIn, session: Session = Depends(get_session)):
    monitor = Monitor(
        name=body.name,
        url=str(body.url),
        interval_seconds=body.interval_seconds,
        expected_status=body.expected_status,
        next_check_at=datetime.now(UTC),  # check it straight away
    )
    session.add(monitor)
    session.commit()
    logger.info("monitor created", extra={"fields": {"monitor_id": monitor.id}})
    return monitor


@app.get("/monitors", response_model=list[MonitorOut], dependencies=[Depends(require_api_key)])
def list_monitors(session: Session = Depends(get_session)):
    return session.scalars(select(Monitor).order_by(Monitor.id)).all()


@app.get(
    "/monitors/{monitor_id}", response_model=MonitorOut, dependencies=[Depends(require_api_key)]
)
def get_monitor(monitor_id: int, session: Session = Depends(get_session)):
    return _get_monitor(session, monitor_id)


@app.delete("/monitors/{monitor_id}", status_code=204, dependencies=[Depends(require_api_key)])
def delete_monitor(monitor_id: int, session: Session = Depends(get_session)):
    session.delete(
        _get_monitor(session, monitor_id)
    )  # checks + incidents go too (ON DELETE CASCADE)
    session.commit()
    logger.info("monitor deleted", extra={"fields": {"monitor_id": monitor_id}})


@app.get(
    "/monitors/{monitor_id}/checks",
    response_model=list[CheckOut],
    dependencies=[Depends(require_api_key)],
)
def list_checks(monitor_id: int, limit: int = 50, session: Session = Depends(get_session)):
    _get_monitor(session, monitor_id)
    limit = max(1, min(limit, 500))  # never let a client ask for a million rows
    query = (
        select(Check)
        .where(Check.monitor_id == monitor_id)
        .order_by(Check.checked_at.desc())
        .limit(limit)
    )
    return session.scalars(query).all()


# --- Public status page -------------------------------------------------------------


@app.get("/status", response_class=HTMLResponse)
def status_page(request: Request, session: Session = Depends(get_session)):
    since = datetime.now(UTC) - timedelta(hours=24)
    uptime_rows = session.execute(
        select(Check.monitor_id, func.avg(cast(Check.ok, Integer)))
        .where(Check.checked_at >= since)
        .group_by(Check.monitor_id)
    ).all()
    uptime = {monitor_id: round(float(avg) * 100, 2) for monitor_id, avg in uptime_rows}

    monitors = []
    for monitor in session.scalars(select(Monitor).order_by(Monitor.name)):
        recent = session.scalars(
            select(Check)
            .where(Check.monitor_id == monitor.id)
            .order_by(Check.checked_at.desc())
            .limit(50)
        ).all()
        monitors.append(
            {"monitor": monitor, "uptime": uptime.get(monitor.id), "checks": list(reversed(recent))}
        )

    incidents = session.execute(
        select(Incident, Monitor.name)
        .join(Monitor, Monitor.id == Incident.monitor_id)
        .order_by(Incident.started_at.desc())
        .limit(10)
    ).all()

    return templates.TemplateResponse(
        request, "status.html", {"monitors": monitors, "incidents": incidents}
    )

