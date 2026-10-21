"""Settings for the listener and agent, read from the environment."""

import os
import pathlib
import socket
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    coord_db_url: str
    jira_url: str
    state_dir: pathlib.Path
    instance_id: str

    @property
    def webhook_secret(self) -> bytes:
        return (self.state_dir / "webhook_secret").read_text().strip().encode()

    @property
    def agent_token(self) -> str:
        return (self.state_dir / "agent.token").read_text().strip()


def load() -> Settings:
    return Settings(
        coord_db_url=os.environ["COORD_DB_URL"],
        jira_url=os.environ.get("JIRA_URL", "http://jira:8080"),
        state_dir=pathlib.Path(os.environ.get("STATE_DIR", "/state")),
        instance_id=os.environ.get("INSTANCE_ID") or socket.gethostname(),
    )
