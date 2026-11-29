"""Space estimates, the check before a download, and expiring kept files."""
import asyncio
import os
import time
from collections import namedtuple

import pytest

from calavera import space
from calavera.catalog import CatalogError
from calavera.config import Config
from calavera.db import Database
from calavera.jobs import JobError, JobManager, failure_reason, stale_files
from calavera.plan import Plan
from calavera.settings import Settings

MINUTE = 60_000
Usage = namedtuple("Usage", "total used free")


# -- estimates -------------------------------------------------------------------
def test_higher_rates_compress_better():
    assert space.factor(44_100) > space.factor(96_000) > space.factor(192_000)


def test_a_cd_quality_hour_is_about_half_a_gigabyte():
    hour = space.estimate([60 * MINUTE] * 1, space.Quality(16, 44_100), 1400)
    assert 0.5 * space.GB < hour.library < 0.6 * space.GB


def test_staging_needs_the_tracks_one_track_more_and_a_margin():
    est = space.estimate([3 * MINUTE, 5 * MINUTE], space.Quality(24, 96_000), 3000)
    small, large = (space.track_bytes(m * MINUTE, space.Quality(24, 96_000), 3000) for m in (3, 5))
    assert est.library == small + large
    assert est.staging == small + large + large + space.MARGIN
    assert est.tracks == 2


def test_bigger_covers_take_more_room():
    q = space.Quality(16, 44_100)
    assert space.track_bytes(MINUTE, q, 5000) > space.track_bytes(MINUTE, q, 3000) > space.track_bytes(MINUTE, q, 1400)


def test_an_unknown_length_counts_as_an_hour():
    q = space.Quality(24, 96_000)
    assert space.estimate([], q, 3000) == space.estimate([60 * MINUTE], q, 3000)
    assert space.estimate([0], q, 3000) == space.estimate([60 * MINUTE], q, 3000)


def test_quality_follows_the_cap():
    assert space.assumed_quality(96_000, hires=True) == space.Quality(24, 96_000)
    assert space.assumed_quality(192_000, hires=True) == space.Quality(24, 192_000)
    assert space.assumed_quality(192_000, hires=False) == space.Quality(24, 48_000)
    assert space.assumed_quality(44_100, hires=False) == space.Quality(24, 44_100)


def test_a_listed_quality_wins_over_the_traits():
    listed = {"bit_depth": 16, "sample_rate_min": 44_100, "sample_rate_max": 44_100}
    assert space.assumed_quality(96_000, hires=True, listed=listed) == space.Quality(16, 44_100)
    hires = {"bit_depth": 24, "sample_rate_min": 88_200, "sample_rate_max": 192_000}
    assert space.assumed_quality(96_000, hires=True, listed=hires) == space.Quality(24, 96_000)


@pytest.mark.parametrize("n, text", [(512, "512 B"), (640 * space.MB, "640 MB"), (int(1.6 * space.GB), "1.6 GB")])
def test_sizes_read_like_the_interface(n, text):
    assert space.fmt_bytes(n) == text


def test_a_full_disk_is_recognised():
    assert space.out_of_space("write /staging/x.m4a: no space left on device")
    assert space.out_of_space("[Errno 28] No space left on device: 'a.flac'")
    assert not space.out_of_space("connection refused")


def test_folder_size_counts_files_below(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "x").write_bytes(b"1" * 10)
    (tmp_path / "y").write_bytes(b"1" * 5)
    assert space.folder_size(tmp_path) == 15
    assert space.folder_size(tmp_path / "missing") == 0


def test_amdl_running_out_of_space_says_so():
    reason = failure_reason(["Failed to rip track: write /staging/x/music/a.m4a: no space left on device"])
    assert "The staging folder is full" in reason


# -- the check before a download ---------------------------------------------------
class FakeCatalog:
    def __init__(self, quality=None, song=None):
        self.quality, self._song = quality, song

    async def album_quality(self, storefront, album_id):
        return self.quality

    async def song(self, storefront, song_id, language=""):
        if self._song is None:
            raise CatalogError("offline")
        return self._song


def manager(tmp_path, catalog=None):
    for name in ("data", "staging", "library"):
        (tmp_path / name).mkdir(exist_ok=True)
    config = Config(
        data_dir=tmp_path / "data", staging_dir=tmp_path / "staging", library_dir=tmp_path / "library",
        static_dir=tmp_path / "none", wrapper_url="http://127.0.0.1:9", supervisor_url="http://127.0.0.1:9",
        control_token_file=tmp_path / "token", amdl_bin="amdl", ffmpeg_bin="ffmpeg",
    )
    db = Database(tmp_path / "data" / "calavera.db")
    return JobManager(config, db, catalog or FakeCatalog(), None, Settings), db


def job(kind="album", device=False, job_id="aaaaaaaaaaaa", status="queued", finished_at=None):
    return {
        "id": job_id, "url": "https://music.apple.com/de/album/x/1", "kind": kind, "storefront": "de",
        "apple_id": "1", "status": status, "options": {"destination": "device"} if device else {},
        "created_at": time.time(), "finished_at": finished_at,
    }


