"""Restricted access: the second password, what its sessions may do and see,
and what becomes of their jobs."""
import asyncio
import json
import re
import time

import pytest
from fastapi.testclient import TestClient

from calavera import access, api
from calavera import auth as auth_module
from calavera import jobs as jobs_module
from calavera.auth import Auth, AuthError
from calavera.catalog import Catalog
from calavera.config import Config
from calavera.db import Database
from calavera.jobs import JobError, JobManager, failure_reason
from calavera.wrapper import WrapperClient
from calavera.settings import Settings

import variants
from test_sessions import read_stream

MAIN, SECOND = "the main one", "the second one"
SONG = "https://music.apple.com/de/song/144075663"  # + a digit


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setitem(auth_module.SCRYPT, "n", 2**4)

    async def no_describe(self, job):
        return None

    monkeypatch.setattr(JobManager, "_describe", no_describe)


def make_app(tmp_path, **extra):
    for name in ("data", "staging", "library/Someone"):
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
    return variants.create_app(Config(**{
        "data_dir": tmp_path / "data", "staging_dir": tmp_path / "staging",
        "static_dir": tmp_path / "none", "wrapper_url": "http://127.0.0.1:9", "supervisor_url": "http://127.0.0.1:9",
        "control_token_file": tmp_path / "token", "amdl_bin": "amdl", "ffmpeg_bin": "ffmpeg",
        "password": MAIN, "restricted_password": SECOND, **extra,
    }), tmp_path / "library")


def sign_in(app, password):
    http = TestClient(app, base_url="http://localhost")
    assert http.post("/api/auth/login", json={"password": password}).status_code == 200
    return http


@pytest.fixture
def app(tmp_path):
    return make_app(tmp_path)


@pytest.fixture
def full(app):
    return sign_in(app, MAIN)


@pytest.fixture
def kid(app):
    return sign_in(app, SECOND)


@pytest.fixture
def db(tmp_path, app):
    db = Database(tmp_path / "data" / "calavera.db")
    yield db
    db.close()


def add(http, *digits, **body):
    r = http.post("/api/jobs", json={"urls": [SONG + str(d) for d in digits], **body})
    return r.json()["added"]


def routes_of(router):
    """Every route of the app, also of the routers it includes."""
    for route in router.routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from routes_of(inner)
        elif hasattr(route, "endpoint") and hasattr(route, "methods"):
            yield route


# -- routes --------------------------------------------------------------------------
def test_every_route_says_who_may_use_it(app):
    routes = [r for r in routes_of(app.router) if r.path.startswith("/api")]
    assert len(routes) > 30
    assert [r.path for r in routes if access.level_of(r.endpoint) not in (access.PUBLIC, access.RESTRICTED, access.FULL)] == []
    assert {r.path for r in routes if access.level_of(r.endpoint) == access.PUBLIC} == api.PUBLIC_API


def test_what_restricted_access_may_use(app):
    """Spelled out, so that opening one more route is a decision."""
    allowed = {(m, r.path) for r in routes_of(app.router) if access.level_of(r.endpoint) == access.RESTRICTED for m in r.methods}
    assert allowed == {
        ("POST", "/api/auth/logout"), ("PUT", "/api/auth/person"), ("GET", "/api/status"), ("GET", "/api/events"),
        ("GET", "/api/jobs"), ("POST", "/api/jobs"), ("GET", "/api/jobs/{job_id}"), ("DELETE", "/api/jobs/{job_id}"),
        ("POST", "/api/jobs/{job_id}/cancel"), ("POST", "/api/jobs/{job_id}/retry"), ("GET", "/api/jobs/{job_id}/download"),
        ("GET", "/api/jobs/{job_id}/files"), ("DELETE", "/api/jobs/{job_id}/files"), ("GET", "/api/jobs/{job_id}/files/{index}"),
        ("GET", "/api/catalog/search"), ("GET", "/api/catalog/albums/{album_id}"), ("GET", "/api/catalog/albums/{album_id}/other-release"),
        ("GET", "/api/catalog/albums/{album_id}/cover/{file_name}"), ("GET", "/api/catalog/albums/{album_id}/quality"),
        ("GET", "/api/catalog/artists/{artist_id}"), ("GET", "/api/catalog/artists/{artist_id}/groups/{group}"),
        ("GET", "/api/catalog/artists/{artist_id}/others"),
        *((m, "/api/{rest:path}") for m in ("GET", "POST", "PUT", "DELETE")),  # answers 404
    }


