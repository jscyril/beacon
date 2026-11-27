import redis
from fastapi import FastAPI, Response
from sqlalchemy import text

from beacon import config
from beacon.db import engine

app = FastAPI(title="Beacon")
queue = redis.Redis.from_url(config.REDIS_URL, socket_timeout=2)


@app.get("/healthz")
def healthz():
    # Liveness: "is this process alive?" Deliberately checks nothing else.
    return {"status": "ok"}


@app.get("/readyz")
def readyz(response: Response):
    # Readiness: "can this instance serve traffic right now?"
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        queue.ping()
    except Exception as exc:
        response.status_code = 503
        return {"status": "not ready", "error": str(exc)}
    return {"status": "ready"}
