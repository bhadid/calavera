"""The download queue and the pipeline each job runs through.

One job runs at a time:

    plan  ->  download (amdl)  ->  verify  ->  convert to FLAC  ->  deliver

Each stage is a method on `JobManager`; to add a stage, add a method and call
it from `_run`. Delivering means keeping the files for the user's device.
With the music library installed (calavera_library), `LibraryJobs` extends
this class: it overrides the destination hooks below to check, plan for and
import into the library. This module never imports it.

Job statuses
    queued       waiting for its turn
    running      in the pipeline (see `stage`)
    ready        downloaded for the user's device; the files wait in staging
                 until they are fetched, discarded or expire
    failed       something went wrong (see `error`); files may remain in staging
    canceled     stopped by the user
    interrupted  Calavera restarted while the job was running
    done, skipped  only with the library (see calavera_library/jobs.py)

Job options (stored with the job)
    track_ids  list of song ids: download only these songs of the album
    merge      add tracks to an album folder that already exists
    resume     skip the download and continue with the files in staging
    destination  "device": end as `ready`; "library": import (LibraryJobs)
    files      restricted access only: settings that differ for this job
               (settings.FileChoices)

Each job also keeps which session added it (`session_id`, `session_name`;
empty with LOGIN=off, and for jobs from before 0.19.0).

Once Apple refuses the session (see AuthWatch in the supervisor), the running
download stops and the queue waits until someone signs in again: more tries
cannot succeed, and Apple may count them against the account. Jobs that
continue with files in staging do not need Apple and still run.

A job added with restricted access (`restricted`, see access.py) goes to the
device whatever happens: that is checked when it is added and again before
it runs. It waits until every other job had its turn, keeps no files when it
fails, and is canceled if it still waits when its session ends. How many
there may be, and how much of staging they take, is limited (RESTRICTED_*).

What a job downloads is decided in `_plan`: songs Apple does not offer are
left out up front (that is expected, not a failure), and so are tracks the
library already has when merging.

Staging: each job owns `<staging>/<job id>/`. A job that fails, is canceled
or interrupted loses its files at once (LibraryJobs keeps them for importing
after all: `keeps_files`). A `ready` job's files are deleted `keep_ready_hours` after it finished, or with `delete_after_download`
`FETCHED_GRACE` seconds after the browser got all of them (see `expired`).
Before a download, the job's size is estimated and checked against the free
space in staging, and in the destination (see space.py).
"""
from __future__ import annotations

import asyncio
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from . import amdl, audio, space, urls
from .access import FULL
from .auth import label
from .catalog import Catalog, CatalogError
from .config import Config
from .db import Database
from .plan import Plan, make_plan
from .settings import Settings
from .wrapper import WrapperClient

ACTIVE = ("queued", "running")
SWEEP_SECONDS = 120  # how often expired downloads are looked for
REFUSED_POLL_SECONDS = 5  # how often a waiting queue looks for a new sign-in
# A download sent completely is kept this much longer: time to download it
# again if saving failed, or to fetch it on another device.
FETCHED_GRACE = 600
# Not events for the browser, but notes to its stream (routes/jobs.py): check
# the session again, or end, so that the browser opens a new one.
RECHECK = {"type": "recheck"}
STREAM_ENDS = {"type": "ends"}
# Jobs added with restricted access that may wait or run: of one session, and
# of all of them together.
RESTRICTED_JOBS = 10
RESTRICTED_JOBS_ALL = 20
# The part of the staging disk their files may take together. One download on
# its own may take more, or a small disk could not hold a single album.
RESTRICTED_SHARE = 4  # a quarter
_JOB_ID = re.compile(r"^[0-9a-f]{12}$")  # see enqueue


class JobError(Exception):
    """A pipeline failure with a message meant for the user."""


class Canceled(Exception):
    pass


class Finished(Exception):
    """Raised by a stage that has already put the job into its final state."""