def test_every_other_route_refuses_it(app, kid):
    refused = 0
    for route in routes_of(app.router):
        if access.level_of(route.endpoint) != access.FULL:
            continue
        for method in route.methods - {"HEAD"}:
            r = kid.request(method, re.sub(r"\{[^}]+\}", "1", route.path), json={} if method in ("POST", "PUT") else None)
            assert (r.status_code, r.json()) == (403, {"error": access.NEEDS_FULL}), (method, route.path)
            refused += 1
    assert refused >= 12
    assert kid.get("/api/jobs").status_code == 200  # none of it ended the session


def test_a_route_that_was_not_marked_needs_full_access(tmp_path):
    app = make_app(tmp_path)
    app.router.routes[:] = [r for r in app.router.routes if getattr(r, "path", "") != "/api/{rest:path}"]

    @app.get("/api/forgotten")
    async def forgotten():
        return {}

    assert sign_in(app, SECOND).get("/api/forgotten").status_code == 403
    assert sign_in(app, MAIN).get("/api/forgotten").status_code == 200


def test_the_api_explorer_needs_full_access(tmp_path):
    app = make_app(tmp_path, api_docs=True)
    for path in ("/api/docs", "/api/openapi.json"):
        assert sign_in(app, SECOND).get(path).status_code == 403
        assert sign_in(app, MAIN).get(path).status_code == 200


# -- what it sees ----------------------------------------------------------------------
def test_other_jobs_do_not_exist_for_it(app, full, kid):
    other_kid = sign_in(app, SECOND)
    theirs = [add(full, 1)[0]["id"], add(other_kid, 2)[0]["id"]]
    mine = add(kid, 3)[0]["id"]
    assert [j["id"] for j in kid.get("/api/jobs").json()["jobs"]] == [mine]
    for job_id in theirs:
        for method, path in [
            ("GET", ""), ("DELETE", ""), ("POST", "/cancel"), ("POST", "/retry"), ("GET", "/download"),
            ("GET", "/files"), ("DELETE", "/files"), ("GET", "/files/0"),
        ]:
            r = kid.request(method, f"/api/jobs/{job_id}{path}")
            assert (r.status_code, r.json()) == (404, {"error": "No such job."}), (method, path)
    assert len(full.get("/api/jobs").json()["jobs"]) == 3  # full access sees them all
    assert kid.post(f"/api/jobs/{mine}/cancel").json()["job"]["status"] == "canceled"
    assert kid.delete(f"/api/jobs/{mine}").status_code == 200


def test_it_does_not_learn_that_another_queued_the_same(full, kid):
    assert add(full, 1, destination="device") and add(kid, 1)
    assert not add(kid, 1)  # its own is a duplicate
    assert not add(full, 1, destination="device")


def test_live_updates_are_only_about_its_own_jobs(app, full, kid):
    mine, theirs = add(kid, 1)[0], add(full, 2)[0]

    def act(manager):
        manager._log(theirs["id"], "secret")
        manager.cancel(theirs["id"])
        manager.remove(theirs["id"])
        manager.session_renamed(theirs["session_id"], "secret")
        manager._publish({"type": "something new"})  # unlabelled: not for it
        manager._log(mine["id"], "hello")
        manager.cancel(mine["id"])
        manager.remove(mine["id"])
        for queue in manager._subscribers:
            queue.put_nowait(jobs_module.STREAM_ENDS)

    sent, _ = read_stream(app, kid, act)
    events = [json.loads(chunk[6:]) for chunk in sent[1:]]
    assert [e["type"] for e in events] == ["log", "job", "job", "removed"]
    assert "secret" not in "".join(sent) and theirs["id"] not in "".join(sent)


def test_the_status_says_only_whether_it_works(full, kid):
    status = kid.get("/api/status").json()
    assert status["library"] is None
    assert status["staging"] == {"free_bytes": None, "total_bytes": None}
    assert "log_tail" not in status["wrapper"] and status["wrapper"]["regions"] == []
    assert status["session"]["access"] == "restricted"
    assert status["keep"]["hours"] == 24
    whole = full.get("/api/status").json()
    assert set(whole) == set(status) and set(whole["wrapper"]) == set(status["wrapper"])
    assert whole["staging"]["total_bytes"] > 0 and (whole["library"] is not None) == variants.LIBRARY
    assert full.get("/api/account/log").json() == {"lines": []}


