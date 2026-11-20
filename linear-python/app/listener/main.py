"""The listener: receives Linear webhooks, starts agent runs, and runs the poller.

Several copies run behind the load balancer. Anything they must agree on
goes through the coordination database, never local memory.

Endpoints:
  POST /linear/webhook  signed Linear deliveries (through the cloudflared tunnel)
  GET  /health        database, schema and secret status for this copy
"""

import os

# Coolhand Labs traces every Claude API call by patching the HTTP client the
# Anthropic SDK uses, so it must load before anything creates that client.
# Without a COOLHAND_API_KEY the improvement layer is off.
if os.environ.get("COOLHAND_API_KEY"):
    import coolhand  # noqa: F401  (auto-initializes from the environment)

import json
import logging
import sys
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from concurrent.futures import ThreadPoolExecutor

from app import config
from app.agent import llm as llm_module
from app.db.migrate import migrate
from app.linear_client import LinearError
from app.listener import poller
from app.listener.dispatch import Context, handle_change
from app.listener.webhook import fresh, parse_event, signature_valid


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
context = Context(settings=settings, llm=llm_module.from_env(), executor=ThreadPoolExecutor(max_workers=4))


@asynccontextmanager
async def lifespan(app):
    applied = migrate(settings.coord_db_url)
    log.info("listener started", extra={"fields": {"instance": settings.instance_id, "migrations": applied}})
    sweeper = poller.start(context)
    yield
    sweeper.stop.set()


app = FastAPI(title="QA test planning listener", lifespan=lifespan)


@app.post("/linear/webhook")
async def linear_webhook(request: Request):
    body = await request.body()
    try:
        secret = settings.webhook_secret
    except FileNotFoundError:
        # Bootstrap writes the secret before it registers the webhook, so this
        # only happens if someone calls the endpoint before setup finished.
        return Response(status_code=503)
    if not signature_valid(secret, body, request.headers.get("Linear-Signature")):
        log.warning("rejected webhook with a missing or invalid signature",
                    extra={"fields": {"instance": settings.instance_id}})
        return Response(status_code=401)
    if not fresh(body):
        log.warning("rejected a stale webhook (more than a minute old: a replay?)",
                    extra={"fields": {"instance": settings.instance_id}})
        return Response(status_code=401)

    event = parse_event(body)
    fields = {"instance": settings.instance_id, "event": event.event, "ticket": event.ticket_key,
              "status": event.status, "status_change": event.status_change}
    if event.team_key and event.team_key != settings.linear_team_key:
        fields["action"] = "another team"
    # Only state changes, new tickets and a person changing the assignee (to
    # hand a Revising ticket back by unassigning it) can mean work. Other field
    # edits can't, and neither can the agent's own assign and unassign.
    elif event.ticket_id and (event.status_change or event.created or event.assignee_changed):
        # Linear gives up on a delivery after 5 seconds, and the claim, re-read and
        # transition can take longer, so answer now and handle it in the background.
        # Handling is idempotent (the claim), and the poller is the safety net.
        context.executor.submit(handle_in_background, event, fields)
        fields["action"] = "queued"
    log.info("webhook", extra={"fields": fields})
    return Response(status_code=200)


def handle_in_background(event, fields) -> None:
    fields = dict(fields)
    try:
        if event.assignee_changed and not (event.status_change or event.created) and not made_by_a_person(event):
            return   # the agent's own assign or unassign
        fields["action"] = handle_change(context, event.ticket_id, event.status_change)
        log.info("webhook handled", extra={"fields": fields})
    except (LinearError, psycopg.Error) as err:
        # The poller picks the ticket up later.
        fields["action"] = f"error: {err}"
        log.error("webhook handling failed", extra={"fields": fields})


def made_by_a_person(event) -> bool:
    try:
        return event.actor != context.linear.username()
    except LinearError:
        return False   # can't tell yet (bootstrap still running); the poller is the safety net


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