def _plural(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _codec(track: Path) -> str:
    return "flac" if track.suffix.lower() == ".flac" else "alac"


def for_device(job: dict[str, Any]) -> bool:
    return job["options"].get("destination") == "device"


def expired(jobs: list[dict[str, Any]], now: float, hours: int, after_download: bool) -> list[tuple[str, str]]:
    """`ready` jobs whose files are due for deletion, with why: "fetched"
    (downloaded, and the grace time is over) or "time" (kept `hours`)."""
    due = []
    for j in jobs:
        if j["status"] != "ready":
            continue
        if after_download and j.get("fetched_at") and now - j["fetched_at"] >= FETCHED_GRACE:
            due.append((j["id"], "fetched"))
        elif j.get("finished_at") and now - j["finished_at"] >= hours * 3600:
            due.append((j["id"], "time"))
    return due


ASK = "Ask whoever runs this server."


def failure_reason(failures: list[str], restricted: bool = False) -> str:
    """What to tell the user about amdl's "Failed to …" lines: the first one,
    and what it means when the wrapper could not get a decryption key.
    `restricted`: for someone who cannot sign in to Apple Music again."""
    if not failures:
        return ""
    reason = failures[0].rstrip(".")
    if len(reason) > 300:
        reason = reason[:300] + "…"
    reason = f"amdl: {reason}."
    if space.out_of_space(failures[0]):
        reason += " The staging folder is full: free up space, then keep the finished tracks or retry."
    elif "/key" in failures[0]:
        reason += (
            " Apple refused the decryption key, which usually means the Apple Music session has expired"
            + (f". {ASK}" if restricted else ": sign in again on Account, then retry.")
        )
    return reason


@dataclass(frozen=True)
class StagedAlbum:
    artist: str  # folder names as amdl wrote them
    album: str
    path: Path


class JobManager:
    # Where a job may deliver its files, the default first; LibraryJobs puts
    # "library" first.
    destinations: tuple[str, ...] = ("device",)
    # Whether a job that failed or was interrupted keeps its files in staging.
    keeps_files = False

    def __init__(
        self,
        config: Config,
        db: Database,
        catalog: Catalog,
        wrapper: WrapperClient,
        get_settings: Callable[[], Settings],
    ) -> None:
        self._config = config
        self._db = db
        self._catalog = catalog
        self._wrapper = wrapper
        self._get_settings = get_settings
        # Each open event stream, with the session whose jobs it is limited
        # to, or None for all.
        self._subscribers: dict[asyncio.Queue, str | None] = {}
        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._sweeper: asyncio.Task | None = None
        # Files of a ready job sent completely one by one, by their index.
        self._sent: dict[str, set[int]] = {}
        self._current: str | None = None
        self._runner: amdl.Runner | None = None
        self._cancel_requested = False
        # Apple refused the session: nothing is asked of it until a sign-in.
        self._session_refused = False
        self._last_publish = 0.0

    # -- lifecycle -------------------------------------------------------------
    def start(self) -> None:
        for job in self._db.list_jobs(["running"]):
            self._db.update_job(
                job["id"], status="interrupted", stage="", finished_at=time.time(),
                error="Calavera was restarted while this job was running. Retry to run it again.",
            )
            if not self._keeps_files(job):
                shutil.rmtree(self.staging_dir(job["id"]), ignore_errors=True)
        self._task = asyncio.create_task(self._worker(), name="job-worker")
        self._sweeper = asyncio.create_task(self._sweep_forever(), name="job-sweeper")

    async def stop(self) -> None:
        if self._runner:
            self._runner.cancel()
        for task in (self._task, self._sweeper):
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    def sweep(self, now: float | None = None) -> None:
        """Delete the files of `ready` jobs that were kept long enough."""
        settings = self._get_settings()
        hours = settings.keep_ready_hours
        for job_id, why in expired(self._db.list_jobs(["ready"]), now or time.time(), hours, settings.delete_after_download):
            self._sent.pop(job_id, None)
            if self.staging_dir(job_id).exists():
                shutil.rmtree(self.staging_dir(job_id), ignore_errors=True)
                self._log(job_id, (
                    "The files were downloaded and are now removed from staging." if why == "fetched"
                    else f"The files were kept {_plural(hours, 'hour')} and are now removed."
                ) + " Retry to download again.")
                self._update(job_id)
        self._remove_orphans()

    def _remove_orphans(self) -> None:
        """Delete staging folders of jobs that no longer exist (left behind if
        Calavera stopped while removing one). Only folders named like a job
        id: anything else in the staging folder is not Calavera's."""
        try:
            entries = list(os.scandir(self._config.staging_dir))
        except OSError:
            return
        known = {j["id"] for j in self._db.list_jobs()}
        for entry in entries:
            if entry.is_dir(follow_symlinks=False) and _JOB_ID.match(entry.name) and entry.name not in known:
                shutil.rmtree(entry.path, ignore_errors=True)

    def fetched(self, job_id: str) -> None:
        """The browser got all of a ready job's files."""
        job = self._db.get_job(job_id)
        if not job or job["status"] != "ready" or job.get("fetched_at"):
            return
        if self._get_settings().delete_after_download:
            self._log(job_id, f"Downloaded. The files are removed from staging in {FETCHED_GRACE // 60} minutes.")
        else:
            self._log(job_id, "Downloaded.")
        self._update(job_id, fetched_at=time.time())

    def file_sent(self, job_id: str, index: int, needed: set[int]) -> None:
        """One file of a ready job was sent completely; once every one in
        `needed` (the audio files) was, the job counts as fetched."""
        sent = self._sent.setdefault(job_id, set())
        sent.add(index)
        if needed <= sent:
            self.fetched(job_id)

    async def _sweep_forever(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.sweep)
            except Exception:  # never let a sweep failure end the loop
                pass
            await asyncio.sleep(SWEEP_SECONDS)

    # -- events ----------------------------------------------------------------
    def subscribe(self, only: str | None = None) -> asyncio.Queue:
        """A queue of events. `only`: a session's id, for its jobs alone."""
        queue: asyncio.Queue = asyncio.Queue(maxsize=500)
        self._subscribers[queue] = only
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._subscribers.pop(queue, None)

    def _publish(self, event: dict[str, Any], owner: str | None = None, job_id: str = "") -> None:
        """Send an event to every stream that may have it. `owner`: the
        session it concerns, or `job_id` to look that up; with neither, it
        goes to unlimited streams only (except notes to the stream)."""
        for queue, only in list(self._subscribers.items()):
            if only is not None and event is not RECHECK:
                if owner is None and job_id:
                    owner = self._db.job_session(job_id)
                if owner != only:
                    continue
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # A client that stopped reading: its stream ends, and the
                # browser reconnects and reloads the job list.
                self._subscribers.pop(queue, None)
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(STREAM_ENDS)

    def sessions_ended(self) -> None:
        """After sessions were ended: every event stream checks its own now,
        and what ended restricted sessions still had waiting is canceled."""
        self._publish(RECHECK)
        self.cancel_orphans()

    def cancel_orphans(self) -> None:
        """Cancel waiting jobs whose restricted session ended. One that runs
        already finishes, and its files expire as usual. Called from the
        event loop only, so no job starts running meanwhile."""
        for job_id in self._db.orphaned_jobs():
            self._log(job_id, "Canceled: the browser that added this was signed out.")
            self._update(job_id, status="canceled", finished_at=time.time())

    def session_renamed(self, session_id: str, name: str) -> None:
        """The jobs a session added carry its new name (see db.rename_session)."""
        self._publish({"type": "session", "id": session_id, "name": name}, owner=session_id)

    def _update(self, job_id: str, *, throttle: bool = False, **fields: Any) -> None:
        self._db.update_job(job_id, **fields)
        now = time.monotonic()
        if throttle and now - self._last_publish < 0.3:
            return
        self._last_publish = now
        job = self.get(job_id)
        if job:
            self._publish({"type": "job", "job": job}, owner=job["session_id"])

    def _log(self, job_id: str, line: str) -> None:
        self._db.append_log(job_id, line)
        self._publish({"type": "log", "id": job_id, "line": line, "ts": time.time()}, job_id=job_id)

    # -- queries -----------------------------------------------------------------
    def staging_dir(self, job_id: str) -> Path:
        return self._config.staging_dir / job_id

    def _staged_tracks(self, job_id: str) -> list[Path]:
        music = self.staging_dir(job_id) / "music"
        if not music.is_dir():
            return []
        return sorted(p for p in music.rglob("*") if p.is_file() and p.suffix.lower() in audio.AUDIO_EXTS)

    def _view(self, job: dict[str, Any]) -> dict[str, Any]:
        """A job as the API presents it."""
        job["has_files"] = self.staging_dir(job["id"]).exists()
        # Tracks sitting in staging that could still be imported.
        finished = job["status"] not in ACTIVE
        job["staged_tracks"] = len(self._staged_tracks(job["id"])) if job["has_files"] and finished else 0
        job["files_bytes"] = space.folder_size(self.staging_dir(job["id"])) if job["has_files"] and finished else 0
        return job

    def staged_albums(self, job_id: str) -> list[StagedAlbum]:
        music = self.staging_dir(job_id) / "music"
        if not music.is_dir():
            return []
        return [StagedAlbum(*found) for found in self._collect(music, required=False)]

    def list(self, only: str | None = None) -> list[dict[str, Any]]:
        """Every job, or only those of the session `only`."""
        return [self._view(j) for j in self._db.list_jobs() if only is None or j["session_id"] == only]

    def get(self, job_id: str) -> dict[str, Any] | None:
        job = self._db.get_job(job_id)
        return self._view(job) if job else None

    def logs(self, job_id: str) -> list[dict[str, Any]]:
        return self._db.get_logs(job_id)

    # -- commands ----------------------------------------------------------------
    def enqueue(
        self, raw_url: str, track_ids: list[str] | None = None, destination: str | None = None,
        session: dict[str, Any] | None = None, files: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Add a job. `track_ids` limits an album job to those songs;
        `destination` "device" keeps the files for the browser, "library"
        (with LibraryJobs) imports them; None: the first of `destinations`.
        `session`: the one that asks (Auth.session), None if unknown (then
        there is no login, and access is full). `files`: what a restricted one
        chose for its files (FileChoices.chosen).
        Raises urls.UnsupportedUrl or JobError (duplicate, or a destination
        this edition does not have)."""
        restricted = session is not None and session["access"] != FULL
        destination = destination or ("device" if restricted else self.destinations[0])
        if restricted and destination != "device":
            raise JobError("With restricted access, downloads go to your device.")
        if destination not in self.destinations:
            raise JobError(f"Unknown destination {destination!r}.")
        parsed = urls.parse(raw_url)
        options: dict[str, Any] = {}
        if parsed.kind == "album" and track_ids:
            options["track_ids"] = sorted(set(track_ids))
        # Choosing specific songs is an explicit wish to have them, also when
        # the album folder is already there.
        options["merge"] = parsed.kind == "song" or "track_ids" in options
        options["destination"] = destination
        if restricted:
            if files:
                options["files"] = files
            self._check_restricted_limits(session["id"])
        for job in self._db.list_jobs(ACTIVE):
            # A restricted session learns nothing of other jobs, and its own
            # are in nobody's way.
            if job["session_id"] != session["id"] if restricted else job["restricted"]:
                continue
            same_target = (job["kind"], job["apple_id"]) == (parsed.kind, parsed.apple_id)
            if (
                same_target and job["options"].get("track_ids") == options.get("track_ids")
                and for_device(job) == (destination == "device")
            ):
                raise JobError("That is already in the queue.")
        job = {
            "id": uuid.uuid4().hex[:12],
            "url": parsed.url,
            "kind": parsed.kind,
            "storefront": parsed.storefront,
            "apple_id": parsed.apple_id,
            "status": "queued",
            "options": options,
            "session_id": session["id"] if session else "",
            "session_name": label(session) if session else "",
            "restricted": restricted,
            "created_at": time.time(),
        }
        self._db.insert_job(job)
        stored = self.get(job["id"])
        assert stored is not None
        self._publish({"type": "job", "job": stored}, owner=stored["session_id"])
        asyncio.create_task(self._describe(stored), name=f"describe-{job['id']}")
        self._wake.set()
        return stored

    def _check_restricted_limits(self, session_id: str) -> None:
        waiting = [j["session_id"] for j in self._db.list_jobs(ACTIVE) if j["restricted"]]
        if waiting.count(session_id) >= RESTRICTED_JOBS:
            raise JobError(f"You have {RESTRICTED_JOBS} downloads in the queue already. Add more when some are done.")
        if len(waiting) >= RESTRICTED_JOBS_ALL:
            raise JobError("The queue is full for now. Try again when some downloads are done.")

    async def _describe(self, job: dict[str, Any]) -> None:
        """Fill in title, artist and artwork from the catalogue (best effort)."""
        language = self._get_settings().language
        try:
            if job["kind"] == "album":
                item = await self._catalog.album(job["storefront"], job["apple_id"], language)
            else:
                item = await self._catalog.song(job["storefront"], job["apple_id"], language)
        except CatalogError:
            return
        if self._db.get_job(job["id"]):
            self._update(job["id"], title=item["name"], artist=item["artist"], artists=item["artists"], artwork_url=item["artwork"],
                         artwork_colors=item.get("colors"))

    def cancel(self, job_id: str) -> None:
        job = self._db.get_job(job_id)
        if not job:
            return
        if job["status"] == "queued":
            self._update(job_id, status="canceled", finished_at=time.time())
        elif job["status"] == "running" and self._current == job_id:
            self._cancel_requested = True
            if self._runner:
                self._runner.cancel()

    def _requeue(self, job_id: str, options: dict[str, Any], why: str) -> None:
        # The log of earlier runs stays: it is often the only record of why
        # they failed.
        self._log(job_id, f"── {why}, {time.strftime('%-d %b, %H:%M')}. Earlier runs are above. ──")
        self._update(
            job_id, status="queued", stage="", progress=0, detail="", error="", result=[],
            options=options, started_at=None, finished_at=None, fetched_at=None,
        )
        self._sent.pop(job_id, None)
        self._wake.set()

    def retry(self, job_id: str, session: dict[str, Any] | None = None) -> None:
        """Run a finished job again from the start. `session`: the one that asks."""
        job = self._db.get_job(job_id)
        if not job or job["status"] in ACTIVE:
            raise JobError("Only a finished job can be retried.")
        if session is not None and session["access"] != FULL:
            self._check_restricted_limits(session["id"])
        elif job["restricted"] and not any(s["id"] == job["session_id"] for s in self._db.list_sessions()):
            raise JobError("The browser that added this was signed out. Open the album to download it here.")
        self.discard_files(job_id)
        self._requeue(job_id, {**job["options"], "resume": False}, "Retried")

    def remove(self, job_id: str) -> None:
        job = self._db.get_job(job_id)
        if not job:
            return
        if job["status"] == "running":
            raise JobError("Cancel the job before removing it.")
        self.discard_files(job_id)
        self._db.delete_job(job_id)
        self._publish({"type": "removed", "id": job_id}, owner=job["session_id"])

    def discard_files(self, job_id: str) -> None:
        """Delete a job's staging folder. Never touches the library."""
        if job_id == self._current:
            raise JobError("The job is still running.")
        shutil.rmtree(self.staging_dir(job_id), ignore_errors=True)
        if self._db.get_job(job_id):
            self._update(job_id)

    # -- worker ------------------------------------------------------------------
    async def _worker(self) -> None:
        while True:
            # Also here: sessions can end without this app being told
            # (reset-password).
            self.cancel_orphans()
            queued = self._db.list_jobs(["queued"])
            if not queued:
                self._wake.clear()
                await self._wake.wait()
                continue
            if await self._waits_for_sign_in():
                queued = [j for j in queued if self._has_what_it_needs(j)]
                if not queued:
                    await asyncio.sleep(REFUSED_POLL_SECONDS)
                    continue
            # The oldest one (the list is newest first), those with restricted
            # access after all others.
            job = next((j for j in reversed(queued) if not j["restricted"]), queued[-1])
            self._current, self._cancel_requested = job["id"], False
            try:
                await self._run(job)
            except Finished:
                pass
            except Canceled:
                shutil.rmtree(self.staging_dir(job["id"]), ignore_errors=True)
                self._log(job["id"], "Canceled.")
                self._finish(job["id"], "canceled", error="", detail="")
            except JobError as e:
                self._log(job["id"], f"✖ {e}")
                self._fail(job["id"], str(e))
            except asyncio.CancelledError:
                raise
            except Exception as e:  # a bug: report it instead of killing the worker
                self._log(job["id"], f"✖ Unexpected error: {e!r}")
                self._fail(job["id"], f"Unexpected error: {e}")
            finally:
                self._current, self._runner = None, None

    async def _waits_for_sign_in(self) -> bool:
        """Whether Apple refused the session and nobody signed in since. Asks
        the supervisor and wrapper-lite's status, never Apple."""
        state = await self._wrapper.status()
        if not state["auth"].get("ok", True):
            self._session_refused = True
        elif state["ready"] or state["phase"] == "no_session":
            # Signed in again; or signed out, which the job then reports.
            self._session_refused = False
        # Otherwise wrapper-lite is still starting, or out of reach: as before.
        return self._session_refused

    def _has_what_it_needs(self, job: dict[str, Any]) -> bool:
        """Whether the job continues with files in staging, without Apple."""
        return bool(job["options"].get("resume") and self._staged_tracks(job["id"]))

    async def _stop_if_refused(self, runner: amdl.Runner) -> bool:
        """After a decryption key failed: stop amdl, which would go on with
        the next track, if the reason is that Apple refused the session."""
        if (await self._wrapper.status())["auth"].get("ok", True):
            return False
        runner.cancel()
        return True

    def _keeps_files(self, job: dict[str, Any] | None) -> bool:
        """Whether a job that did not finish keeps its files: to import them
        after all, which one with restricted access never can."""
        return self.keeps_files and not (job and job["restricted"])

    def _fail(self, job_id: str, error: str) -> None:
        if not self._keeps_files(self._db.get_job(job_id)):
            shutil.rmtree(self.staging_dir(job_id), ignore_errors=True)
        self._finish(job_id, "failed", error=error)

    def _finish(self, job_id: str, status: str, **fields: Any) -> None:
        fields.setdefault("stage", "")
        self._update(job_id, status=status, finished_at=time.time(), **fields)

    def _check_cancel(self) -> None:
        if self._cancel_requested:
            raise Canceled()

    async def _run(self, job: dict[str, Any]) -> None:
        job_id = job["id"]
        options = job["options"]
        settings = self._get_settings()
        if job["restricted"]:
            settings = settings.model_copy(update=options.get("files", {}))
        if job["restricted"] and not for_device(job):
            raise JobError("With restricted access, downloads go to your device.")
        self._update(job_id, status="running", stage="preparing", started_at=time.time(), progress=0, error="", detail="")
        job_dir = self.staging_dir(job_id)
        music_dir = job_dir / "music"

        plan: Plan | None = None
        device = for_device(job)
        if options.get("resume") and self._staged_tracks(job_id):
            await self._check_destination(job)
            self._log(job_id, "Continuing with the files already downloaded; nothing is downloaded again.")
            await asyncio.to_thread(self._drop_unfinished, job_id)
            await self._check_room_for_staged(job, job_dir)
        else:
            await self._preflight(job)
            plan = await self._plan(job)
            await self._check_space(job, plan, settings)
            shutil.rmtree(job_dir, ignore_errors=True)
            music_dir.mkdir(parents=True)
            await self._download(job, settings, job_dir, music_dir, plan)

        albums = self._collect(music_dir)
        self._check_cancel()

        self._update(job_id, stage="verifying", progress=0.85, detail="Checking the downloaded tracks")
        try:
            infos = await asyncio.to_thread(
                lambda: [audio.check_finished(t, _codec(t)) for t in self._staged_tracks(job_id)]
            )
        except audio.AudioError as e:
            raise JobError(f"A downloaded track is not usable: {e}") from e
        quality = sorted({(i.bit_depth, i.sample_rate) for i in infos}, reverse=True)

        if settings.flac:
            await self._convert(job_id, [t for t in self._staged_tracks(job_id) if t.suffix.lower() == ".m4a"])
        await asyncio.to_thread(self._make_readable, music_dir)
        self._check_cancel()

        if device:
            results = [self._describe_result(path, quality, plan, len(albums)) for _, _, path in albums]
            for (artist, album, _), r in zip(albums, results):
                self._log(job_id, f"✔ {artist} / {album}: {_plural(r['tracks'], 'track')} ready to download.")
            self._finish(job_id, "ready", progress=1, result=results, detail=plan.note() if plan else "")
            return
        await self._deliver(job, albums, quality, plan)

    # -- destination hooks ------------------------------------------------------
    # The device needs none of these. LibraryJobs (calavera_library/jobs.py)
    # overrides them for jobs going to the library; each one leaves jobs for
    # the device alone.
    async def _check_destination(self, job: dict[str, Any]) -> None:
        """Before downloading, or continuing with staged files: raise
        JobError if the job's destination cannot take it."""

    async def _check_room_for_staged(self, job: dict[str, Any], job_dir: Path) -> None:
        """Before continuing with staged files: raise JobError if they will
        not fit at the destination."""

    def _shares_disk(self, job: dict[str, Any]) -> str | None:
        """What else the job fills on the disk that holds staging, e.g. "the
        library", or None."""
        return None

    def _check_room(self, job: dict[str, Any], needed: int, what: str) -> None:
        """Raise JobError if the destination, on a disk of its own, has not
        `needed` bytes free."""

    async def _existing(self, job: dict[str, Any], album: dict[str, Any]) -> tuple[str | None, set[str] | None]:
        """What the destination has of the album already: its folder, and the
        keys of the tracks in it (see naming.track_key), or None and None.
        May end the job (raises Finished) or fail it (JobError)."""
        return None, None

    async def _deliver(
        self, job: dict[str, Any], albums: list[tuple[str, str, Path]], quality: list[tuple[int, int]], plan: Plan | None,
    ) -> None:
        """Deliver a job that is not for the device, and finish it."""
        raise JobError(f"Unknown destination {job['options'].get('destination')!r}.")

    # -- stages ------------------------------------------------------------------
    async def _preflight(self, job: dict[str, Any]) -> None:
        """Fail before downloading anything if the job cannot succeed."""
        if not await self._wrapper.regions():
            raise JobError(
                f"Downloads do not work right now. {ASK}" if job["restricted"]
                else "Not signed in to Apple Music, or the wrapper is not running. Open Account to sign in."
            )
        await self._check_destination(job)
        self._config.staging_dir.mkdir(parents=True, exist_ok=True)

    async def _estimate(self, job: dict[str, Any], plan: Plan | None, settings: Settings) -> space.Estimate:
        """How much space the download will take (see space.py). Asks the
        catalogue for the quality an album comes in, or for a song's length;
        either answer is remembered from looking the item up before."""
        cap = settings.max_sample_rate
        durations: list[int] = []
        hires, listed = False, None
        try:
            if plan is not None:
                durations = [t.get("duration_ms", 0) for t in plan.wanted]
                hires = any("hi-res-lossless" in t.get("traits", []) for t in plan.wanted)
                listed = await asyncio.wait_for(self._catalog.album_quality(job["storefront"], job["apple_id"]), timeout=15)
            elif job["kind"] == "song":
                song = await asyncio.wait_for(
                    self._catalog.song(job["storefront"], job["apple_id"], settings.language), timeout=15
                )
                durations, hires = [song.get("duration_ms", 0)], "hi-res-lossless" in song.get("traits", [])
        except (CatalogError, asyncio.TimeoutError):
            pass
        return space.estimate(durations, space.assumed_quality(cap, hires or not durations, listed), settings.cover_size)

    async def _check_space(self, job: dict[str, Any], plan: Plan | None, settings: Settings) -> None:
        """Fail before downloading if the job will not fit in staging, or at
        the destination it is going to."""
        estimate = await self._estimate(job, plan, settings)
        what = "this song" if job["kind"] == "song" else (
            "this album" if plan is None or plan.whole_album else f"these {len(plan.wanted)} songs"
            if len(plan.wanted) > 1 else "this song"
        )
        staging = self._config.staging_dir
        shared = self._shares_disk(job)
        needed = estimate.staging + (estimate.library if shared else 0)
        free = shutil.disk_usage(staging).free
        self._log(job["id"], f"About {space.fmt_bytes(needed)} needed in staging" + ("." if job["restricted"] else f", {space.fmt_bytes(free)} free."))
        if job["restricted"]:
            await asyncio.to_thread(self._check_restricted_share, job["id"], needed)
            if free < needed:
                raise JobError(f"Not enough space on the server: {what} needs about {space.fmt_bytes(needed)}. {ASK}")
        if free < needed:
            where = f"on the disk that holds staging and {shared}" if shared else "in the staging folder"
            message = f"Not enough space {where}: {what} needs about {space.fmt_bytes(needed)}, {space.fmt_bytes(free)} is free."
            held, jobs = await asyncio.to_thread(self._held_by_others, job["id"])
            if held:
                message += (
                    f" Downloaded files kept from {_plural(jobs, 'other job')} take {space.fmt_bytes(held)}: discard them"
                    " in the Queue or in Settings, or wait until they are removed automatically."
                )
            raise JobError(message)
        if not shared:
            self._check_room(job, estimate.library, what)

    def _check_restricted_share(self, job_id: str, needed: int) -> None:
        """Refuse a download with restricted access while the files of others
        like it leave too little of their share of staging."""
        held = sum(
            space.folder_size(self.staging_dir(j["id"]))
            for j in self._db.list_jobs() if j["restricted"] and j["id"] != job_id
        )
        if held and held + needed > shutil.disk_usage(self._config.staging_dir).total // RESTRICTED_SHARE:
            raise JobError(
                "Earlier downloads still take up the space there is for this. Save or discard yours in the Queue, "
                "or try again later: they are removed automatically."
            )

    def _held_by_others(self, job_id: str) -> tuple[int, int]:
        """Bytes and number of other jobs that keep files in staging, `ready` ones included."""
        sizes = [
            space.folder_size(self.staging_dir(j["id"]))
            for j in self._db.list_jobs() if j["id"] != job_id and self.staging_dir(j["id"]).exists()
        ]
        return sum(sizes), len(sizes)

    async def _plan(self, job: dict[str, Any]) -> Plan | None:
        """Decide which tracks to download. Returns None when the catalogue
        cannot be asked or the job is a single song; the job then simply
        downloads its link.

        Ends the job right here when there is nothing to download.
        """
        job_id, options = job["id"], job["options"]
        if job["kind"] != "album":
            return None
        try:
            album = await asyncio.wait_for(
                self._catalog.album(job["storefront"], job["apple_id"], self._get_settings().language), timeout=15
            )
        except (CatalogError, asyncio.TimeoutError):
            self._log(job_id, "The catalogue could not be asked which songs are available; downloading the whole album.")
            return None
        if not job["title"]:
            self._update(
                job_id, title=album["name"], artist=album["artist"], artists=album["artists"], artwork_url=album["artwork"],
                artwork_colors=album.get("colors"),
            )

        existing, present = await self._existing(job, album)
        plan = make_plan(album["tracks"], options.get("track_ids"), present)
        for track in plan.unavailable:
            self._log(job_id, f"– Not available on Apple Music: {track['track_number']:02d}. {track['name']}")
        for track in plan.owned:
            self._log(job_id, f"– Already in the library: {track['track_number']:02d}. {track['name']}")
        if plan.wanted:
            self._log(job_id, f"Downloading {_plural(len(plan.wanted), 'song')} of {plan.album_tracks}.")
            return plan
        if plan.owned:
            self._finish(
                job_id, "skipped", progress=1, detail="Every available song is already in the library.",
                result=[{"status": "exists", "path": existing or "", "message": plan.note()}],
            )
            raise Finished()
        raise JobError(
            "None of these songs is available on Apple Music." if options.get("track_ids")
            else "No song of this album is available on Apple Music."
        )

    async def _download(
        self, job: dict[str, Any], settings: Settings, job_dir: Path, music_dir: Path, plan: Plan | None
    ) -> None:
        job_id = job["id"]
        self._update(job_id, stage="downloading", detail="Starting")
        if plan is None or plan.whole_album:
            links = [job["url"]]
        else:
            # amdl takes any number of links in one run; song links make it
            # fetch exactly the chosen tracks into the album's folder.
            links = [f"https://music.apple.com/{job['storefront']}/song/{t['id']}" for t in plan.wanted]
        expected = len(plan.wanted) if plan else 0
        config = amdl.build_config(settings, self._config.wrapper_url, job["storefront"], music_dir)
        runner = self._runner = amdl.Runner(self._config.amdl_bin)
        checks: list[asyncio.Task[bool]] = []  # one for each key that failed

        def on_progress(p: amdl.Progress) -> None:
            if sum("/key" in failure for failure in p.failures) > len(checks):
                checks.append(asyncio.create_task(self._stop_if_refused(runner)))
            if len(links) > 1:
                # One link per song: amdl counts "track 1 of 1" each time, so
                # count the songs it has started instead.
                started = max(p.songs_started, 1)
                within = {"Downloading": p.percent / 200, "Decrypting": 0.5 + p.percent / 200}.get(p.phase, 0.0)
                fraction = min(1.0, (started - 1 + within) / expected)
                detail = f"Song {min(started, expected)} of {expected}"
            else:
                fraction = p.fraction
                detail = f"Track {p.track} of {p.total}" if p.total else "Starting"
            if p.quality:
                detail += f" · {p.quality}"
            # Downloading is 85% of the bar; conversion and import share the rest.
            self._update(job_id, throttle=True, progress=round(fraction * 0.85, 4), detail=detail)

        result = await runner.run(links, job_dir, config, lambda line: self._log(job_id, line), on_progress)
        refused = any(await asyncio.gather(*checks))
        self._check_cancel()
        summary = result.progress.summary
        reason = failure_reason(result.progress.failures, job["restricted"])
        if refused:
            raise JobError(f"The download was stopped. {reason}" + await self._failed_download_note(job_id))
        if summary is None:
            raise JobError(
                f"The downloader stopped without a result (exit code {result.exit_code}). {reason or 'See the log.'}"
                + await self._failed_download_note(job_id)
            )
        if not summary.clean or result.exit_code != 0 or (expected and summary.completed < expected):
            total = max(summary.total, expected)
            raise JobError(
                f"{summary.completed} of {total} tracks downloaded, {total - summary.completed} failed. "
                + (reason or "See the log for the reason.")
                + await self._failed_download_note(job_id)
            )

    async def _failed_download_note(self, job_id: str) -> str:
        """The end of a failed download's message (LibraryJobs: what can still
        be kept). Without kept files, nothing."""
        return ""

    def _drop_unfinished(self, job_id: str) -> None:
        """Remove tracks a download left incomplete: after it failed, and
        before continuing from staged files. Staging only; the library is
        not involved."""
        for track in self._staged_tracks(job_id):
            try:
                audio.check_finished(track, _codec(track))
                audio.check_decodes(self._config.ffmpeg_bin, track)
            except audio.AudioError as e:
                self._log(job_id, f"– Leaving out an unfinished track: {e}")
                track.unlink(missing_ok=True)

    @staticmethod
    def _collect(music_dir: Path, required: bool = True) -> list[tuple[str, str, Path]]:
        """(artist folder, album folder, path) for every album in staging."""
        albums = [
            (artist.name, album.name, album)
            for artist in (sorted(music_dir.iterdir()) if music_dir.is_dir() else []) if artist.is_dir()
            for album in sorted(artist.iterdir())
            if album.is_dir() and any(p.suffix.lower() in audio.AUDIO_EXTS for p in album.iterdir())
        ]
        if not albums and required:
            raise JobError("There are no downloaded tracks to import.")
        return albums

    async def _convert(self, job_id: str, tracks: list[Path]) -> None:
        if not tracks:
            return
        noun = "track" if len(tracks) == 1 else "tracks"
        self._update(job_id, stage="converting", detail=f"Converting {len(tracks)} {noun} to FLAC")
        for n, track in enumerate(tracks, 1):
            self._check_cancel()
            try:
                await asyncio.to_thread(audio.convert_to_flac, self._config.ffmpeg_bin, track)
            except (audio.AudioError, OSError) as e:
                if space.out_of_space(str(e)):
                    if self._db.get_job(job_id)["restricted"]:
                        raise JobError(f"The server ran out of space. {ASK}") from e
                    raise JobError(
                        "The staging folder is full. The tracks that finished downloading are kept: "
                        "free up space, then keep them or retry."
                    ) from e
                raise JobError(f"FLAC conversion failed: {e}") from e
            self._update(
                job_id, throttle=True, progress=round(0.85 + 0.1 * n / len(tracks), 4),
                detail=f"Converted {n} of {len(tracks)} {noun} to FLAC",
            )
        self._log(job_id, f"✔ Converted {len(tracks)} {noun} to FLAC; each one verified against its ALAC source.")

    @staticmethod
    def _make_readable(music_dir: Path) -> None:
        # amdl writes files readable by their owner only; a media server
        # running as another user could not play them.
        for path in music_dir.rglob("*"):
            path.chmod(0o755 if path.is_dir() else 0o644)

    @staticmethod
    def _describe_result(
        path: Path, quality: list[tuple[int, int]], plan: Plan | None, album_count: int
    ) -> dict[str, Any]:
        """What a job got for one album folder in staging."""
        tracks = [p for p in path.iterdir() if p.suffix.lower() in audio.AUDIO_EXTS]
        known = plan is not None and album_count == 1
        return {
            "artist": path.parent.name, "album": path.name, "status": "ready", "message": "", "path": "",
            "tracks": len(tracks),
            "format": "flac" if all(t.suffix.lower() == ".flac" for t in tracks) else "alac",
            "quality": [f"{bits}-bit / {rate / 1000:g} kHz" for bits, rate in quality],
            # For "10 of 16" in the interface: how many tracks the album
            # has and how many Apple does not offer. Known only when the
            # download was planned from the catalogue.
            "album_tracks": plan.album_tracks if known else 0,
            "unavailable": len(plan.unavailable) if known else 0,
        }