def test_search_and_albums_say_nothing_of_the_library(tmp_path, app, full, kid, monkeypatch):
    (tmp_path / "library" / "Someone" / "Album").mkdir()

    def album():
        return {"id": "1", "name": "Album", "artist": "Someone", "artists": [], "artwork": "", "upc": "", "tracks": []}

    async def search(self, storefront, term, language=""):
        return {"albums": [album()], "songs": [], "artists": []}

    async def one(self, storefront, album_id, language=""):
        return album()

    monkeypatch.setattr(Catalog, "search", search)
    monkeypatch.setattr(Catalog, "album", one)
    for path in ("/api/catalog/search?q=album", "/api/catalog/albums/1?sf=de"):
        # Both ways round: neither gets the other's answer from the memory.
        assert ("in_library" in full.get(path).text) == variants.LIBRARY
        seen = kid.get(path)
        assert seen.status_code == 200 and "library" not in seen.text
        assert ("in_library" in full.get(path).text) == variants.LIBRARY


# -- where its downloads go --------------------------------------------------------------
def test_downloads_always_go_to_the_device(kid):
    job = add(kid, 1)[0]
    assert job["options"]["destination"] == "device" and job["restricted"] is True
    assert kid.post("/api/jobs", json={"urls": [SONG + "2"], "destination": "library"}).status_code == 403
    assert kid.post("/api/jobs", json={"items": [{"url": SONG + "2", "destination": "library"}]}).status_code == 403
    assert len(kid.get("/api/jobs").json()["jobs"]) == 1


def manager(tmp_path):
    for name in ("data", "staging", "library"):
        (tmp_path / name).mkdir(exist_ok=True)
    config = Config(
        data_dir=tmp_path / "data", staging_dir=tmp_path / "staging", static_dir=tmp_path / "none", wrapper_url="", supervisor_url="",
        control_token_file=tmp_path / "token", amdl_bin="amdl", ffmpeg_bin="ffmpeg",
    )
    db = Database(tmp_path / "data" / "calavera.db")
    return variants.job_manager(config, tmp_path / "library", db, Catalog()), db


def job(job_id, restricted=True, status="queued", created=1.0, destination="device", session="kid"):
    return {
        "id": job_id, "url": SONG + "1", "kind": "song", "storefront": "de", "apple_id": job_id, "status": status,
        "options": {"destination": destination}, "restricted": restricted, "session_id": session, "session_name": session,
        "created_at": created, "finished_at": time.time() if status not in ("queued", "running") else None,
    }


def test_a_job_that_says_library_anyway_does_not_run(tmp_path):
    jobs, db = manager(tmp_path)
    db.insert_job(job("tampered", destination="library"))
    with pytest.raises(JobError, match="downloads go to your device"):
        asyncio.run(jobs._run(db.get_job("tampered")))


@pytest.mark.library
def test_nobody_imports_its_downloads(full, db):
    db.insert_job(job("ready", status="ready"))
    r = full.post("/api/jobs/ready/import")
    assert r.status_code == 409 and "stays out of the library" in r.json()["error"]
    assert db.get_job("ready")["options"]["destination"] == "device"


def test_a_failed_one_keeps_no_files(tmp_path):
    jobs, db = manager(tmp_path)
    for name, restricted in (("a" * 12, True), ("b" * 12, False)):
        db.insert_job(job(name, restricted=restricted))
        (tmp_path / "staging" / name).mkdir()
        jobs._fail(name, "failed")
        assert (tmp_path / "staging" / name).exists() == (variants.LIBRARY and not restricted)


def test_messages_do_not_send_it_to_pages_it_does_not_have():
    line = "Failed to run v4: lite-server /key returned 500"
    assert "Account" in failure_reason([line]) and "Account" not in failure_reason([line], restricted=True)


# -- what its files are like ---------------------------------------------------------------
CHOSEN = {"flac": False, "max_sample_rate": 192000, "lyrics": False, "cover_size": 1400}


def test_it_sees_what_files_are_like_by_default(full, kid):
    full.put("/api/settings", json={"max_sample_rate": 48000})
    expected = {"flac": True, "max_sample_rate": 48000, "lyrics": True, "cover_size": 3000}
    assert kid.get("/api/status").json()["files"] == full.get("/api/status").json()["files"] == expected


