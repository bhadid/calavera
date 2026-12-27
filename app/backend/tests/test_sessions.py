"""Sessions: the list on the Account page, ending them, the login limit, and
which session added a job."""
import asyncio
import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from calavera import auth as auth_module
from calavera.auth import Auth, AuthError, device_name
from calavera.config import Config
from calavera.db import Database
from calavera.jobs import RECHECK, STREAM_ENDS, JobManager

import variants

PASSWORD = "from the env"
SONG = "https://music.apple.com/de/song/1440756632"
IPHONE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
          "Version/18.1 Mobile/15E148 Safari/604.1")
MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setitem(auth_module.SCRYPT, "n", 2**4)

    async def no_describe(self, job):
        return None  # would ask Apple for the title

    monkeypatch.setattr(JobManager, "_describe", no_describe)


def make_app(tmp_path, **extra):
    for name in ("data", "staging", "library/Someone"):
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
    return variants.create_app(Config(**{
        "data_dir": tmp_path / "data", "staging_dir": tmp_path / "staging",
        "static_dir": tmp_path / "none", "wrapper_url": "http://127.0.0.1:9", "supervisor_url": "http://127.0.0.1:9",
        "control_token_file": tmp_path / "token", "amdl_bin": "amdl", "ffmpeg_bin": "ffmpeg", "password": PASSWORD, **extra,
    }), tmp_path / "library")


def browser(app, agent=IPHONE):
    http = TestClient(app, base_url="http://localhost", headers={"user-agent": agent})
    assert http.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
    return http


def sessions(http):
    return http.get("/api/auth/sessions").json()["sessions"]


@pytest.mark.parametrize("agent, name", [
    (IPHONE, "Safari on iPhone"), (MAC, "Chrome on Mac"),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36 Edg/131.0", "Edge on Windows"),
    ("Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0", "Firefox on Linux"),
    ("curl/8.5.0", "curl"), ("", "Unknown browser"), ("<script>", "Unknown browser"),
])
def test_device_names(agent, name):
    assert device_name(agent) == name


def test_the_list_shows_every_browser_and_no_secrets(tmp_path):
    app = make_app(tmp_path)
    phone, mac = browser(app), browser(app, MAC)
    assert [(s["name"], s["current"]) for s in sessions(mac)] == [("Chrome on Mac", True), ("Safari on iPhone", False)]
    assert set(sessions(mac)[0]) == {"id", "name", "person", "access", "created_at", "seen_at", "current"}
    token = phone.cookies.get(auth_module.COOKIE)
    text = json.dumps(sessions(phone))
    assert token not in text and auth_module.token_key(token) not in text


def test_ending_one_session_signs_out_that_browser_only(tmp_path):
    app = make_app(tmp_path)
    phone, mac = browser(app), browser(app, MAC)
    other = next(s for s in sessions(mac) if not s["current"])
    assert mac.delete(f"/api/auth/sessions/{other['id']}").status_code == 200
    r = phone.get("/api/jobs")
    assert r.status_code == 401 and r.json()["login"] is True
    assert mac.get("/api/jobs").status_code == 200
    assert mac.delete(f"/api/auth/sessions/{other['id']}").status_code == 404


def test_ending_all_others(tmp_path):
    app = make_app(tmp_path)
    phone, tablet, mac = browser(app), browser(app), browser(app, MAC)
    assert mac.delete("/api/auth/sessions").json() == {"ended": 2}
    assert [http.get("/api/jobs").status_code for http in (phone, tablet, mac)] == [401, 401, 200]


def test_the_session_routes_need_a_session(tmp_path):
    app = make_app(tmp_path)
    http = browser(app)
    mine = sessions(http)[0]["id"]
    stranger = TestClient(app, base_url="http://localhost")
    assert stranger.get("/api/auth/sessions").status_code == 401
    assert stranger.put(f"/api/auth/sessions/{mine}", json={"name": "x"}).status_code == 401
    assert stranger.delete(f"/api/auth/sessions/{mine}").status_code == 401
    assert stranger.delete("/api/auth/sessions").status_code == 401
    assert http.get("/api/jobs").status_code == 200


