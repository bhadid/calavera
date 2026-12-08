"""Setting up the media server under Settings, or in .env."""
import httpx
import pytest
from fastapi.testclient import TestClient

from calavera import api
from calavera.config import Config
from calavera.db import Database
from calavera_library.config import LibraryConfig
from calavera_library.extension import MEDIA_SERVER_KEY, LibraryExtension

from library.test_media import FakeSubsonic

SETUP = {"url": "http://navidrome:4533/", "user": "calavera", "password": "secret"}


@pytest.fixture
def make(tmp_path):
    for name in ("data", "staging", "library"):
        (tmp_path / name).mkdir(exist_ok=True)
    config = Config(
        data_dir=tmp_path / "data", staging_dir=tmp_path / "staging",
        static_dir=tmp_path / "none", wrapper_url="http://127.0.0.1:9", supervisor_url="http://127.0.0.1:9",
        control_token_file=tmp_path / "token", amdl_bin="amdl", ffmpeg_bin="ffmpeg", login=False,
    )

    def make(fake=None, **env):
        ext = LibraryExtension(LibraryConfig(library_dir=tmp_path / "library", **env))
        ext.media._http = httpx.AsyncClient(transport=httpx.MockTransport(fake or FakeSubsonic()))
        return TestClient(api.create_app(config, library=ext), base_url="http://localhost"), ext

    make.db_path = config.db_path
    return make


def test_working_details_are_saved_and_the_password_never_given_back(make):
    client, ext = make()
    r = client.put("/api/media-server", json=SETUP)
    assert r.status_code == 200
    assert r.json()["configured"] and r.json()["server"] == "Navidrome"
    state = client.get("/api/media-server").json()
    assert state == {"configured": True, "from_env": False, "url": "http://navidrome:4533",
                     "user": "calavera", "last": None}
    assert "secret" not in r.text and ext.media.configured
    # Kept across a restart.
    client2, ext2 = make()
    assert ext2.media.configured and ext2.media.url == "http://navidrome:4533"


def test_details_that_do_not_work_are_not_saved(make):
    client, ext = make(FakeSubsonic(password="other"))
    r = client.put("/api/media-server", json=SETUP)
    assert r.status_code == 422 and "refused the user name or password" in r.json()["error"]
    assert not ext.media.configured
    db = Database(make.db_path)
    assert db.get_kv(MEDIA_SERVER_KEY) is None
    db.close()


@pytest.mark.parametrize("body, message", [
    ({**SETUP, "url": "navidrome:4533"}, "http:// or https://"),
    ({**SETUP, "url": "ftp://navidrome"}, "http:// or https://"),
    ({**SETUP, "user": " "}, "user name"),
    ({**SETUP, "password": ""}, "password"),
])
def test_incomplete_details_are_refused(make, body, message):
    client, _ = make()
    r = client.put("/api/media-server", json=body)
    assert r.status_code == 422 and message in r.json()["error"]


def test_an_empty_password_keeps_the_saved_one(make):
    client, ext = make()
    client.put("/api/media-server", json=SETUP)
    r = client.put("/api/media-server", json={**SETUP, "url": "http://navidrome:4533/x", "password": ""})
    assert r.status_code == 200 and ext.media.url == "http://navidrome:4533/x" and ext.media.password == "secret"


def test_removing_it(make):
    client, ext = make()
    client.put("/api/media-server", json=SETUP)
    assert client.delete("/api/media-server").json()["configured"] is False
    assert not ext.media.configured
    _, ext2 = make()
    assert not ext2.media.configured


def test_set_in_env_it_cannot_be_changed_in_the_ui(make):
    client, ext = make(subsonic_url="http://navidrome:4533", subsonic_user="calavera", subsonic_password="secret")
    assert client.get("/api/media-server").json()["from_env"] is True
    for r in (client.put("/api/media-server", json=SETUP), client.delete("/api/media-server")):
        assert r.status_code == 409 and ".env" in r.json()["error"]
    assert ext.media.url == "http://navidrome:4533"


def test_env_wins_over_details_saved_in_the_ui(make):
    client, _ = make()
    client.put("/api/media-server", json=SETUP)
    _, ext = make(subsonic_url="http://other:4533", subsonic_user="me", subsonic_password="pw")
    assert ext.media.url == "http://other:4533" and ext.media.user == "me"