def test_its_choice_of_files_stays_with_the_job(full, kid):
    first = add(kid, 1, files=CHOSEN)[0]
    assert first["options"]["files"] == CHOSEN
    assert add(kid, 2, files={"flac": False, "lyrics": None})[0]["options"]["files"] == {"flac": False}
    assert "files" not in add(kid, 3, files={})[0]["options"]
    kid.post(f"/api/jobs/{first['id']}/cancel")
    assert kid.post(f"/api/jobs/{first['id']}/retry").json()["job"]["options"]["files"] == CHOSEN
    assert full.get("/api/settings").json()["settings"]["flac"] is True


@pytest.mark.parametrize("files", [{"max_sample_rate": 12345}, {"cover_size": 1}, {"flac": "perhaps"}, {"storefront": "de"}])
def test_it_chooses_only_what_is_offered(kid, files):
    assert kid.post("/api/jobs", json={"urls": [SONG + "1"], "files": files}).status_code == 422
    assert kid.get("/api/jobs").json()["jobs"] == []


def test_full_access_has_the_settings_for_that(full):
    assert full.post("/api/jobs", json={"urls": [SONG + "1"], "files": CHOSEN}).status_code == 422
    assert full.get("/api/jobs").json()["jobs"] == []


@pytest.mark.parametrize("restricted", [True, False])
def test_its_choice_is_used_for_its_jobs_only(tmp_path, monkeypatch, restricted):
    jobs, db = manager(tmp_path)
    used = []

    class Stop(Exception):
        pass

    async def nothing(self, *args):
        return None

    async def check_space(self, job, plan, settings):
        used.append(settings)

    async def download(self, job, settings, *args):
        used.append(settings)
        raise Stop

    monkeypatch.setattr(jobs, "_get_settings", lambda: Settings(language="de-DE"))
    monkeypatch.setattr(type(jobs), "_preflight", nothing)
    monkeypatch.setattr(type(jobs), "_plan", nothing)
    monkeypatch.setattr(type(jobs), "_check_space", check_space)
    monkeypatch.setattr(type(jobs), "_download", download)
    entry = job("a" * 12, restricted=restricted)
    entry["options"]["files"] = CHOSEN
    db.insert_job(entry)
    with pytest.raises(Stop):
        asyncio.run(jobs._run(db.get_job("a" * 12)))
    expected = Settings(language="de-DE", **(CHOSEN if restricted else {}))
    assert used == [expected, expected]


# -- when its session ends -----------------------------------------------------------------
@pytest.mark.parametrize("how", ["by full access", "all others", "itself", "a new password", "password removed"])
def test_waiting_downloads_are_canceled_with_the_session(tmp_path, how):
    app = make_app(tmp_path, restricted_password="")
    full = sign_in(app, MAIN)
    assert full.put("/api/auth/restricted", json={"password": SECOND}).status_code == 200
    kid = sign_in(app, SECOND)
    waiting, running, of_full = add(kid, 1)[0], add(kid, 2)[0], add(full, 3)[0]
    db = Database(tmp_path / "data" / "calavera.db")
    db.update_job(running["id"], status="running")
    {
        "by full access": lambda: full.delete(f"/api/auth/sessions/{waiting['session_id']}"),
        "all others": lambda: full.delete("/api/auth/sessions"),
        "itself": lambda: kid.post("/api/auth/logout"),
        "a new password": lambda: full.put("/api/auth/restricted", json={"password": "another one"}),
        "password removed": lambda: full.delete("/api/auth/restricted"),
    }[how]()
    assert kid.get("/api/jobs").status_code == 401
    states = {j["id"]: j["status"] for j in full.get("/api/jobs").json()["jobs"]}
    assert states == {waiting["id"]: "canceled", running["id"]: "running", of_full["id"]: "queued"}
    r = full.post(f"/api/jobs/{waiting['id']}/retry")  # nobody is left to fetch it
    assert r.status_code == 409 and "signed out" in r.json()["error"]
    db.close()