def test_renaming_also_renames_on_the_jobs(tmp_path):
    http = browser(make_app(tmp_path))
    job = http.post("/api/jobs", json={"urls": [SONG]}).json()["added"][0]
    mine = sessions(http)[0]["id"]
    assert (job["session_id"], job["session_name"]) == (mine, "Safari on iPhone")
    assert http.put(f"/api/auth/sessions/{mine}", json={"name": "  Kitchen\n tablet "}).json() == {"name": "Kitchen tablet", "person": ""}
    assert sessions(http)[0]["name"] == "Kitchen tablet"
    assert http.get("/api/jobs").json()["jobs"][0]["session_name"] == "Kitchen tablet"
    assert http.get("/api/status").json()["session"] == {"id": mine, "name": "Kitchen tablet", "access": "full"}
    assert http.put(f"/api/auth/sessions/{mine}", json={"name": " \t "}).status_code == 422
    assert http.put("/api/auth/sessions/nope", json={"name": "x"}).status_code == 404
    assert len(http.put(f"/api/auth/sessions/{mine}", json={"name": "x" * 100}).json()["name"]) == auth_module.SESSION_NAME_MAX


def test_a_job_keeps_its_device_after_the_session_ended(tmp_path):
    app = make_app(tmp_path)
    phone, mac = browser(app), browser(app, MAC)
    phone.post("/api/jobs", json={"urls": [SONG]})
    mac.delete("/api/auth/sessions")
    job = mac.get("/api/jobs").json()["jobs"][0]
    assert job["session_name"] == "Safari on iPhone" and job["status"] == "queued"
    token = mac.cookies.get(auth_module.COOKIE)
    assert token not in json.dumps(job) and auth_module.token_key(token) not in json.dumps(job)


def test_with_the_login_off_there_are_no_sessions(tmp_path):
    http = TestClient(make_app(tmp_path, login=False, password=""), base_url="http://localhost")
    assert sessions(http) == []
    assert http.get("/api/status").json()["session"] is None
    job = http.post("/api/jobs", json={"urls": [SONG]}).json()["added"][0]
    assert (job["session_id"], job["session_name"]) == ("", "")


def test_a_job_always_states_its_destination(tmp_path):
    http = browser(make_app(tmp_path))
    job = http.post("/api/jobs", json={"urls": [SONG]}).json()["added"][0]
    assert job["options"]["destination"] == ("library" if variants.LIBRARY else "device")


@pytest.mark.library
def test_adding_a_device_download_to_the_library_says_so(tmp_path):
    app = make_app(tmp_path)
    http = browser(app)
    db = Database(tmp_path / "data" / "calavera.db")
    db.insert_job({
        "id": "aaaaaaaaaaaa", "url": SONG, "kind": "song", "storefront": "de", "apple_id": "1", "status": "ready",
        "options": {"destination": "device"}, "created_at": time.time(), "finished_at": time.time(),
    })
    assert http.post("/api/jobs/aaaaaaaaaaaa/import").json()["job"]["options"]["destination"] == "library"
    db.close()


