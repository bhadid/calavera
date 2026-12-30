"""Signing out of Apple: the app's side (the wrapper's is in wrapper/test_supervisor.py)."""
import httpx
import pytest
from fastapi.testclient import TestClient

import variants
from calavera.config import Config
from calavera.db import Database
from calavera.wrapper import WrapperClient


@pytest.fixture
def http(tmp_path):
    for name in ("data", "staging", "library/Someone"):
        (tmp_path / name).mkdir(parents=True)
    return TestClient(variants.create_app(Config(
        data_dir=tmp_path / "data", staging_dir=tmp_path / "staging", static_dir=tmp_path / "none", wrapper_url="http://127.0.0.1:9",
        supervisor_url="http://127.0.0.1:9", control_token_file=tmp_path / "token", amdl_bin="amdl", ffmpeg_bin="ffmpeg", login=False,
    ), tmp_path / "library"), base_url="http://localhost")


@pytest.fixture
def supervisor(monkeypatch):
    """What the supervisor answers, and the paths it was asked for."""
    state = {"status": 200, "body": {"ok": True}, "asked": []}

    def answer(request):
        state["asked"].append(request.url.path)
        return httpx.Response(state["status"], json=state["body"])

    init = WrapperClient.__init__

    def patched(self, *args):
        init(self, *args)
        self._http = httpx.AsyncClient(transport=httpx.MockTransport(answer))

    monkeypatch.setattr(WrapperClient, "__init__", patched)
    return state


def test_it_asks_the_wrapper(supervisor, http):
    assert http.post("/api/account/logout").json() == {"ok": True}
    assert supervisor["asked"] == ["/logout"]


def test_the_wrappers_reason_is_passed_on(supervisor, http):
    supervisor.update(status=409, body={"error": "A sign-in or sign-out is in progress."})
    r = http.post("/api/account/logout")
    assert (r.status_code, r.json()) == (409, {"error": "A sign-in or sign-out is in progress."})


def test_an_older_wrapper_is_named(supervisor, http):
    supervisor.update(status=404, body={"error": "not found"})
    r = http.post("/api/account/logout")
    assert r.status_code == 409 and "Rebuild its image" in r.json()["error"]


def test_not_while_a_download_runs(supervisor, http, tmp_path):
    db = Database(tmp_path / "data" / "calavera.db")
    db.insert_job({"id": "a", "url": "", "kind": "song", "storefront": "de", "apple_id": "1", "status": "running",
                   "options": {"destination": "device"}, "created_at": 1.0})
    db.close()
    r = http.post("/api/account/logout")
    assert r.status_code == 409 and "download is running" in r.json()["error"]
    assert supervisor["asked"] == []
