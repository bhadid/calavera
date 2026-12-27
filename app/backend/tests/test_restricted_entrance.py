"""The header a reverse proxy adds to allow restricted access at most
(access.restricted_only)."""
import re

import pytest
from fastapi.testclient import TestClient

from calavera import access
from calavera import auth as auth_module
from calavera.auth import COOKIE
from calavera.db import Database

from test_restricted import MAIN, SECOND, add, make_app, quick, routes_of, sign_in  # noqa: F401 (quick: a fixture)
from test_sessions import read_stream

MARK = {"X-Calavera-Access": "restricted"}
WRONG = (401, {"error": "Wrong password."})
SIGN_IN = (401, {"error": "Sign in again.", "login": True})


def entrance(app, token=None, **headers):
    """A browser that comes in through the proxy."""
    http = TestClient(app, base_url="http://localhost", headers=headers or MARK)
    if token:
        http.cookies.set(COOKIE, token)
    return http


def log_in(http, password):
    r = http.post("/api/auth/login", json={"password": password})
    return r.status_code, r.json()


def requests_of(app):
    """One request for every API route and method."""
    for route in routes_of(app.router):
        if route.path.startswith("/api"):
            for method in route.methods - {"HEAD"}:
                yield route, method, re.sub(r"\{[^}]+\}", "1", route.path)


def ask(http, method, path):
    return http.request(method, path, json={} if method in ("POST", "PUT") else None)


@pytest.fixture
def app(tmp_path):
    return make_app(tmp_path)


def test_no_route_gives_more_than_restricted_access(app):
    full = sign_in(app, MAIN)
    token = full.cookies.get(COOKIE)
    asked = 0
    for route, method, path in requests_of(app):
        if access.level_of(route.endpoint) == access.PUBLIC or path == "/api/events":
            continue
        for http in (entrance(app), entrance(app, token)):  # signed out, and with a full session
            r = ask(http, method, path)
            assert (r.status_code, r.json()) == SIGN_IN, (method, path)
        if access.level_of(route.endpoint) == access.FULL:
            kid = entrance(app)
            assert log_in(kid, SECOND)[0] == 200
            r = ask(kid, method, path)
            assert (r.status_code, r.json()) == (403, {"error": access.NEEDS_FULL}), (method, path)
        asked += 1
    assert asked > 30
    assert full.get("/api/settings").status_code == 200  # it still counts elsewhere


def test_a_route_that_was_not_marked_is_refused(tmp_path):
    app = make_app(tmp_path)
    app.router.routes[:] = [r for r in app.router.routes if getattr(r, "path", "") != "/api/{rest:path}"]

    @app.get("/api/forgotten")
    async def forgotten():
        return {}

    kid = entrance(app)
    log_in(kid, SECOND)
    assert kid.get("/api/forgotten").status_code == 403
    assert entrance(app, sign_in(app, MAIN).cookies.get(COOKIE)).get("/api/forgotten").status_code == 401


def test_the_restricted_password_works(app):
    kid = entrance(app)
    assert log_in(kid, SECOND)[0] == 200
    assert kid.get("/api/auth").json()["access"] == "restricted"
    assert add(kid, 1)[0]["restricted"] is True
    assert len(kid.get("/api/jobs").json()["jobs"]) == 1
    # The same session, whichever way it comes in.
    assert entrance(app, kid.cookies.get(COOKIE)).get("/api/jobs").status_code == 200
    assert kid.post("/api/auth/logout").status_code == 200
    assert kid.get("/api/jobs").status_code == 401


def test_the_main_password_is_a_wrong_one_and_is_not_compared(app, monkeypatch):
    compared = []
    real = auth_module.Auth._password_matches
    monkeypatch.setattr(auth_module.Auth, "_password_matches", lambda self, *a: compared.append(a) or real(self, *a))
    http = entrance(app)
    assert log_in(http, MAIN) == log_in(http, "something else") == WRONG
    assert compared == []
    assert COOKIE not in http.cookies


def test_the_main_password_counts_as_a_failed_attempt(app):
    http = entrance(app)
    for _ in range(auth_module.MAX_FAILURES):
        assert log_in(http, MAIN) == WRONG
    assert log_in(http, SECOND)[0] == 429


@pytest.mark.parametrize("value", ["restricted", "", "full", "none", "off", "0", "Restricted, full"])
def test_the_value_does_not_matter(app, value):
    token = sign_in(app, MAIN).cookies.get(COOKIE)
    http = entrance(app, token, **{"x-calavera-access": value})
    assert http.get("/api/jobs").status_code == 401
    assert log_in(http, MAIN) == WRONG