# -- the database ------------------------------------------------------------------
def test_a_database_from_0_18_is_upgraded(tmp_path):
    """Its password stays, its sessions end, its jobs get a destination."""
    path = tmp_path / "data" / "calavera.db"
    db = Database((tmp_path / "data").mkdir() or path)
    auth = Auth(db)
    db.set_kv(auth_module.PASSWORD_KEY, auth._new_password("correct horse"))
    db.set_kv("auth.sessions", {auth_module.token_key("old"): {"created": time.time(), "seen": time.time()}})
    base = {"url": SONG, "kind": "song", "storefront": "de", "apple_id": "1", "status": "done", "created_at": 1}
    db.insert_job({**base, "id": "to-library", "options": {"merge": True}})
    db.insert_job({**base, "id": "to-device", "options": {"destination": "device"}})
    db.close()
    conn = sqlite3.connect(path)
    conn.executescript("DROP TABLE sessions; ALTER TABLE jobs DROP COLUMN session_id; ALTER TABLE jobs DROP COLUMN session_name;")
    conn.close()

    http = TestClient(make_app(tmp_path, password=""), base_url="http://localhost", cookies={auth_module.COOKIE: "old"})
    assert http.get("/api/jobs").status_code == 401
    http.cookies.clear()
    assert http.post("/api/auth/login", json={"password": "correct horse"}).status_code == 200
    jobs = {j["id"]: j for j in http.get("/api/jobs").json()["jobs"]}
    assert jobs["to-library"]["options"] == {"merge": True, "destination": "library"}
    assert jobs["to-device"]["options"] == {"destination": "device"}
    assert jobs["to-device"]["session_name"] == ""
    # Going back to 0.18 finds no session in the old place.
    db = Database(path)
    assert db.get_kv("auth.sessions") is None
    db.close()


def test_an_ended_session_does_not_come_back(tmp_path, monkeypatch):
    """Sessions used and started while others end: none of those returns."""
    monkeypatch.setattr(auth_module, "SEEN_EVERY", 0)  # write on every use
    auth = Auth(Database(tmp_path / "x.db"), env_password=PASSWORD)
    keep = auth.new_session("keep")
    doomed = [auth.new_session(str(n)) for n in range(20)]
    done = threading.Event()

    def use():
        while not done.is_set():
            auth.session_valid(keep)
            for token in doomed:
                auth.session_valid(token)

    with ThreadPoolExecutor(4) as pool:
        users = [pool.submit(use) for _ in range(3)]
        for token in doomed:
            auth.end_session(token)
        done.set()
        [u.result() for u in users]
    assert [s["name"] for s in auth.sessions(keep)] == ["keep"]


def test_only_the_last_used_sessions_are_kept_and_old_ones_expire(tmp_path, monkeypatch):
    monkeypatch.setattr(auth_module, "MAX_SESSIONS", 3)
    db = Database(tmp_path / "x.db")
    auth = Auth(db, env_password=PASSWORD)
    tokens = [auth.new_session(str(n)) for n in range(4)]
    assert not auth.session_valid(tokens[0]) and all(auth.session_valid(t) for t in tokens[1:])
    old = auth.session(tokens[1])["id"]
    db.touch_session(old, time.time() - auth_module.SESSION_SECONDS - 1)
    assert not auth.session_valid(tokens[1])
    assert old not in [s["id"] for s in auth.sessions(None)]


# -- the login limit ---------------------------------------------------------------
def test_a_right_password_does_not_clear_the_failed_attempts(tmp_path):
    auth = Auth(Database(tmp_path / "x.db"), env_password=PASSWORD)
    for _ in range(auth_module.MAX_FAILURES - 1):
        with pytest.raises(AuthError, match="Wrong password"):
            auth.login("nope", "client")
        auth.login(PASSWORD, "client")  # does not count, does not clear
    with pytest.raises(AuthError, match="Wrong password"):
        auth.login("nope", "client")
    with pytest.raises(AuthError) as refused:
        auth.login(PASSWORD, "client")
    assert refused.value.status == 429
    assert auth.login(PASSWORD, "another client")


def test_attempts_at_the_same_time_all_count(tmp_path, monkeypatch):
    auth = Auth(Database(tmp_path / "x.db"), env_password=PASSWORD)
    checked = []

    def slow(password, stored):
        checked.append(password)
        time.sleep(0.1)
        return False

    monkeypatch.setattr(auth, "_password_matches", slow)

    def attempt(_):
        with pytest.raises(AuthError) as e:
            auth.login("nope", "client")
        return e.value.status

    with ThreadPoolExecutor(20) as pool:
        results = list(pool.map(attempt, range(20)))
    assert len(checked) == auth_module.MAX_FAILURES
    assert results.count(429) == 20 - auth_module.MAX_FAILURES


