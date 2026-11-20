"""Settings for the listener and agent, read from the environment.

Every timing value is configurable so the failure drills can shrink them
(for example a 20-second claim expiry) and finish in minutes.
"""

import os
import pathlib
import socket
from dataclasses import dataclass
from datetime import timedelta


@dataclass(frozen=True)
class Settings:
    coord_db_url: str
    linear_team_key: str          # the demo's Linear team, e.g. QATP
    linear_client_id: str         # the agent's OAuth app (client-credentials grant)
    linear_client_secret: str
    linear_api_url: str
    state_dir: pathlib.Path
    instance_id: str
    claim_expiry: timedelta
    time_budget_s: float          # self-check time budget; always less than the claim expiry
    max_iterations: int           # self-check iteration cap
    failed_attempt_limit: int     # no more runs after this many failures in a status window
    poll_interval_s: float        # how often the poller runs (one copy at a time)
    state_age: timedelta          # how long a ticket sits unclaimed in a working status before the poller takes it
    smtp_host: str
    smtp_port: int
    ops_email: str                # late finishes
    techops_email: str            # the poller's stuck-ticket alerts

    @property
    def webhook_secret(self) -> bytes:
        return (self.state_dir / "webhook_secret").read_text().strip().encode()



def load() -> Settings:
    expiry = timedelta(seconds=float(os.environ.get("CLAIM_EXPIRY_SECONDS", 5 * 60)))
    budget = float(os.environ.get("TIME_BUDGET_SECONDS", 4 * 60))
    if budget >= expiry.total_seconds():
        raise ValueError("TIME_BUDGET_SECONDS must be less than CLAIM_EXPIRY_SECONDS")
    return Settings(
        coord_db_url=os.environ["COORD_DB_URL"],
        linear_team_key=os.environ.get("LINEAR_TEAM_KEY", "QATP"),
        linear_client_id=os.environ.get("LINEAR_AGENT_CLIENT_ID", ""),
        linear_client_secret=os.environ.get("LINEAR_AGENT_CLIENT_SECRET", ""),
        linear_api_url=os.environ.get("LINEAR_API_URL", "https://api.linear.app/graphql"),
        state_dir=pathlib.Path(os.environ.get("STATE_DIR", "/state")),
        instance_id=os.environ.get("INSTANCE_ID") or socket.gethostname(),
        claim_expiry=expiry,
        time_budget_s=budget,
        max_iterations=int(os.environ.get("MAX_ITERATIONS", 3)),
        failed_attempt_limit=int(os.environ.get("FAILED_ATTEMPT_LIMIT", 3)),
        poll_interval_s=float(os.environ.get("POLL_INTERVAL_SECONDS", 60)),
        state_age=timedelta(seconds=float(os.environ.get("STATE_AGE_SECONDS", 5 * 60))),
        smtp_host=os.environ.get("SMTP_HOST", "mail"),
        smtp_port=int(os.environ.get("SMTP_PORT", 1025)),
        ops_email=os.environ.get("OPS_EMAIL", "ops@example.com"),
        techops_email=os.environ.get("TECHOPS_EMAIL", "techops@example.com"),
    )
