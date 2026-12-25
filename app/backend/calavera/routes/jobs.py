"""The queue, downloads to the user's device, and live updates."""
from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from .. import audio, bundle, urls
from ..context import Context
from ..jobs import RECHECK, STREAM_ENDS, JobError, StagedAlbum
from ..naming import folder_name
from ..responses import WhenSent, attachment, audio_type, reaches_end

# An event stream ends after this many seconds and the browser opens a new
# one by itself. A login proxy in front checks the sign-in only when a stream
# opens, so this bounds how long a stream outlives a sign-out.
EVENT_STREAM_SECONDS = 300


class NewJobItem(BaseModel):
    url: str
    # Song ids to download from an album link. Empty or absent: the whole album.
    track_ids: list[str] | None = Field(default=None, max_length=500)
    # "device": keep the files for the browser; "library": add them to the
    # library (only with one). Absent: the library if there is one.
    destination: Literal["library", "device"] | None = None


class NewJobs(BaseModel):
    """Either plain links, or items when specific songs of an album are wanted."""
    urls: list[str] = Field(default_factory=list, max_length=50)
    destination: Literal["library", "device"] | None = None
    items: list[NewJobItem] = Field(default_factory=list, max_length=50)


def routes(ctx: Context) -> APIRouter:
    router = APIRouter()
    jobs, library = ctx.jobs, ctx.library

    @router.get("/api/jobs")
    async def list_jobs():
        return {"jobs": jobs.list()}

    @router.post("/api/jobs")
    async def add_jobs(request: Request, body: NewJobs):
        plain = dict.fromkeys(u.strip() for u in body.urls if u.strip())
        wanted = [NewJobItem(url=u, destination=body.destination) for u in plain] + body.items
        if not wanted:
            raise HTTPException(422, "No links were given.")
        if any(item.destination and item.destination not in jobs.destinations for item in wanted):
            raise HTTPException(422, "This Calavera has no music library: downloads go to your device.")
        session = ctx.session(request)
        added, rejected = [], []
        for item in wanted:
            try:
                added.append(jobs.enqueue(item.url, item.track_ids, item.destination, session))
            except (urls.UnsupportedUrl, JobError) as e:
                rejected.append({"url": item.url, "error": str(e)})
        return JSONResponse({"added": added, "rejected": rejected}, status_code=201 if added else 422)

    def require_job(job_id: str) -> dict:
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(404, "No such job.")
        return job

    @router.get("/api/jobs/{job_id}")
    async def get_job(job_id: str):
        return {"job": require_job(job_id), "log": jobs.logs(job_id)}

    @router.post("/api/jobs/{job_id}/cancel")
    async def cancel_job(job_id: str):
        require_job(job_id)
        jobs.cancel(job_id)
        return {"job": jobs.get(job_id)}

    @router.post("/api/jobs/{job_id}/retry")
    async def retry_job(job_id: str):
        require_job(job_id)
        try:
            jobs.retry(job_id)
        except JobError as e:
            raise HTTPException(409, str(e)) from e
        return {"job": jobs.get(job_id)}

    @router.delete("/api/jobs/{job_id}/files")
    async def discard_job_files(job_id: str):
        require_job(job_id)
        try:
            jobs.discard_files(job_id)
        except JobError as e:
            raise HTTPException(409, str(e)) from e
        return {"job": jobs.get(job_id)}

    # -- downloads to the user's device ------------------------------------------
    def ready_files(job_id: str) -> tuple[dict, list[StagedAlbum], list[bundle.Entry]]:
        job = require_job(job_id)
        if job["status"] != "ready":
            raise HTTPException(409, "This job has nothing to download.")
        albums = jobs.staged_albums(job_id)
        entries = bundle.entries_for((folder_name(f"{a.artist} - {a.album}"), a.path) for a in albums)
        if not entries:
            raise HTTPException(410, "The downloaded files were removed. Retry the job to download them again.")
        return job, albums, entries

    def send_file(request: Request, entry: bundle.Entry, name: str, done) -> Response:
        # FileResponse answers Range requests, so an interrupted file resumes.
        response = FileResponse(entry.path, headers=attachment(name), media_type=audio_type(entry.path.suffix))
        return WhenSent(response, done) if reaches_end(request.headers.get("range"), entry.size) else response

    @router.get("/api/jobs/{job_id}/download")
    async def download_job(job_id: str, request: Request):
        """A job's files: the file itself when there is one track, otherwise
        a ZIP made while it is sent. From staging for a job that is ready,
        from the library for one whose album is there."""
        job = require_job(job_id)
        if job["status"] in ("done", "skipped") and library:
            return await library.download(job)
        job, albums, entries = await asyncio.to_thread(ready_files, job_id)
        tracks = [e for e in entries if e.path.suffix.lower() in audio.AUDIO_EXTS]
        if len(tracks) == 1:
            track = tracks[0]
            title = re.sub(r"^\d+[-. ]*\s*", "", track.path.stem) or track.path.stem
            name = folder_name(f"{track.path.parent.parent.name} - {title}") + track.path.suffix
            return send_file(request, track, name, lambda: jobs.fetched(job_id))
        if len(albums) == 1:
            name = folder_name(f"{albums[0].artist} - {albums[0].album}")
        else:
            name = folder_name(job["title"] or "Calavera")
        return WhenSent(StreamingResponse(
            bundle.zip_stream(entries), media_type="application/zip",
            headers={**attachment(f"{name}.zip"), "Content-Length": str(bundle.zip_size(entries))},
        ), lambda: jobs.fetched(job_id))

    @router.get("/api/jobs/{job_id}/files")
    async def list_job_files(job_id: str):
        """A ready job's files one by one, for when the ZIP will not do."""
        _job, _albums, entries = await asyncio.to_thread(ready_files, job_id)
        return {"files": [{"index": i, "name": e.name, "size": e.size} for i, e in enumerate(entries)]}

    @router.get("/api/jobs/{job_id}/files/{index}")
    async def download_job_file(job_id: str, index: int, request: Request):
        # Files are addressed by their place in the list, never by a path
        # taken from the request.
        _job, _albums, entries = await asyncio.to_thread(ready_files, job_id)
        if not 0 <= index < len(entries):
            raise HTTPException(404, "No such file.")
        entry = entries[index]
        audio_files = {i for i, e in enumerate(entries) if e.path.suffix.lower() in audio.AUDIO_EXTS}
        return send_file(request, entry, entry.path.name, lambda: jobs.file_sent(job_id, index, audio_files))

    @router.delete("/api/jobs/{job_id}")
    async def remove_job(job_id: str):
        require_job(job_id)
        try:
            jobs.remove(job_id)
        except JobError as e:
            raise HTTPException(409, str(e)) from e
        return {"ok": True}

    @router.get("/api/events")
    async def events(request: Request):
        queue = jobs.subscribe()

        async def stream():
            ends = time.monotonic() + EVENT_STREAM_SECONDS
            try:
                yield "retry: 3000\n\n"
                while (left := ends - time.monotonic()) > 0:
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=min(20, left))
                    except asyncio.TimeoutError:
                        event = None
                    # Checked before anything is sent: a session that has
                    # ended gets nothing more.
                    if event is STREAM_ENDS or not ctx.signed_in(request) or await request.is_disconnected():
                        break
                    if event is not RECHECK:
                        yield f"data: {json.dumps(event)}\n\n" if event else ": keep-alive\n\n"
            finally:
                jobs.unsubscribe(queue)

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    return router
