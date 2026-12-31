"""Once Apple refuses the session, nothing more is asked of it."""
import asyncio
import time

import pytest

import variants
from calavera import jobs as jobs_module
from calavera.config import Config
from calavera.db import Database

REFUSED = {"ok": False, "problem": "Apple refused a decryption key.", "since": 1.0}
OK = {"ok": True, "problem": None, "since": None}

# Fails the first track's key, then would go on with the next one.
AMDL = """#!/bin/sh
echo 'Failed to run v4: lite-server /key returned 500: {"error":"Invalid CKC error."}'
sleep SECONDS
echo 'next track' > ../next-track
echo 'Completed: 1/2 | Warnings: 0 | Errors: 1'
"""


class Wrapper:
    def __init__(self, auth=OK, phase="running", ready=None):
        self.auth, self.phase = auth, phase
        self.ready = auth["ok"] if ready is None else ready

    async def status(self):
        return {"auth": self.auth, "phase": self.phase, "ready": self.ready}

    async def regions(self):
        return ["de"]


def make(tmp_path, wrapper):
    for name in ("data", "staging", "library"):
        (tmp_path / name).mkdir()
    config = Config(
        data_dir=tmp_path / "data", staging_dir=tmp_path / "staging", static_dir=tmp_path / "none",
        wrapper_url="http://127.0.0.1:9", supervisor_url="http://127.0.0.1:9",
        control_token_file=tmp_path / "token", amdl_bin=str(tmp_path / "amdl"), ffmpeg_bin="ffmpeg", login=False,
    )
    manager = variants.job_manager(config, tmp_path / "library", Database(tmp_path / "data" / "calavera.db"), None)
    manager._wrapper = wrapper
    return manager


def add(manager, job_id, **options):
    manager._db.insert_job({
        "id": job_id, "url": "https://music.apple.com/de/album/1", "kind": "album", "storefront": "de",
        "apple_id": "1", "status": "queued", "options": {"destination": "device", **options}, "created_at": time.time(),
    })


async def work(manager, until, seconds=3.0):
    """Run the queue until `until()` holds; whether it did."""
    task = asyncio.create_task(manager._worker())
    try:
        end = time.monotonic() + seconds
        while not until() and time.monotonic() < end:
            await asyncio.sleep(0.01)
        return until()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.fixture
def ran(monkeypatch):
    monkeypatch.setattr(jobs_module, "REFUSED_POLL_SECONDS", 0.02)
    ran = []

    async def run(self, job):
        ran.append(job["id"])
        self._finish(job["id"], "ready")

    monkeypatch.setattr(jobs_module.JobManager, "_run", run)
    return ran


def test_the_queue_waits_and_goes_on_after_a_sign_in(tmp_path, ran):
    wrapper = Wrapper(REFUSED)
    manager = make(tmp_path, wrapper)
    add(manager, "a" * 12)

    async def scenario():
        assert not await work(manager, lambda: ran, 0.3)
        # Signed in, but wrapper-lite is still starting: a job would fail.
        wrapper.auth, wrapper.phase, wrapper.ready = OK, "starting", False
        assert not await work(manager, lambda: ran, 0.3)
        assert manager._db.get_job("a" * 12)["status"] == "queued"
        wrapper.phase, wrapper.ready = "running", True
        assert await work(manager, lambda: ran)

    asyncio.run(scenario())


def test_after_signing_out_the_queue_no_longer_waits(tmp_path, ran):
    manager = make(tmp_path, Wrapper(OK, phase="no_session", ready=False))
    manager._session_refused = True
    add(manager, "a" * 12)
    assert asyncio.run(work(manager, lambda: ran))


def test_a_job_with_its_files_in_staging_does_not_wait(tmp_path, ran):
    manager = make(tmp_path, Wrapper(REFUSED))
    add(manager, "a" * 12)
    add(manager, "b" * 12, resume=True)
    album = manager.staging_dir("b" * 12) / "music" / "Artist" / "Album"
    album.mkdir(parents=True)
    (album / "1. Song.m4a").touch()
    asyncio.run(work(manager, lambda: len(ran) > 1, 0.3))
    assert ran == ["b" * 12]


def download(tmp_path, auth, seconds):
    manager = make(tmp_path, Wrapper(auth))
    (tmp_path / "amdl").write_text(AMDL.replace("SECONDS", str(seconds)))
    (tmp_path / "amdl").chmod(0o755)
    add(manager, "a" * 12)
    job, job_dir = manager._db.get_job("a" * 12), manager.staging_dir("a" * 12)
    (job_dir / "music").mkdir(parents=True)
    with pytest.raises(jobs_module.JobError) as error:
        asyncio.run(manager._download(job, manager._get_settings(), job_dir, job_dir / "music", None))
    return str(error.value), (job_dir.parent / "next-track").exists()


def test_a_refused_session_stops_the_running_download(tmp_path):
    message, went_on = download(tmp_path, REFUSED, 20)
    assert message.startswith("The download was stopped.") and "sign in again on Account" in message
    assert not went_on


def test_another_key_failure_does_not_stop_it(tmp_path):
    message, went_on = download(tmp_path, OK, 0.3)
    assert message.startswith("1 of 2 tracks downloaded")
    assert went_on