def test_sent_twice(app):
    token = sign_in(app, MAIN).cookies.get(COOKIE)
    http = TestClient(app, base_url="http://localhost", cookies={COOKIE: token})
    assert http.get("/api/jobs").status_code == 200
    twice = [("x-calavera-access", "full"), ("X-Calavera-Access", "restricted")]
    assert http.get("/api/jobs", headers=twice).status_code == 401


def test_a_full_session_is_neither_renewed_nor_used(tmp_path, app):
    full = sign_in(app, MAIN)
    db = Database(tmp_path / "data" / "calavera.db")
    session = db.list_sessions()[0]
    db.touch_session(session["id"], session["seen_at"] - 1000)
    before = db.list_sessions()
    http = entrance(app, full.cookies.get(COOKIE))
    r = http.get("/api/auth")
    assert r.json()["signed_in"] is False and r.json()["access"] is None
    assert "set-cookie" not in r.headers
    assert http.post("/api/auth/logout").status_code == 401
    assert db.list_sessions() == before
    db.close()


def test_signed_out_it_says_nothing_about_the_install(tmp_path):
    seen = []
    for name, extra in {
        "set": {}, "unset": {"password": "", "restricted_password": ""}, "off": {"login": False},
    }.items():
        http = entrance(make_app(tmp_path / name, **extra))
        assert http.get("/api/health").json() == {"status": "ok"}
        seen.append(http.get("/api/auth").json())
    assert seen[0] == {
        "enabled": True, "configured": True, "from_env": False, "signed_in": False, "access": None, "ask_name": False, "restricted_only": True,
        "name": "", "accent": None,
    }
    assert seen[0] == seen[1] == seen[2]


def test_the_first_password_is_not_chosen_there(tmp_path, capsys):
    app = make_app(tmp_path, password="")
    here = TestClient(app, base_url="http://localhost")
    here.get("/api/auth")
    code = capsys.readouterr().err.strip().rsplit(" ", 1)[1]
    http = entrance(app)
    for path, body in (("setup", {"code": code, "password": "long enough"}), ("setup-code", {"code": code}), ("setup", {})):
        r = http.post(f"/api/auth/{path}", json=body)
        assert (r.status_code, r.json()) == (404, {"error": "No such API endpoint."})
    # Until then the restricted password opens nothing, and says no more than that.
    assert log_in(http, SECOND) == WRONG
    assert here.post("/api/auth/setup", json={"code": code, "password": "long enough"}).status_code == 200
    assert log_in(http, SECOND)[0] == 200


def test_login_off_opens_nothing_there(tmp_path):
    app = make_app(tmp_path, login=False)
    for _route, method, path in requests_of(app):
        if path not in ("/api/health", "/api/auth", "/api/auth/login", "/api/auth/setup", "/api/auth/setup-code"):
            r = ask(entrance(app), method, path)
            assert (r.status_code, r.json()) == SIGN_IN, (method, path)
    for password in (MAIN, SECOND):
        assert log_in(entrance(app), password) == WRONG
    assert TestClient(app, base_url="http://localhost").get("/api/jobs").status_code == 200


def test_two_equal_passwords_open_nothing_there(tmp_path):
    app = make_app(tmp_path, restricted_password=MAIN)
    assert log_in(entrance(app), MAIN) == WRONG
    assert sign_in(app, MAIN).get("/api/auth").json()["access"] == "full"


def test_the_api_explorer(tmp_path):
    app = make_app(tmp_path, api_docs=True)
    token = sign_in(app, MAIN).cookies.get(COOKIE)
    kid = entrance(app)
    log_in(kid, SECOND)
    for path in ("/api/docs", "/api/openapi.json"):
        assert entrance(app, token).get(path).status_code == 401
        assert kid.get(path).status_code == 403


def test_live_updates_end_with_the_session(tmp_path, app):
    kid = entrance(app)
    log_in(kid, SECOND)
    mine = add(kid, 1)[0]
    full = sign_in(app, MAIN)

    def act(manager):
        assert full.delete(f"/api/auth/sessions/{mine['session_id']}").status_code == 200
        manager._log(mine["id"], "secret")

    sent, _ = read_stream(app, kid, act)
    assert "secret" not in "".join(sent)
