"""The listener: receives Jira webhooks and (from stage 4) starts agent runs.

Several copies run behind the load balancer. Anything they must agree on
goes through the coordination database, never local memory.

Endpoints:
  POST /jira/webhook  signed Jira deliveries
  GET  /health        database, schema and secret status for this copy
"""

import json
import logging
import sys
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from app import config
from app.db.migrate import migrate
from app.listener.webhook import parse_event, signature_valid


class JsonFormatter(logging.Formatter):
    def format(self, record):
        entry = {"level": record.levelname.lower(), "logger": record.name, "msg": record.getMessage()}
        entry.update(getattr(record, "fields", {}))
        return json.dumps(entry)


handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(JsonFormatter())
logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
log = logging.getLogger("listener")

settings = config.load()


@asynccontextmanager
async def lifespan(app):
    applied = migrate(settings.coord_db_url)
    log.info("listener started", extra={"fields": {"instance": settings.instance_id, "migrations": applied}})
    yield


app = FastAPI(title="QA test planning listener", lifespan=lifespan)


@app.post("/jira/webhook")
async def jira_webhook(request: Request):
    body = await request.body()
    try:
        secret = settings.webhook_secret
    except FileNotFoundError:
        # Bootstrap writes the secret before it registers the webhook, so this
        # only happens if someone calls the endpoint before setup finished.
        return Response(status_code=503)
    if not signature_valid(secret, body, request.headers.get("X-Hub-Signature")):
        log.warning("rejected webhook with a missing or invalid signature",
                    extra={"fields": {"instance": settings.instance_id}})
        return Response(status_code=401)

    event = parse_event(body)
    log.info("webhook", extra={"fields": {
        "instance": settings.instance_id, "event": event.event, "ticket": event.ticket_key,
        "status": event.status, "status_change": event.status_change,
    }})
    # Stage 4: claim the ticket and start a run when it entered Ready for
    # Test Planning, Generating or Revising.
    return Response(status_code=204)


@app.get("/health")
def health():
    checks = {"instance": settings.instance_id}
    try:
        with psycopg.connect(settings.coord_db_url, connect_timeout=3) as conn:
            checks["migrations"] = [r[0] for r in conn.execute("SELECT name FROM schema_migrations ORDER BY name")]
        checks["database"] = "ok"
    except psycopg.Error as err:
        checks["database"] = f"error: {err.__class__.__name__}"
    checks["webhook_secret"] = "present" if (settings.state_dir / "webhook_secret").exists() else "missing (run bootstrap)"
    healthy = checks["database"] == "ok"
    return JSONResponse(checks, status_code=200 if healthy else 503)