def test_a_login_checked_before_a_password_change_gets_no_session(tmp_path, monkeypatch):
    db = Database(tmp_path / "x.db")
    auth = Auth(db)
    db.set_kv(auth_module.PASSWORD_KEY, auth._new_password("the old one"))
    matches = auth._password_matches

    def change_meanwhile(password, stored):
        found = matches(password, stored)
        monkeypatch.setattr(auth, "_password_matches", matches)
        auth.change_password("the old one", "the new one", None, "someone else")
        return found

    monkeypatch.setattr(auth, "_password_matches", change_meanwhile)
    with pytest.raises(AuthError, match="Wrong password"):
        auth.login("the old one", "client")
    assert db.list_sessions() == []


# -- live updates --------------------------------------------------------------------
def read_stream(app, http, act):
    """Open the event stream as `http`, run `act(manager)` once it is open,
    and return what it sent until it ended."""
    managers, sent = [], []
    subscribe = JobManager.subscribe

    def noted(self, only=None):
        managers.append(self)
        return subscribe(self, only)

    async def run():
        asked = False

        async def receive():
            nonlocal asked
            if asked:
                await asyncio.sleep(3600)
            asked = True
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            if message["type"] == "http.response.start":
                assert message["status"] == 200
            elif message.get("body"):
                sent.append(message["body"].decode())
                if len(sent) == 1:
                    act(managers[0])

        extra = [(b"x-calavera-access", http.headers["x-calavera-access"].encode())] if "x-calavera-access" in http.headers else []
        await app({
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http",
            "path": "/api/events", "raw_path": b"/api/events", "query_string": b"", "client": ("127.0.0.1", 1), "server": ("localhost", 80),
            "headers": [(b"host", b"localhost"), (b"cookie", f"{auth_module.COOKIE}={http.cookies.get(auth_module.COOKIE)}".encode()), *extra],
        }, receive, send)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(JobManager, "subscribe", noted)
        asyncio.run(asyncio.wait_for(run(), 5))
    return sent, managers[0]


def test_an_ended_session_gets_nothing_more(tmp_path):
    app = make_app(tmp_path)
    phone, mac = browser(app), browser(app, MAC)

    def act(manager):
        manager._publish({"type": "removed", "id": "before"})
        phone_id = next(s for s in sessions(mac) if not s["current"])["id"]
        auth = Auth(Database(tmp_path / "data" / "calavera.db"), env_password=PASSWORD)
        auth.end_session_by_id(phone_id)
        manager._publish({"type": "removed", "id": "after"})

    sent, manager = read_stream(app, phone, act)
    assert not any("removed" in chunk for chunk in sent)  # neither was sent when the session ended
    assert not manager._subscribers


def test_ending_a_session_wakes_its_stream(tmp_path):
    app = make_app(tmp_path)
    phone, mac = browser(app), browser(app, MAC)

    def act(manager):
        Auth(Database(tmp_path / "data" / "calavera.db"), env_password=PASSWORD).end_other_sessions(mac.cookies.get(auth_module.COOKIE))
        manager.sessions_ended()

    started = time.monotonic()
    read_stream(app, phone, act)
    assert time.monotonic() - started < 2  # not at the next keep-alive


def test_a_stream_that_falls_behind_ends(tmp_path):
    app = make_app(tmp_path)

    def act(manager):
        for n in range(501):
            manager._publish({"type": "removed", "id": str(n)})

    sent, _ = read_stream(app, browser(app), act)
    assert len(sent) == 1


def test_notes_to_the_stream_are_not_sent(tmp_path):
    app = make_app(tmp_path)

    def act(manager):
        manager.sessions_ended()
        manager.session_renamed("a", "Kitchen")
        for queue in manager._subscribers:
            queue.put_nowait(STREAM_ENDS)

    sent, _ = read_stream(app, browser(app), act)
    assert len(sent) == 2 and json.loads(sent[1][6:]) == {"type": "session", "id": "a", "name": "Kitchen"}
    assert RECHECK["type"] not in "".join(sent)
