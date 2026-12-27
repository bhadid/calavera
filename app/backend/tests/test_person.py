"""Whose browser it is: asked once with restricted access, shown with full access."""
import json
import sqlite3

import pytest

from calavera.auth import COOKIE, SESSION_NAME_MAX, token_key
from calavera.db import Database
from calavera.jobs import STREAM_ENDS

from test_restricted import MAIN, SECOND, add, make_app, quick, sign_in  # noqa: F401 (quick: a fixture)
from test_sessions import read_stream


@pytest.fixture
def app(tmp_path):
    return make_app(tmp_path)


def asked(http):
    return http.get("/api/auth").json()["ask_name"]


def say(http, name):
    return http.put("/api/auth/person", json={"name": name})


def listed(full):
    return next(s for s in full.get("/api/auth/sessions").json()["sessions"] if s["access"] == "restricted")


def test_asked_once(app):
    full, kid = sign_in(app, MAIN), sign_in(app, SECOND)
    before = add(kid, 1)[0]
    assert before["session_name"] == "Unknown browser"
    assert asked(kid) and not asked(full)
    assert say(kid, " \t ").status_code == 422 and asked(kid)
    assert say(kid, "  Anna\n Maria ").json() == {"name": "Anna Maria"}
    assert not asked(kid)
    assert (listed(full)["person"], listed(full)["name"]) == ("Anna Maria", "Unknown browser")
    add(kid, 2)
    # Also on what it added before.
    assert {j["session_name"] for j in full.get("/api/jobs").json()["jobs"]} == {"Anna Maria · Unknown browser"}
    r = say(kid, "Ben")
    assert r.status_code == 409 and listed(full)["person"] == "Anna Maria"


def test_only_its_own(app):
    full, anna, ben = sign_in(app, MAIN), sign_in(app, SECOND), sign_in(app, SECOND)
    say(anna, "Anna")
    assert asked(ben)
    others = [s["id"] for s in full.get("/api/auth/sessions").json()["sessions"]]
    for session_id in others:
        assert ben.put(f"/api/auth/sessions/{session_id}", json={"name": "x", "person": "x"}).status_code == 403
    assert ben.put("/api/auth/person", json={"name": "Ben", "id": others[0]}).status_code == 200
    assert sorted(s["person"] for s in full.get("/api/auth/sessions").json()["sessions"]) == ["", "Anna", "Ben"]


def test_full_access_has_no_person(tmp_path, app):
    full = sign_in(app, MAIN)
    assert say(full, "Me").status_code == 409
    mine = full.get("/api/auth/sessions").json()["sessions"][0]["id"]
    assert full.put(f"/api/auth/sessions/{mine}", json={"name": "Mac", "person": "Me"}).json() == {"name": "Mac", "person": ""}
    assert say(sign_in(make_app(tmp_path / "off", login=False), MAIN), "Me").status_code == 409


def test_full_access_changes_it(app):
    full, kid = sign_in(app, MAIN), sign_in(app, SECOND)
    say(kid, "Ana")
    add(kid, 1)
    path = f"/api/auth/sessions/{listed(full)['id']}"
    assert full.put(path, json={"name": "Phone", "person": "Anna"}).json() == {"name": "Phone", "person": "Anna"}
    assert full.get("/api/jobs").json()["jobs"][0]["session_name"] == "Anna · Phone"
    assert full.put(path, json={"name": "Old phone"}).json() == {"name": "Old phone", "person": "Anna"}
    assert full.put(path, json={"name": "Phone", "person": " "}).json()["person"] == ""
    assert asked(kid)
    assert len(say(kid, "x" * 100).json()["name"]) == SESSION_NAME_MAX


def test_open_pages_show_the_new_name(app):
    full, kid = sign_in(app, MAIN), sign_in(app, SECOND)
    add(kid, 1)

    def act(manager):
        say(kid, "Anna")
        for queue in manager._subscribers:
            queue.put_nowait(STREAM_ENDS)

    sent, _ = read_stream(app, full, act)
    events = [json.loads(chunk[6:]) for chunk in sent[1:]]
    assert [(e["type"], e["name"]) for e in events] == [("session", "Anna · Unknown browser")]


def test_sessions_from_0_20_are_kept_and_asked(tmp_path):
    kid = sign_in(make_app(tmp_path), SECOND)
    path = tmp_path / "data" / "calavera.db"
    conn = sqlite3.connect(path)
    conn.executescript("ALTER TABLE sessions DROP COLUMN person;")
    conn.close()
    again = sign_in(make_app(tmp_path), MAIN)
    again.cookies.set(COOKIE, kid.cookies.get(COOKIE))
    assert again.get("/api/auth").json()["access"] == "restricted" and asked(again)
    # And going back: 0.20 adds sessions without the column.
    db = Database(path)
    db.insert_session({"id": "a", "token_hash": token_key("t"), "access": "full", "name": "Mac", "created_at": 1, "seen_at": 1})
    assert db.get_session(token_key("t"))["person"] == ""
    db.close()
