"""Downloads to the user's device: a ready job's file, ZIP and file list."""
import io
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from calavera import responses
from calavera.config import Config

import variants
from calavera.db import Database
from calavera.jobs import FETCHED_GRACE, expired

TRACK = b"fLaC" + bytes(range(256)) * 40


def job(job_id, status="ready", **extra):
    return {
        "id": job_id, "url": "https://music.apple.com/de/album/x/1", "kind": "album", "storefront": "de",
        "apple_id": "1", "status": status, "options": {"destination": "device"}, "created_at": time.time(),
        "finished_at": time.time(), "title": "The Album", **extra,
    }


@pytest.fixture
def setup(tmp_path):
    for name in ("data", "staging", "library"):
        (tmp_path / name).mkdir()
    db = Database(tmp_path / "data" / "calavera.db")
    for j in (job("album"), job("song", kind="song"), job("gone"), job("busy", status="running")):
        db.insert_job(j)
    db.close()
    album = tmp_path / "staging" / "album" / "music" / "The Artist" / "The Album"
    album.mkdir(parents=True)
    (album / "01 First.flac").write_bytes(TRACK)
    (album / "02 Second.flac").write_bytes(TRACK[::-1])
    (album / "cover.jpg").write_bytes(b"jpeg")
    song = tmp_path / "staging" / "song" / "music" / "The Artist" / "Single"
    song.mkdir(parents=True)
    (song / "01 Only Song.flac").write_bytes(TRACK)
    config = Config(
        data_dir=tmp_path / "data", staging_dir=tmp_path / "staging",
        static_dir=tmp_path / "none", wrapper_url="http://127.0.0.1:9", supervisor_url="http://127.0.0.1:9",
        control_token_file=tmp_path / "token", amdl_bin="amdl", ffmpeg_bin="ffmpeg", login=False,
    )
    return TestClient(variants.create_app(config, tmp_path / "library"), base_url="http://localhost")


def test_an_album_comes_as_a_zip(setup):
    r = setup.get("/api/jobs/album/download")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/zip"
    assert "filename*=UTF-8''The%20Artist%20-%20The%20Album.zip" in r.headers["content-disposition"]
    assert int(r.headers["content-length"]) == len(r.content)
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        assert z.namelist() == [
            "The Artist - The Album/01 First.flac", "The Artist - The Album/02 Second.flac",
            "The Artist - The Album/cover.jpg",
        ]
        assert z.read("The Artist - The Album/01 First.flac") == TRACK


def test_a_single_track_comes_as_the_file(setup):
    r = setup.get("/api/jobs/song/download")
    assert r.status_code == 200
    assert r.content == TRACK
    assert r.headers["content-type"] == "audio/flac"
    assert "filename*=UTF-8''The%20Artist%20-%20Only%20Song.flac" in r.headers["content-disposition"]
    part = setup.get("/api/jobs/song/download", headers={"range": "bytes=4-9"})
    assert part.status_code == 206
    assert part.content == TRACK[4:10]


def test_files_one_by_one(setup):
    files = setup.get("/api/jobs/album/files").json()["files"]
    assert [(f["index"], f["name"], f["size"]) for f in files] == [
        (0, "The Artist - The Album/01 First.flac", len(TRACK)),
        (1, "The Artist - The Album/02 Second.flac", len(TRACK)),
        (2, "The Artist - The Album/cover.jpg", 4),
    ]
    r = setup.get("/api/jobs/album/files/1")
    assert r.content == TRACK[::-1]
    assert "filename*=UTF-8''02%20Second.flac" in r.headers["content-disposition"]
    resumed = setup.get("/api/jobs/album/files/1", headers={"range": "bytes=100-"})
    assert resumed.status_code == 206 and resumed.content == TRACK[::-1][100:]
    assert setup.get("/api/jobs/album/files/3").status_code == 404
    assert setup.get("/api/jobs/album/files/-1").status_code == 404
    assert setup.get("/api/jobs/album/files/..%2F..%2Fdata").status_code in (404, 422)


def test_what_cannot_be_downloaded(setup):
    assert setup.get("/api/jobs/nope/download").status_code == 404
    assert setup.get("/api/jobs/busy/download").status_code == 409
    gone = setup.get("/api/jobs/gone/download")
    assert gone.status_code == 410
    assert "Retry" in gone.json()["error"]


def test_expired_picks_ready_jobs_kept_too_long():
    now = 1_000_000.0
    jobs = [
        {"id": "old", "status": "ready", "finished_at": now - 25 * 3600},
        {"id": "edge", "status": "ready", "finished_at": now - 24 * 3600},
        {"id": "fresh", "status": "ready", "finished_at": now - 3600},
        {"id": "done", "status": "done", "finished_at": now - 100 * 3600},
        {"id": "unfinished", "status": "ready", "finished_at": None},
        {"id": "fetched", "status": "ready", "finished_at": now - 3600, "fetched_at": now - FETCHED_GRACE},
        {"id": "just-fetched", "status": "ready", "finished_at": now - 3600, "fetched_at": now - 60},
    ]
    assert expired(jobs, now, 24, True) == [("old", "time"), ("edge", "time"), ("fetched", "fetched")]
    assert expired(jobs, now, 24, False) == [("old", "time"), ("edge", "time")]


