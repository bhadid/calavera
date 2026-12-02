"""The kiosk edition: Calavera without the music library keeps nothing and
downloads to the device only. These run in both editions' tests: they build
the app without the library either way."""
import pytest
from fastapi.testclient import TestClient

from calavera import __main__ as kiosk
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
    }.items():
        monkeypatch.setenv(key, str(value))

    async def no_describe(self, job):
        return None  # would ask Apple for the title

    monkeypatch.setattr(JobManager, "_describe", no_describe)
    return tmp_path


def test_the_kiosk_keeps_nothing_even_with_a_data_dir(env):
    client = TestClient(kiosk.kiosk_app(), base_url="http://localhost")
    assert client.put("/api/settings", json={"lyrics": False}).status_code == 200
    assert client.post("/api/jobs", json={"urls": [ALBUM]}).status_code == 201
    assert list((env / "data").iterdir()) == []
    assert client.get("/api/settings").json()["settings"]["lyrics"] is False  # in memory, though
    # A second app (a restart) starts empty.
    again = TestClient(kiosk.kiosk_app(), base_url="http://localhost")
    assert again.get("/api/jobs").json()["jobs"] == []
    assert again.get("/api/settings").json()["settings"]["lyrics"] is True


def test_the_kiosk_says_what_it_is_and_has_no_library(env):
    client = TestClient(kiosk.kiosk_app(), base_url="http://localhost")
    status = client.get("/api/status").json()
    assert status["edition"] == "kiosk" and status["library"] is None
    assert set(status["staging"]) == {"free_bytes", "total_bytes"}
    assert "keep_files_days" not in client.get("/api/settings").json()["settings"]
    for path in ("/api/media-server", "/api/jobs/aaaaaaaaaaaa/import", "/api/staging/discard-kept"):
        method = client.get if path == "/api/media-server" else client.post
        assert method(path).status_code in (404, 405)


def test_downloads_go_to_the_device_and_the_library_is_refused(env):
    client = TestClient(kiosk.kiosk_app(), base_url="http://localhost")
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
        control_token_file=tmp_path / "token", amdl_bin="amdl", ffmpeg_bin="ffmpeg",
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