def album_plan(minutes):
    tracks = [{"id": str(i), "duration_ms": m * MINUTE, "traits": ["lossless"]} for i, m in enumerate(minutes)]
    return Plan(wanted=tracks, album_tracks=len(tracks))


def free_space(monkeypatch, staging, library=None, same_disk=False):
    def usage(path):
        return Usage(0, 0, staging if "staging" in str(path) else library if library is not None else staging)
    monkeypatch.setattr("calavera.jobs.shutil.disk_usage", usage)
    monkeypatch.setattr("calavera.space.same_disk", lambda a, b: same_disk)


def check(jobs, j, plan):
    asyncio.run(jobs._check_space(j, plan, Settings()))


def test_an_album_that_fits_passes(tmp_path, monkeypatch):
    jobs, db = manager(tmp_path)
    db.insert_job(job())
    free_space(monkeypatch, staging=5 * space.GB, library=100 * space.GB)
    check(jobs, job(), album_plan([4] * 10))
    assert "needed in staging" in db.get_logs("aaaaaaaaaaaa")[-1]["line"]


def test_an_album_too_large_for_staging_is_refused_with_numbers(tmp_path, monkeypatch):
    jobs, db = manager(tmp_path)
    db.insert_job(job())
    free_space(monkeypatch, staging=300 * space.MB, library=100 * space.GB)
    with pytest.raises(JobError, match=r"Not enough space in the staging folder: this album needs about [\d.]+ MB, 300 MB is free\."):
        check(jobs, job(), album_plan([4] * 10))


def test_files_kept_by_other_jobs_are_named(tmp_path, monkeypatch):
    jobs, db = manager(tmp_path)
    db.insert_job(job())
    db.insert_job(job(job_id="bbbbbbbbbbbb", status="failed", finished_at=time.time()))
    kept = tmp_path / "staging" / "bbbbbbbbbbbb" / "music"
    kept.mkdir(parents=True)
    (kept / "01. a.m4a").write_bytes(b"0" * 2048)
    free_space(monkeypatch, staging=100 * space.MB)
    with pytest.raises(JobError, match=r"kept from 1 other job take 2\.0 KB"):
        check(jobs, job(), album_plan([4] * 10))


def test_the_library_must_have_room_too(tmp_path, monkeypatch):
    jobs, db = manager(tmp_path)
    db.insert_job(job())
    free_space(monkeypatch, staging=5 * space.GB, library=50 * space.MB)
    with pytest.raises(JobError, match="Not enough space in the library: this album needs about"):
        check(jobs, job(), album_plan([4] * 10))


def test_a_device_download_ignores_the_library(tmp_path, monkeypatch):
    jobs, db = manager(tmp_path)
    db.insert_job(job(device=True))
    free_space(monkeypatch, staging=5 * space.GB, library=0)
    check(jobs, job(device=True), album_plan([4] * 10))


def test_one_disk_for_staging_and_library_needs_both(tmp_path, monkeypatch):
    jobs, db = manager(tmp_path)
    db.insert_job(job())
    plan = album_plan([4] * 10)
    est = space.estimate([4 * MINUTE] * 10, space.Quality(24, 48_000), 3000)
    free_space(monkeypatch, staging=est.staging + est.library // 2, same_disk=True)
    with pytest.raises(JobError, match="on the disk that holds staging and the library"):
        check(jobs, job(), plan)


def test_a_song_is_measured_by_its_length(tmp_path, monkeypatch):
    jobs, db = manager(tmp_path, FakeCatalog(song={"duration_ms": 3 * MINUTE, "traits": ["lossless"]}))
    db.insert_job(job(kind="song"))
    free_space(monkeypatch, staging=200 * space.MB, library=100 * space.GB)
    check(jobs, job(kind="song"), None)  # a 3-minute song fits in 200 MB


def test_a_song_of_unknown_length_counts_as_an_hour(tmp_path, monkeypatch):
    jobs, db = manager(tmp_path, FakeCatalog(song=None))
    db.insert_job(job(kind="song"))
    free_space(monkeypatch, staging=200 * space.MB, library=100 * space.GB)
    with pytest.raises(JobError, match="this song needs about"):
        check(jobs, job(kind="song"), None)


# -- kept files ---------------------------------------------------------------------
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


def test_only_orphaned_job_folders_are_removed(tmp_path):
    jobs, db = manager(tmp_path)
    db.insert_job(job(status="failed", finished_at=time.time()))
    staging = tmp_path / "staging"
    for name in ("aaaaaaaaaaaa", "cccccccccccc", "my-other-stuff", "0123456789abcdef"):
        (staging / name).mkdir()
    (staging / "dddddddddddd").write_text("a file, not a folder")
    jobs.sweep()
    assert sorted(os.listdir(staging)) == ["0123456789abcdef", "aaaaaaaaaaaa", "dddddddddddd", "my-other-stuff"]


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
    from calavera.jobs import kept_note
    assert kept_note(n) == note