def fetched_at(client, job_id):
    return client.get(f"/api/jobs/{job_id}").json()["job"]["fetched_at"]


def test_a_complete_download_counts_as_fetched(setup):
    assert fetched_at(setup, "album") is None
    setup.get("/api/jobs/album/download")
    assert fetched_at(setup, "album") is not None


def test_part_of_a_file_does_not_count_but_its_rest_does(setup):
    setup.get("/api/jobs/song/download", headers={"range": "bytes=0-99"})
    assert fetched_at(setup, "song") is None
    setup.get("/api/jobs/song/download", headers={"range": "bytes=100-"})
    assert fetched_at(setup, "song") is not None


def test_single_files_count_once_every_song_was_sent(setup):
    setup.get("/api/jobs/album/files/0")
    setup.get("/api/jobs/album/files/2")  # the cover is not needed
    assert fetched_at(setup, "album") is None
    setup.get("/api/jobs/album/files/1")
    assert fetched_at(setup, "album") is not None


@pytest.mark.parametrize("header,size,whole", [
    (None, 10, True), ("bytes=0-", 10, True), ("bytes=5-", 10, True), ("bytes=0-9", 10, True),
    ("bytes=0-8", 10, False), ("bytes=-5", 10, False), ("bytes=0-1, 5-", 10, True), ("items=0-1", 10, True),
])
def test_reaches_end(header, size, whole):
    assert responses.reaches_end(header, size) is whole


@pytest.fixture
def from_library(tmp_path, monkeypatch):
    """Finished jobs whose album is in the library, and a stand-in for Apple."""
    from calavera.catalog import Catalog

    async def song(self, storefront, song_id, language=""):
        return {"id": song_id, "name": "Second", "artist": "Guest", "track_number": 2}

    monkeypatch.setattr(Catalog, "song", song)
    for name in ("data", "staging"):
        (tmp_path / name).mkdir()
    album = tmp_path / "library" / "The Artist" / "The Album"
    album.mkdir(parents=True)
    (album / "01. First.flac").write_bytes(TRACK)
    (album / "02. Second.flac").write_bytes(TRACK[::-1])
    (album / "cover.jpg").write_bytes(b"jpeg")
    imported = [{"status": "imported", "path": "The Artist/The Album"}]
    db = Database(tmp_path / "data" / "calavera.db")
    db.insert_job(job("album", status="done", options={}, result=imported))
    db.insert_job(job("song", status="skipped", kind="song", options={}, result=[{"status": "exists", "path": "The Artist/The Album"}]))
    db.insert_job(job("moved", status="done", options={}, result=[{"status": "imported", "path": "The Artist/Gone"}]))
    db.insert_job(job("escape", status="done", options={}, result=[{"status": "imported", "path": "../data"}]))
    db.close()
    config = Config(
        data_dir=tmp_path / "data", staging_dir=tmp_path / "staging",
        static_dir=tmp_path / "none", wrapper_url="http://127.0.0.1:9", supervisor_url="http://127.0.0.1:9",
        control_token_file=tmp_path / "token", amdl_bin="amdl", ffmpeg_bin="ffmpeg", login=False,
    )
    return TestClient(variants.create_app(config, tmp_path / "library"), base_url="http://localhost"), tmp_path / "library"


@pytest.mark.library
def test_an_album_in_the_library_comes_from_there(from_library):
    http, lib = from_library
    before = sorted(p.name for p in (lib / "The Artist" / "The Album").iterdir())
    r = http.get("/api/jobs/album/download")
    assert r.status_code == 200 and int(r.headers["content-length"]) == len(r.content)
    assert "filename*=UTF-8''The%20Artist%20-%20The%20Album.zip" in r.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        assert z.namelist() == [
            "The Artist - The Album/01. First.flac", "The Artist - The Album/02. Second.flac", "The Artist - The Album/cover.jpg",
        ]
    assert sorted(p.name for p in (lib / "The Artist" / "The Album").iterdir()) == before


@pytest.mark.library
def test_a_song_in_the_library_comes_as_its_file(from_library):
    http, _ = from_library
    r = http.get("/api/jobs/song/download")
    assert r.status_code == 200 and r.content == TRACK[::-1]
    assert "filename*=UTF-8''Guest%20-%20Second.flac" in r.headers["content-disposition"]


@pytest.mark.library
def test_a_folder_gone_from_the_library_or_outside_it_is_not_sent(from_library):
    http, _ = from_library
    assert http.get("/api/jobs/moved/download").status_code == 410
    assert http.get("/api/jobs/escape/download").status_code == 410
