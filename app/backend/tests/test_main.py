"""The entry point: with a library when CALAVERA_LIBRARY_DIR is set, without
one otherwise, and in memory with CALAVERA_IN_MEMORY=1. These build the app
as `python -m calavera` does, so they run in both test runs."""
import ast
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from calavera import __main__ as main
from calavera.config import Config
from calavera.db import Database
from calavera.jobs import JobError, JobManager
from calavera.settings import Settings

ALBUM = "https://music.apple.com/de/album/x/1440756632"


@pytest.fixture
def env(tmp_path, monkeypatch):
    for name in ("data", "staging"):
        (tmp_path / name).mkdir()
    for key, value in {
        "CALAVERA_DATA_DIR": tmp_path / "data", "CALAVERA_STAGING_DIR": tmp_path / "staging",
        "CALAVERA_STATIC_DIR": tmp_path / "none", "CALAVERA_WRAPPER_URL": "http://127.0.0.1:9",
        "CALAVERA_SUPERVISOR_URL": "http://127.0.0.1:9", "CALAVERA_CONTROL_TOKEN_FILE": tmp_path / "token",
        "CALAVERA_LOGIN": "off",
    }.items():
        monkeypatch.setenv(key, str(value))
    for key in ("CALAVERA_LIBRARY_DIR", "CALAVERA_IN_MEMORY"):
        monkeypatch.delenv(key, raising=False)

    async def no_describe(self, job):
        return None  # would ask Apple for the title

    monkeypatch.setattr(JobManager, "_describe", no_describe)
    return tmp_path


def app():
    return TestClient(main.build_app(), base_url="http://localhost")


def test_without_a_library_the_queue_and_settings_are_kept(env):
    client = app()
    assert client.put("/api/settings", json={"lyrics": False}).status_code == 200
    assert client.post("/api/jobs", json={"urls": [ALBUM]}).status_code == 201
    assert (env / "data" / "calavera.db").exists()
    status = client.get("/api/status").json()
    assert status["library"] is None and status["in_memory"] is False
    client.close()
    again = app()  # a restart
    assert len(again.get("/api/jobs").json()["jobs"]) == 1
    assert again.get("/api/settings").json()["settings"]["lyrics"] is False


def test_in_memory_keeps_nothing_even_with_a_data_dir(env, monkeypatch):
    monkeypatch.setenv("CALAVERA_IN_MEMORY", "1")
    client = app()
    assert client.put("/api/settings", json={"lyrics": False}).status_code == 200
    assert client.post("/api/jobs", json={"urls": [ALBUM]}).status_code == 201
    assert list((env / "data").iterdir()) == []
    assert client.get("/api/settings").json()["settings"]["lyrics"] is False  # in memory, though
    # A second app (a restart) starts empty.
    assert client.get("/api/status").json()["in_memory"] is True
    again = app()
    assert again.get("/api/jobs").json()["jobs"] == []
    assert again.get("/api/settings").json()["settings"]["lyrics"] is True


def test_without_a_library_its_settings_and_routes_are_absent(env):
    client = app()
    status = client.get("/api/status").json()
    assert status["library"] is None
    assert set(status["staging"]) == {"free_bytes", "total_bytes"}
    assert "keep_files_days" not in client.get("/api/settings").json()["settings"]
    for path in ("/api/media-server", "/api/jobs/aaaaaaaaaaaa/import", "/api/staging/discard-kept"):
        method = client.get if path == "/api/media-server" else client.post
        assert method(path).status_code in (404, 405)


def test_downloads_go_to_the_device_and_the_library_is_refused(env):
    client = app()
    r = client.post("/api/jobs", json={"urls": [ALBUM], "destination": "library"})
    assert r.status_code == 422 and "no music library" in r.json()["error"]
    r = client.post("/api/jobs", json={"items": [{"url": ALBUM, "destination": "library"}]})
    assert r.status_code == 422
    r = client.post("/api/jobs", json={"urls": [ALBUM]})
    assert r.status_code == 201 and r.json()["added"][0]["options"]["destination"] == "device"


def test_a_failed_job_loses_its_files_at_once(tmp_path):
    (tmp_path / "staging" / "aaaaaaaaaaaa" / "music").mkdir(parents=True)
    config = Config(
        data_dir=None, staging_dir=tmp_path / "staging", static_dir=tmp_path / "none",
        wrapper_url="http://127.0.0.1:9", supervisor_url="http://127.0.0.1:9",
        control_token_file=tmp_path / "token", amdl_bin="amdl", ffmpeg_bin="ffmpeg", login=False,
    )
    db = Database(None)
    db.insert_job({
        "id": "aaaaaaaaaaaa", "url": ALBUM, "kind": "album", "storefront": "de", "apple_id": "1",
        "status": "running", "options": {"destination": "device"}, "created_at": 0,
    })
    jobs = JobManager(config, db, None, None, Settings)
    jobs._fail("aaaaaaaaaaaa", "it broke")
    assert not (tmp_path / "staging" / "aaaaaaaaaaaa").exists()
    assert db.get_job("aaaaaaaaaaaa")["status"] == "failed"
    with pytest.raises(JobError, match="Unknown destination"):
        jobs.enqueue(ALBUM, destination="library")


def test_a_configured_library_that_is_not_there_stops_the_start(env, monkeypatch):
    monkeypatch.setenv("CALAVERA_LIBRARY_DIR", str(env / "nothing-mounted"))
    with pytest.raises(main.LibraryMissing, match="compose.library.yaml"):
        main.build_app()


@pytest.mark.library
def test_a_configured_library_is_used(env, monkeypatch):
    (env / "library" / "Artist").mkdir(parents=True)  # empty would look unmounted
    monkeypatch.setenv("CALAVERA_LIBRARY_DIR", str(env / "library"))
    status = app().get("/api/status").json()
    assert status["library"] is not None and status["library"]["ok"]


def test_only_the_entry_point_imports_the_library():
    core = Path(main.__file__).parent
    for path in core.rglob("*.py"):
        if path.name == "__main__.py":
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            assert not any(n.split(".")[0] == "calavera_library" for n in names), path.name
