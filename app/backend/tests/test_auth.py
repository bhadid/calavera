"""Calavera's own login: setup code, password, sessions, and what answers without one."""
import pytest
from fastapi.testclient import TestClient

from calavera import __main__ as main
from calavera import auth as auth_module
from calavera.config import Config
from calavera.db import Database

import variants


def make(tmp_path, **extra):
    for name in ("data", "staging", "library/Someone"):
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
    config = Config(
        data_dir=tmp_path / "data", staging_dir=tmp_path / "staging",
        static_dir=tmp_path / "none", wrapper_url="http://127.0.0.1:9", supervisor_url="http://127.0.0.1:9",
        control_token_file=tmp_path / "token", amdl_bin="amdl", ffmpeg_bin="ffmpeg", **extra,
    )
    return TestClient(variants.create_app(config, tmp_path / "library"), base_url="http://localhost")


@pytest.fixture(autouse=True)
def fast_scrypt(monkeypatch):
    monkeypatch.setitem(auth_module.SCRYPT, "n", 2**4)


def setup_code(capsys) -> str:
    line = [line for line in capsys.readouterr().err.splitlines() if "setup code" in line][-1]
    return line.rsplit(" ", 1)[1]


def test_without_a_session_only_the_login_answers(tmp_path):
    http = make(tmp_path)
    r = http.get("/api/jobs")
    assert r.status_code == 401 and r.json()["login"] is True
    for path in ("/api/status", "/api/settings", "/api/events", "/api/jobs/aaaaaaaaaaaa/download", "/api/docs", "/api"):
        assert http.get(path).status_code == 401, path
    assert http.post("/api/jobs", json={"urls": []}).status_code == 401
    assert http.get("/api/health").status_code == 200
    assert http.get("/api/auth").json() == {"enabled": True, "configured": False, "from_env": False, "signed_in": False, "access": None, "ask_name": False, "restricted_only": False, "name": "", "accent": None}


def test_first_password_needs_the_setup_code_from_the_log(tmp_path, capsys):
    http = make(tmp_path)
    http.get("/api/auth")
    code = setup_code(capsys)
    r = http.post("/api/auth/setup", json={"code": "AAAA-AAAA", "password": "long enough"})
    assert r.status_code == 401 and "docker compose logs app" in r.json()["error"]
    r = http.post("/api/auth/setup", json={"code": code.lower().replace("-", ""), "password": "short"})
    assert r.status_code == 422
    r = http.post("/api/auth/setup", json={"code": code.lower().replace("-", " "), "password": "long enough"})
    assert r.status_code == 200
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "secure" not in cookie
    assert http.get("/api/jobs").status_code == 200  # the cookie is kept by the client
    assert http.get("/api/auth").json()["signed_in"] is True
    # Only once.
    assert http.post("/api/auth/setup", json={"code": code, "password": "another one"}).status_code == 409


def test_login_logout_and_the_database_holds_no_secrets(tmp_path, capsys):
    http = make(tmp_path)
    http.get("/api/auth")
    http.post("/api/auth/setup", json={"code": setup_code(capsys), "password": "correct horse"})
    token = http.cookies.get(auth_module.COOKIE)
    http.post("/api/auth/logout")
    assert http.get("/api/jobs").status_code == 401
    assert http.post("/api/auth/login", json={"password": "wrong horse"}).status_code == 401
    assert http.post("/api/auth/login", json={"password": "correct horse"}).status_code == 200
    assert http.get("/api/jobs").status_code == 200
    raw = (tmp_path / "data" / "calavera.db").read_bytes()
    assert b"correct horse" not in raw and token.encode() not in raw


def test_wrong_attempts_are_limited(tmp_path, capsys):
    http = make(tmp_path)
    http.get("/api/auth")
    http.post("/api/auth/setup", json={"code": setup_code(capsys), "password": "correct horse"})
    http.post("/api/auth/logout")
    for _ in range(auth_module.MAX_FAILURES):
        assert http.post("/api/auth/login", json={"password": "nope nope"}).status_code == 401
    r = http.post("/api/auth/login", json={"password": "correct horse"})
    assert r.status_code == 429 and "Try again" in r.json()["error"]