# -- the passwords -----------------------------------------------------------------------
def test_off_until_it_is_set(tmp_path):
    app = make_app(tmp_path, restricted_password="")
    full = sign_in(app, MAIN)
    assert full.get("/api/auth/restricted").json() == {"on": False, "from_env": False, "available": True}
    assert full.post("/api/auth/login", json={"password": SECOND}).status_code == 401
    assert full.put("/api/auth/restricted", json={"password": "short"}).status_code == 422
    r = full.put("/api/auth/restricted", json={"password": MAIN})
    assert r.status_code == 422 and "must differ" in r.json()["error"]
    assert full.put("/api/auth/restricted", json={"password": SECOND}).json()["on"] is True
    assert sign_in(app, SECOND).get("/api/auth").json()["access"] == "restricted"
    assert full.get("/api/auth").json()["access"] == "full"
    assert full.delete("/api/auth/restricted").json()["on"] is False
    assert full.post("/api/auth/login", json={"password": SECOND}).status_code == 401


def test_the_main_password_must_differ_too(tmp_path):
    app = make_app(tmp_path, password="", restricted_password=SECOND)
    auth = Auth(Database(tmp_path / "data" / "calavera.db"), env_restricted=SECOND)
    auth.announce_setup()
    with pytest.raises(AuthError, match="must differ"):
        auth.setup(auth.setup_code, SECOND, "client")
    assert auth.needs_setup()
    auth.setup(auth.setup_code, MAIN, "client")
    full = sign_in(app, MAIN)
    r = full.post("/api/auth/password", json={"current": MAIN, "new": SECOND})
    assert r.status_code == 422 and "must differ" in r.json()["error"]


def test_changing_the_main_password_leaves_restricted_sessions(tmp_path):
    auth = Auth(Database(tmp_path / "x.db"))
    auth.announce_setup()
    mine = auth.setup(auth.setup_code, MAIN, "client")
    auth.set_restricted_password(SECOND)
    other, kid = auth.login(MAIN, "client"), auth.login(SECOND, "client")
    auth.change_password(MAIN, "a new main one", mine, "client")
    assert auth.session_valid(mine) and auth.session_valid(kid) and not auth.session_valid(other)


def test_without_a_main_password_the_second_one_opens_nothing(tmp_path):
    auth = Auth(Database(tmp_path / "x.db"), env_restricted=SECOND)
    with pytest.raises(AuthError) as e:
        auth.login(SECOND, "client")
    assert e.value.status == 409


def test_in_env_it_cannot_be_changed_in_the_ui(full):
    assert full.get("/api/auth/restricted").json()["from_env"] is True
    assert full.put("/api/auth/restricted", json={"password": "another one"}).status_code == 409
    assert full.delete("/api/auth/restricted").status_code == 409


def test_a_change_in_env_ends_its_sessions(tmp_path):
    db = Database(tmp_path / "x.db")

    def start(second):
        auth = Auth(db, env_password=MAIN, env_restricted=second)
        auth.start()
        return auth

    auth = start(SECOND)
    full, kid = auth.login(MAIN, "client"), auth.login(SECOND, "client")
    assert start(SECOND).session_valid(kid)  # a restart alone ends nothing
    auth = start("another one")
    assert auth.session_valid(full) and not auth.session_valid(kid)
    kid = auth.login("another one", "client")
    off = Auth(db, env_password=MAIN)
    assert not off.session_valid(kid) and off.session_valid(full)  # even before start() cleans up
    off.start()
    assert [s["access"] for s in db.list_sessions()] == ["full"]


def test_the_same_password_twice_in_env_is_warned_about(tmp_path, capsys):
    Auth(Database(tmp_path / "x.db"), env_password=MAIN, env_restricted=MAIN).start()
    assert "same as the main password" in capsys.readouterr().err


def test_not_with_the_login_off(tmp_path):
    http = TestClient(make_app(tmp_path, login=False), base_url="http://localhost")
    assert http.get("/api/auth/restricted").json()["available"] is False
    assert http.put("/api/auth/restricted", json={"password": SECOND}).status_code == 409
    assert add(http, 1)[0]["restricted"] is False


def test_a_restricted_token_fits_nothing_in_0_19(tmp_path):
    """0.19 looks a session up by the plain hash and gives it full access."""
    db = Database(tmp_path / "x.db")
    auth = Auth(db, env_password=MAIN, env_restricted=SECOND)
    full, kid = auth.login(MAIN, "client"), auth.login(SECOND, "client")
    assert db.get_session(auth_module.token_key(full)) and not db.get_session(auth_module.token_key(kid))


