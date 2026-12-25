"""The download queue with the music library as a destination.

`LibraryJobs` extends the core `JobManager` (calavera/jobs.py): a job that
is not for the device ends by importing into the library:

    plan  ->  download (amdl)  ->  verify  ->  convert to FLAC  ->  import

After an import, the media server (if one is set up and `scan_after_import`
is on) is asked to scan the library; that runs on its own and never holds up
the queue or fails a job (see media.py).

Job statuses, besides the core ones
    done         what the job set out to get is in the library
    skipped      the library already had it; nothing was changed

Job options, besides the core ones
    merge      add tracks to an album folder that already exists
    resume     skip the download and continue with the files in staging

Staging: a job's folder is deleted when the job ends `done`, and kept
otherwise so the files can be inspected or imported after all, until the
job is retried or removed. The files of `failed`, `interrupted` and
`skipped` jobs are deleted `keep_files_days` after they finished (see
`stale_files`). Before a download, the free space in the library is checked
too (see space.py).
"""
from __future__ import annotations

import asyncio
import shutil
import time
from pathlib import Path
from typing import Any, Callable

from calavera import space
from calavera.catalog import Catalog
from calavera.config import Config
from calavera.db import Database
from calavera.jobs import ACTIVE, Finished, JobError, JobManager, _plural, for_device
from calavera.plan import Plan
from calavera.wrapper import WrapperClient

from . import folders
from .config import LibraryConfig
from .media import MediaServer
from .settings import LibrarySettings

def kept_note(finished: int) -> str:
    """The end of a failed download's message: what can still be kept."""
    if not finished:
        return " Nothing was imported, and no track finished downloading."
    which = "the track that finished" if finished == 1 else f"the {finished} tracks that finished"
    return f" Nothing was imported; {which} can be kept."


# Finished jobs whose staging files are kept for a while (see stale_files);
# `ready` has rules of its own.
KEEPS_FILES = ("failed", "interrupted", "skipped")


def stale_files(jobs: list[dict[str, Any]], now: float, days: int) -> list[str]:
    """Finished jobs whose kept staging files are due for deletion: those of
    KEEPS_FILES that finished `days` ago or longer."""
    return [
        j["id"] for j in jobs
        if j["status"] in KEEPS_FILES and j.get("finished_at") and now - j["finished_at"] >= days * 86400
    ]


