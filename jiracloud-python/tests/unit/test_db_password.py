"""The coordination database's password: from a mounted secret file in AKS, or in the URL locally."""

from psycopg.conninfo import conninfo_to_dict

from app import coord

URL = "host=coord-db port=5432 dbname=coord user=coord sslmode=disable"


def test_local_urls_pass_through(monkeypatch):
    monkeypatch.delenv("COORD_DB_PASSWORD_FILE", raising=False)
    assert coord.conninfo("postgresql://coord:pw@coord-db:5432/coord") == "postgresql://coord:pw@coord-db:5432/coord"


def test_the_password_comes_from_the_mounted_file_on_each_connect(monkeypatch, tmp_path):
    secret = tmp_path / "coord_db_password"
    secret.write_text("first\n")
    monkeypatch.setenv("COORD_DB_PASSWORD_FILE", str(secret))
    assert conninfo_to_dict(coord.conninfo(URL)) == {
        "host": "coord-db", "port": "5432", "dbname": "coord", "user": "coord", "sslmode": "disable", "password": "first"}
    secret.write_text("rotated")
    assert conninfo_to_dict(coord.conninfo(URL))["password"] == "rotated"