def test_many_restricted_sessions_do_not_push_out_a_full_one(tmp_path, monkeypatch):
    monkeypatch.setattr(auth_module, "MAX_SESSIONS", 2)
    auth = Auth(Database(tmp_path / "x.db"), env_password=MAIN, env_restricted=SECOND)
    full = auth.login(MAIN, "client")
    for _ in range(5):
        auth.login(SECOND, "client")
    assert auth.session_valid(full) and len(auth.sessions(full)) == 3


def test_its_password_does_not_reset_the_limit(tmp_path):
    auth = Auth(Database(tmp_path / "x.db"), env_password=MAIN, env_restricted=SECOND)
    for _ in range(auth_module.MAX_FAILURES):
        with pytest.raises(AuthError):
            auth.login("a guess", "client")
        if _ < auth_module.MAX_FAILURES - 1:
            auth.login(SECOND, "client")
    with pytest.raises(AuthError) as e:
        auth.login(SECOND, "client")
    assert e.value.status == 429


# -- limits ------------------------------------------------------------------------------
def test_how_many_downloads_may_wait(app, full, kid, monkeypatch):
    monkeypatch.setattr(jobs_module, "RESTRICTED_JOBS", 2)
    monkeypatch.setattr(jobs_module, "RESTRICTED_JOBS_ALL", 3)
    assert len(add(kid, 1, 2, 3)) == 2
    r = kid.post("/api/jobs", json={"urls": [SONG + "4"]})
    assert r.status_code == 422 and "You have 2 downloads" in r.json()["rejected"][0]["error"]
    other = sign_in(app, SECOND)
    assert len(add(other, 1, 2)) == 1
    assert len(add(full, 5, 6, 7, 8)) == 4  # full access is not limited
    # Retrying counts as well.
    first, *_ = kid.get("/api/jobs").json()["jobs"]
    kid.post(f"/api/jobs/{first['id']}/cancel")
    assert len(add(other, 3)) == 1
    assert kid.post(f"/api/jobs/{first['id']}/retry").status_code == 409


def test_its_jobs_run_after_all_others(tmp_path, monkeypatch):
    jobs, db = manager(tmp_path)
    # The queue asks it whether Apple refused the session; out of reach, it did not.
    jobs._wrapper = WrapperClient("http://127.0.0.1:9", "http://127.0.0.1:9", tmp_path / "token")
    db.insert_session({"id": "kid", "token_hash": "x", "access": "restricted", "name": "kid", "created_at": 1, "seen_at": time.time()})
    for job_id, restricted, created in (("kid 1", True, 1), ("kid 2", True, 2), ("full 1", False, 3), ("full 2", False, 4)):
        db.insert_job(job(job_id, restricted, created=created))
    db.insert_job(job("orphan", created=0, session="gone"))
    ran = []

    async def run(self, j):
        ran.append(j["id"])
        self._finish(j["id"], "ready")

    monkeypatch.setattr(JobManager, "_run", run)

    async def work():
        worker = asyncio.create_task(jobs._worker())
        while db.list_jobs(["queued"]):
            await asyncio.sleep(0.01)
        worker.cancel()

    asyncio.run(asyncio.wait_for(work(), 5))
    assert ran == ["full 1", "full 2", "kid 1", "kid 2"]
    assert db.get_job("orphan")["status"] == "canceled"


def test_its_files_take_only_their_share_of_staging(tmp_path, monkeypatch):
    jobs, db = manager(tmp_path)
    usage = type("Usage", (), {"total": 4000, "used": 0, "free": 4000})
    monkeypatch.setattr("calavera.jobs.shutil.disk_usage", lambda path: usage)
    db.insert_job(job("a" * 12))
    jobs._check_restricted_share("a" * 12, 3000)  # alone, a big one is fine
    db.insert_job(job("b" * 12, restricted=False, status="ready"))
    db.insert_job(job("c" * 12, status="ready"))
    for name, size in (("b" * 12, 3000), ("c" * 12, 600)):
        (tmp_path / "staging" / name).mkdir()
        (tmp_path / "staging" / name / "file").write_bytes(b"1" * size)
    jobs._check_restricted_share("a" * 12, 400)  # 600 + 400 of 1000; those of others do not count
    with pytest.raises(JobError, match="Earlier downloads still take up the space"):
        jobs._check_restricted_share("a" * 12, 401)