class LibraryJobs(JobManager):
    destinations = ("library", "device")
    keeps_files = True

    def __init__(
        self,
        config: Config,
        library: LibraryConfig,
        db: Database,
        catalog: Catalog,
        wrapper: WrapperClient,
        get_settings: Callable[[], LibrarySettings],
        media: MediaServer | None = None,
    ) -> None:
        super().__init__(config, db, catalog, wrapper, get_settings)
        self._library = library.library_dir
        self._get_settings: Callable[[], LibrarySettings] = get_settings
        self._media = media

    # -- staging -----------------------------------------------------------------
    def sweep(self, now: float | None = None) -> None:
        """Also delete the files of finished jobs kept long enough."""
        days = self._get_settings().keep_files_days
        for job_id in stale_files(self._db.list_jobs(list(KEEPS_FILES)), now or time.time(), days):
            if self.staging_dir(job_id).exists():
                shutil.rmtree(self.staging_dir(job_id), ignore_errors=True)
                job = self._db.get_job(job_id)
                again = (
                    " Add missing tracks downloads what the album folder lacks."
                    if job and job["status"] == "skipped" and job["kind"] == "album" else " Retry to download again."
                )
                self._log(job_id, f"The downloaded files were kept {_plural(days, 'day')} and are now removed.{again}")
                self._update(job_id)
        super().sweep(now)

    def kept_files(self) -> tuple[int, int]:
        """Bytes and number of finished jobs, other than `ready` ones, that keep
        files in staging."""
        sizes = [
            space.folder_size(self.staging_dir(j["id"]))
            for j in self._db.list_jobs(list(KEEPS_FILES)) if self.staging_dir(j["id"]).exists()
        ]
        return sum(sizes), len(sizes)

    def discard_kept(self) -> int:
        """Discard the files of every finished job except `ready` ones (those
        are downloads waiting for a device). Returns how many jobs had files."""
        count = 0
        for job in self._db.list_jobs(list(KEEPS_FILES)):
            if self.staging_dir(job["id"]).exists():
                self.discard_files(job["id"])
                count += 1
        return count

    def _log_if_kept(self, job_id: str, line: str) -> None:
        """For lines that may come after the job was removed (a media scan)."""
        if self._db.get_job(job_id):
            self._log(job_id, line)

    async def _failed_download_note(self, job_id: str) -> str:
        if not self._keeps_files(self._db.get_job(job_id)):
            return ""
        return kept_note(await self._keep_finished(job_id))

    async def _keep_finished(self, job_id: str) -> int:
        """After a failed download: remove the tracks it left unfinished
        (staging only; amdl cannot resume them), so that what the job offers
        to keep is only what finished. Returns how many finished."""
        await asyncio.to_thread(self._drop_unfinished, job_id)
        return len(self._staged_tracks(job_id))

    # -- commands ----------------------------------------------------------------
    def import_anyway(self, job_id: str) -> None:
        """Import what a finished job has, or can still get, adding to an
        existing album folder where needed.

        With files in staging (a download that failed part-way, or one that
        found the album folder taken) those files are used and nothing is
        downloaded. Without files, the job runs again in merge mode and
        downloads only the tracks the library lacks.
        """
        job = self._db.get_job(job_id)
        if not job or job["status"] in ACTIVE:
            raise JobError("Only a finished job can be imported.")
        if job["restricted"]:
            raise JobError("This was downloaded with restricted access, so it stays out of the library. Open the album to add it.")
        resume = bool(self._staged_tracks(job_id))
        if not resume:
            self.discard_files(job_id)
        # Also a download for the device: from here on it goes to the library.
        options = {**job["options"], "destination": "library", "merge": True, "resume": resume}
        self._requeue(job_id, options, "Run again to import")

    # -- destination hooks (see JobManager) ----------------------------------------
    async def _check_destination(self, job: dict[str, Any]) -> None:
        if for_device(job):
            return
        problem = await asyncio.to_thread(folders.library_problem, self._library, self._config.staging_dir)
        if problem:
            raise JobError(problem)

    async def _check_room_for_staged(self, job: dict[str, Any], job_dir: Path) -> None:
        if for_device(job):
            return
        staged = await asyncio.to_thread(space.folder_size, job_dir)
        self._check_room(job, staged, "these tracks")

    def _shares_disk(self, job: dict[str, Any]) -> str | None:
        if for_device(job) or not space.same_disk(self._config.staging_dir, self._library):
            return None
        return "the library"

    def _check_room(self, job: dict[str, Any], needed: int, what: str) -> None:
        if for_device(job):
            return
        try:
            free = shutil.disk_usage(self._library).free
        except OSError:
            return  # unreadable: _check_destination reports that
        if free < needed:
            raise JobError(
                f"Not enough space in the library: {what} needs about {space.fmt_bytes(needed)}, "
                f"{space.fmt_bytes(free)} is free."
            )

    async def _existing(self, job: dict[str, Any], album: dict[str, Any]) -> tuple[str | None, set[str] | None]:
        if for_device(job):
            return None, None
        job_id = job["id"]
        existing = await asyncio.to_thread(folders.find_album, self._library, album["artist"], album["name"])
        if existing and not job["options"].get("merge"):
            # A plain album download never touches an album folder that exists.
            self._log(job_id, f"⏭ The library already has '{existing}'. Nothing was downloaded.")
            self._finish(
                job_id, "skipped", progress=1, detail="Already in the library.",
                result=[{"status": "exists", "path": existing, "message": "Already in the library."}],
            )
            raise Finished()

        if existing and album.get("upc"):
            # Adding to a folder that holds another edition would mix the two.
            found = await asyncio.to_thread(folders.folder_barcode, self._library / existing)
            if found and not folders.same_barcode(found, album["upc"]):
                raise JobError(folders.other_edition_message(existing).replace("Nothing was added to it.", "Nothing was downloaded."))
        present = await asyncio.to_thread(folders.track_keys, self._library / existing) if existing else None
        return existing, present

    async def _deliver(
        self, job: dict[str, Any], albums: list[tuple[str, str, Path]], quality: list[tuple[int, int]], plan: Plan | None,
    ) -> None:
        job_id = job["id"]
        job_dir = self.staging_dir(job_id)
        merge = bool(job["options"].get("merge"))
        results = await self._import(job_id, albums, quality, merge, plan)
        statuses = {r["status"] for r in results}
        # Read now, not at the job's start: the switch may have changed meanwhile.
        if "imported" in statuses and self._media and self._get_settings().scan_after_import:
            self._media.request_scan(lambda line: self._log_if_kept(job_id, line))
        if "failed" in statuses:
            failed = next(r for r in results if r["status"] == "failed")
            self._finish(job_id, "failed", result=results, error=failed["message"])
        elif "imported" in statuses:
            shutil.rmtree(job_dir, ignore_errors=True)
            self._finish(job_id, "done", progress=1, result=results, detail=plan.note() if plan else "")
        elif merge:
            # In merge mode "exists" means every one of these tracks is in the
            # library already, so the staged copies have served their purpose.
            shutil.rmtree(job_dir, ignore_errors=True)
            self._finish(job_id, "skipped", progress=1, result=results, detail="Every track is already in the library.")
        else:
            self._finish(
                job_id, "skipped", progress=1, result=results,
                detail="Already in the library. The downloaded files are kept in staging until you add or discard them.",
            )

    async def _import(
        self, job_id: str, albums: list[tuple[str, str, Path]], quality: list[tuple[int, int]],
        merge: bool, plan: Plan | None,
    ) -> list[dict[str, Any]]:
        self._update(job_id, stage="importing", progress=0.95, detail="Copying to the library")
        importer = folders.merge_album if merge else folders.import_album
        results = []
        for artist, album, path in albums:
            self._check_cancel()
            result = self._describe_result(path, quality, plan, len(albums))
            outcome = await asyncio.to_thread(importer, path, self._library, artist, album)
            result.update(status=outcome.status, message=outcome.message, path=outcome.path)
            if outcome.status == "imported":
                result["tracks"] = outcome.added
            results.append(result)
            mark = {"imported": "✔", "exists": "⏭", "failed": "✖"}[outcome.status]
            self._log(job_id, f"{mark} {artist} / {album}: {outcome.message}")
        return results