def test_changing_the_password_ends_the_other_sessions(tmp_path, capsys):
    http = make(tmp_path)
    http.get("/api/auth")
    http.post("/api/auth/setup", json={"code": setup_code(capsys), "password": "correct horse"})
    other = TestClient(http.app, base_url="http://localhost")
    assert other.post("/api/auth/login", json={"password": "correct horse"}).status_code == 200
    assert http.post("/api/auth/password", json={"current": "wrong", "new": "battery staple"}).status_code == 401
    assert http.post("/api/auth/password", json={"current": "correct horse", "new": "battery staple"}).status_code == 200
    assert http.get("/api/jobs").status_code == 200
    assert other.get("/api/jobs").status_code == 401
    assert other.post("/api/auth/login", json={"password": "battery staple"}).status_code == 200


def test_a_password_from_the_environment(tmp_path, capsys):
    http = make(tmp_path, password="from the env")
    assert http.get("/api/auth").json()["configured"] is True
    assert "setup code" not in capsys.readouterr().err
    assert http.post("/api/auth/setup", json={"code": "x", "password": "whatever1"}).status_code == 409
    assert http.post("/api/auth/login", json={"password": "from the env"}).status_code == 200
    r = http.post("/api/auth/password", json={"current": "from the env", "new": "something else"})
    assert r.status_code == 409 and "APP_PASSWORD" in r.json()["error"]


def test_login_off(tmp_path):
    http = make(tmp_path, login=False)
    assert http.get("/api/jobs").status_code == 200
    assert http.get("/api/auth").json()["signed_in"] is True


def test_the_cookie_is_secure_behind_https(tmp_path):
    http = make(tmp_path, password="from the env")
    r = http.post("/api/auth/login", json={"password": "from the env"}, headers={"x-forwarded-proto": "https"})
    assert "secure" in r.headers["set-cookie"].lower()


def test_reset_password_from_the_command_line(tmp_path, capsys, monkeypatch):
    http = make(tmp_path)
    http.get("/api/auth")
    http.post("/api/auth/setup", json={"code": setup_code(capsys), "password": "correct horse"})
    monkeypatch.setenv("CALAVERA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("CALAVERA_IN_MEMORY", raising=False)
    monkeypatch.delenv("CALAVERA_PASSWORD", raising=False)
    assert main.command(["reset-password"]) == 0
    assert "setup code" in capsys.readouterr().out
    assert http.get("/api/jobs").status_code == 401
    state = http.get("/api/auth").json()
    assert state["configured"] is False
    assert setup_code(capsys)  # a new one, logged by the running app


def test_reset_password_in_memory_says_restart(monkeypatch, capsys):
    monkeypatch.setenv("CALAVERA_IN_MEMORY", "1")
    assert main.command(["reset-password"]) == 1
    assert "restart" in capsys.readouterr().out


def test_session_tokens_are_kept_hashed(tmp_path):
    db = Database(tmp_path / "x.db")
    a = auth_module.Auth(db, env_password="pw pw pw pw")
    token = a.new_session()
    assert a.session_valid(token) and not a.session_valid(token + "x") and not a.session_valid(None)
    assert token not in str(db.list_sessions())


def test_a_page_load_renews_the_cookie(tmp_path):
    http = make(tmp_path, password="from the env")
    http.post("/api/auth/login", json={"password": "from the env"})
    assert "max-age" in http.get("/api/auth").headers["set-cookie"].lower()
    http.post("/api/auth/logout")
    assert "set-cookie" not in http.get("/api/auth").headers


def test_the_setup_code_can_be_checked_before_the_password(tmp_path, capsys):
    http = make(tmp_path)
    http.get("/api/auth")
    code = setup_code(capsys)
    assert http.post("/api/auth/setup-code", json={"code": "AAAA-AAAA"}).status_code == 401
    assert http.post("/api/auth/setup-code", json={"code": code.replace("-", "")}).status_code == 200
    assert http.get("/api/auth").json()["configured"] is False  # checking sets nothing
    for _ in range(auth_module.MAX_FAILURES):
        http.post("/api/auth/setup-code", json={"code": "AAAA-AAAA"})
    assert http.post("/api/auth/setup-code", json={"code": code}).status_code == 429


def test_the_name_and_accent_are_shown_before_signing_in(tmp_path, capsys):
    http = make(tmp_path)
    http.get("/api/auth")
    code = setup_code(capsys)
    assert http.post("/api/auth/setup", json={"code": code, "password": "long enough"}).status_code == 200
    assert http.put("/api/settings", json={"name": "  Music at Home "}).status_code == 200
    assert http.put("/api/settings", json={"accent": 145}).status_code == 200
    assert http.get("/api/settings").json()["settings"]["name"] == "Music at Home"
    http.post("/api/auth/logout")
    assert http.get("/api/settings").status_code == 401
    state = http.get("/api/auth").json()
    assert state["name"] == "Music at Home" and state["accent"] == 145
