"""The library's part of the space check and of staging upkeep: room in the
library, one disk for both, and the files kept from jobs that were not
imported. Helpers are shared with test_space.py."""
import asyncio
import time

import pytest

from calavera import space
from calavera.jobs import JobError
from calavera_library.jobs import stale_files
from calavera_library.settings import LibrarySettings as Settings
from test_space import MINUTE, album_plan, check, free_space, job, manager


def test_the_library_must_have_room_too(tmp_path, monkeypatch):
    jobs, db = manager(tmp_path)
    db.insert_job(job())
    free_space(monkeypatch, staging=5 * space.GB, library=50 * space.MB)
    with pytest.raises(JobError, match="Not enough space in the library: this album needs about"):
        check(jobs, job(), album_plan([4] * 10))


def test_one_disk_for_staging_and_library_needs_both(tmp_path, monkeypatch):
    jobs, db = manager(tmp_path)
    db.insert_job(job())
    plan = album_plan([4] * 10)
    est = space.estimate([4 * MINUTE] * 10, space.Quality(24, 48_000), 3000)
    free_space(monkeypatch, staging=est.staging + est.library // 2, same_disk=True)
    with pytest.raises(JobError, match="on the disk that holds staging and the library"):
        check(jobs, job(), plan)


def test_kept_files_expire_after_their_days():
    now = time.time()
    jobs = [
        {"id": "old-failed", "status": "failed", "finished_at": now - 8 * 86400},
        {"id": "new-failed", "status": "failed", "finished_at": now - 86400},
        {"id": "old-skipped", "status": "skipped", "finished_at": now - 8 * 86400},
        {"id": "old-interrupted", "status": "interrupted", "finished_at": now - 8 * 86400},
        {"id": "old-ready", "status": "ready", "finished_at": now - 8 * 86400},
        {"id": "old-done", "status": "done", "finished_at": now - 8 * 86400},
    ]
    assert stale_files(jobs, now, 7) == ["old-failed", "old-skipped", "old-interrupted"]


def test_the_sweep_removes_expired_files_and_says_so(tmp_path):
    jobs, db = manager(tmp_path)
    db.insert_job(job(status="failed", finished_at=time.time() - 8 * 86400))
    (tmp_path / "staging" / "aaaaaaaaaaaa" / "music").mkdir(parents=True)
    jobs.sweep()
    assert not (tmp_path / "staging" / "aaaaaaaaaaaa").exists()
    assert "kept 7 days and are now removed" in db.get_logs("aaaaaaaaaaaa")[-1]["line"]


def test_discarding_kept_files_spares_downloads_for_a_device(tmp_path):
    jobs, db = manager(tmp_path)
    db.insert_job(job(job_id="aaaaaaaaaaaa", status="failed", finished_at=time.time()))
    db.insert_job(job(job_id="bbbbbbbbbbbb", status="ready", device=True, finished_at=time.time()))
    for name in ("aaaaaaaaaaaa", "bbbbbbbbbbbb"):
        (tmp_path / "staging" / name / "music").mkdir(parents=True)
        (tmp_path / "staging" / name / "music" / "a.flac").write_bytes(b"0" * 100)
    assert jobs.kept_files() == (100, 1)
    assert jobs.discard_kept() == 1
    assert not (tmp_path / "staging" / "aaaaaaaaaaaa").exists()
    assert (tmp_path / "staging" / "bbbbbbbbbbbb").exists()


def test_keep_files_days_has_bounds():
    assert Settings().keep_files_days == 7
    with pytest.raises(ValueError):
        Settings(keep_files_days=0)
    with pytest.raises(ValueError):
        Settings(keep_files_days=31)


def test_a_failed_download_keeps_only_finished_tracks(tmp_path, make_track):
    jobs, db = manager(tmp_path)
    db.insert_job(job(status="running"))
    album = tmp_path / "staging" / "aaaaaaaaaaaa" / "music" / "Artist" / "Album"
    make_track(album / "01. Done.m4a", title="Done")
    cut = make_track(album / "02. Cut.m4a", title="Cut")
    cut.write_bytes(cut.read_bytes()[: len(cut.read_bytes()) // 3])
    assert asyncio.run(jobs._keep_finished("aaaaaaaaaaaa")) == 1
    assert sorted(p.name for p in album.iterdir()) == ["01. Done.m4a"]


@pytest.mark.parametrize("n, note", [
    (0, " Nothing was imported, and no track finished downloading."),
    (1, " Nothing was imported; the track that finished can be kept."),
    (3, " Nothing was imported; the 3 tracks that finished can be kept."),
])
def test_the_message_offers_only_what_finished(n, note):
    from calavera_library.jobs import kept_note
    assert kept_note(n) == note


def test_a_failed_job_keeps_its_files_for_importing(tmp_path):
    jobs, db = manager(tmp_path)
    db.insert_job(job(status="running"))
    (tmp_path / "staging" / "aaaaaaaaaaaa" / "music").mkdir(parents=True)
    jobs._fail("aaaaaaaaaaaa", "it broke")
    assert (tmp_path / "staging" / "aaaaaaaaaaaa" / "music").exists()
