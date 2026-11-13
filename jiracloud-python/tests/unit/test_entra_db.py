"""Entra sign-in to Azure Database for PostgreSQL: a fresh token as the password, only when asked for."""

from types import SimpleNamespace

from psycopg.conninfo import conninfo_to_dict

from app import coord

URL = "host=qa-demo.postgres.database.azure.com dbname=coord user=qa-agent sslmode=require"


class FakeCredential:
    def __init__(self):
        self.scopes = []

    def get_token(self, scope):
        self.scopes.append(scope)
        return SimpleNamespace(token=f"token-{len(self.scopes)}")


def test_local_urls_pass_through(monkeypatch):
    monkeypatch.delenv("COORD_DB_AUTH", raising=False)
    assert coord.conninfo("postgresql://coord:pw@coord-db:5432/coord") == "postgresql://coord:pw@coord-db:5432/coord"


def test_entra_adds_a_fresh_token_per_connection(monkeypatch):
    monkeypatch.setenv("COORD_DB_AUTH", "entra")
    credential = FakeCredential()
    monkeypatch.setattr(coord, "_credential", credential)
    first, second = conninfo_to_dict(coord.conninfo(URL)), conninfo_to_dict(coord.conninfo(URL))
    assert (first["password"], second["password"]) == ("token-1", "token-2")
    assert first["user"] == "qa-agent" and first["sslmode"] == "require"
    assert credential.scopes == [coord.ENTRA_SCOPE] * 2
