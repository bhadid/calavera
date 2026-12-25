"""The music library for the core app: see calavera/extension.py for the
shape the core expects, and __main__.py for how the two are put together."""
from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from calavera import audio, bundle
from calavera.access import FULL, access
from calavera.catalog import Catalog, CatalogError
from calavera.config import Config
from calavera.db import Database
from calavera.jobs import JobError
from calavera.plan import track_file_stem
from calavera.responses import attachment, audio_type
from calavera.wrapper import WrapperClient

from . import folders
from .config import LibraryConfig
from .config import load as load_config
from .jobs import LibraryJobs
from .media import MediaServer, MediaServerError
from .settings import LibrarySettings

# The media server set up in the UI: {"url", "user", "password"}. Subsonic's
# sign-in needs the password itself, so it is stored as it is, like in .env.
MEDIA_SERVER_KEY = "media_server"


class MediaServerSetup(BaseModel):
    url: str = Field(max_length=500)
    user: str = Field(max_length=200)
    password: str = Field(default="", max_length=500)


class LibraryExtension:
    settings_model = LibrarySettings

    def __init__(self, library: LibraryConfig) -> None:
        self._dir = library.library_dir
        self._library = library
        self.media = MediaServer(library.subsonic_url, library.subsonic_user, library.subsonic_password)
        # Set in .env, the media server can't be changed in the UI; any of the
        # three values counts, so that an incomplete .env isn't overruled.
        self.media_from_env = bool(library.subsonic_url or library.subsonic_user or library.subsonic_password)
        self._db: Database | None = None
        self._jobs: LibraryJobs | None = None
        self._staging: Path | None = None
        self._catalog: Catalog | None = None
        self._get_settings: Callable[[], LibrarySettings] | None = None

    @classmethod
    def from_env(cls, library_dir: Path) -> LibraryExtension:
        """The library in `library_dir`, with the media server from the environment."""
        return cls(load_config(library_dir))

    def make_jobs(self, config: Config, db: Database, catalog: Catalog, wrapper: WrapperClient, get_settings) -> LibraryJobs:
        self._staging, self._catalog, self._get_settings = config.staging_dir, catalog, get_settings
        self._db = db
        saved = db.get_kv(MEDIA_SERVER_KEY)
        if saved and not self.media_from_env:
            self.media.configure(saved["url"], saved["user"], saved["password"])
        self._jobs = LibraryJobs(config, self._library, db, catalog, wrapper, get_settings, self.media)
        return self._jobs

    @property
    def jobs(self) -> LibraryJobs:
        assert self._jobs is not None, "make_jobs comes first"
        return self._jobs

    def start(self) -> None:
        self.media.start()

    async def stop(self) -> None:
        await self.media.stop()

    # -- status --------------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        problem = folders.library_problem(self._dir, self._staging)
        try:
            du = shutil.disk_usage(self._dir) if not problem else None
        except OSError:
            du = None
        kept_bytes, kept_jobs = self.jobs.kept_files()
        leftovers = folders.leftovers(self._dir) if not problem else 0
        return {
            "library": {
                "ok": problem is None, "problem": problem,
                "free_bytes": du.free if du else None, "total_bytes": du.total if du else None,
                "leftovers": leftovers,
            },
            "staging": {"kept_bytes": kept_bytes, "kept_jobs": kept_jobs},
        }

    # -- marks on catalogue answers -------------------------------------------------
    def annotate_albums(self, albums: list[dict]) -> None:
        for album in albums:
            album["in_library"] = folders.find_album(self._dir, album["artist"], album["name"])

    def annotate_songs(self, songs: list[dict]) -> None:
        """`in_library`: the album folder, when it has a file of the song's
        name (the same test the album page makes for each track)."""
        present: dict[str, set[str]] = {}
        for song in songs:
            folder = folders.find_album(self._dir, song.get("album_artist") or song["artist"], song["album"])
            if folder and folder not in present:
                present[folder] = folders.track_keys(self._dir / folder)
            owned = folder and folders.stem_key(track_file_stem(song)) in present[folder]
            song["in_library"] = folder if owned else None

    def annotate_album(self, album: dict) -> None:
        album["library_path"] = folders.album_path(self._dir, album["artist"], album["name"])
        folder = album.get("in_library")
        # Whether the folder holds this edition of the album or another one
        # under the same title (explicit and clean, say), by the barcode in
        # its files' tags; None when either side has none.
        album["edition"] = None
        if folder and album.get("upc"):
            found = folders.folder_barcode(self._dir / folder)
            if found:
                album["edition"] = "same" if folders.same_barcode(found, album["upc"]) else "other"
        present = folders.track_keys(self._dir / folder) if folder else set()
        for track in album["tracks"]:
            track["in_library"] = folders.stem_key(track_file_stem(track)) in present

    # -- downloads from the library ----------------------------------------------------
    def _library_folders(self, job: dict) -> list[tuple[str, Path]]:
        """The library folders a finished job put its album in (or found it
        in), as (name for the download, folder). Only folders inside the
        library; ones moved or renamed since are left out."""
        root = self._dir.resolve()
        found = []
        for r in job["result"]:
            if r.get("status") not in ("imported", "exists") or not r.get("path"):
                continue
            folder = (root / r["path"]).resolve()
            if folder.is_relative_to(root) and folder != root and folder.is_dir():
                found.append((folders.folder_name(" - ".join(Path(r["path"]).parts)), folder))
        return found

    async def download(self, job: dict) -> Response:
        """A job whose album is in the library, straight from there: Apple
        and staging are not involved, and the library is only read."""
        assert self._catalog is not None and self._get_settings is not None
        found = await asyncio.to_thread(self._library_folders, job)
        if not found:
            raise HTTPException(410, "The album's folder is no longer in the library.")
        if job["kind"] == "song":
            try:
                song = await self._catalog.song(job["storefront"], job["apple_id"], self._get_settings().language)
            except CatalogError as e:
                raise HTTPException(502, str(e)) from e
            key = folders.stem_key(track_file_stem(song))
            for _name, folder in found:
                for path in sorted(folder.iterdir()):
                    if path.suffix.lower() in audio.AUDIO_EXTS and folders.track_key(path.name) == key:
                        name = folders.folder_name(f"{song['artist']} - {song['name']}") + path.suffix
                        return FileResponse(path, headers=attachment(name), media_type=audio_type(path.suffix))
            raise HTTPException(410, "The song's file is no longer in the library.")
        entries = await asyncio.to_thread(bundle.entries_for, found)
        name = found[0][0] if len(found) == 1 else folders.folder_name(job["title"] or "Calavera")
        return StreamingResponse(
            bundle.zip_stream(entries), media_type="application/zip",
            headers={**attachment(f"{name}.zip"), "Content-Length": str(bundle.zip_size(entries))},
        )

    # -- routes ------------------------------------------------------------------------
    def add_routes(self, app: FastAPI) -> None:
        media = self.media

        def require_job(job_id: str) -> dict:
            job = self.jobs.get(job_id)
            if not job:
                raise HTTPException(404, "No such job.")
            return job

        # -- media server: set up under Settings, or in .env, which then wins.
        # The password is taken but never given back.
        def media_state() -> dict:
            return {
                "configured": media.configured, "from_env": self.media_from_env,
                "url": media.url, "user": media.user, "last": media.last,
            }

        def require_ui_setup() -> None:
            if self.media_from_env:
                raise HTTPException(409, "The media server is set up in .env (SUBSONIC_URL, ...); change it there.")

        @app.get("/api/media-server")
        @access(FULL)
        async def media_server():
            return media_state()

        @app.put("/api/media-server")
        @access(FULL)
        async def save_media_server(body: MediaServerSetup):
            """Test the connection details, and save and use them if they work.
            An empty password keeps the saved one."""
            require_ui_setup()
            url = body.url.strip().rstrip("/")
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                raise HTTPException(422, "Enter the server's address with http:// or https://, e.g. https://music.home.example.")
            user = body.user.strip()
            if not user:
                raise HTTPException(422, "Enter the user name.")
            password = body.password or media.password
            if not password:
                raise HTTPException(422, "Enter the password.")
            try:
                found = await media.candidate(url, user, password).test()
            except MediaServerError as e:
                raise HTTPException(422, str(e)) from e
            assert self._db is not None
            self._db.set_kv(MEDIA_SERVER_KEY, {"url": url, "user": user, "password": password})
            media.configure(url, user, password)
            return {**media_state(), **found}

        @app.delete("/api/media-server")
        @access(FULL)
        async def remove_media_server():
            require_ui_setup()
            assert self._db is not None
            self._db.delete_kv(MEDIA_SERVER_KEY)
            media.configure("", "", "")
            return media_state()

        @app.post("/api/media-server/test")
        @access(FULL)
        async def media_server_test():
            if not media.configured:
                raise HTTPException(409, "No media server is set up.")
            try:
                return {"ok": True, **await media.test()}
            except MediaServerError as e:
                return {"ok": False, "message": str(e)}

        @app.post("/api/media-server/scan")
        @access(FULL)
        async def media_server_scan():
            if not media.request_scan():
                raise HTTPException(409, "No media server is set up.")
            return {"ok": True}

        @app.post("/api/jobs/{job_id}/import")
        @access(FULL)
        async def import_job(job_id: str):
            """Import what the job has (or can still get), adding to an existing
            album folder if there is one. Used for "Keep downloaded tracks" and
            "Add missing tracks"."""
            require_job(job_id)
            try:
                self.jobs.import_anyway(job_id)
            except JobError as e:
                raise HTTPException(409, str(e)) from e
            return {"job": self.jobs.get(job_id)}

        @app.post("/api/staging/discard-kept")
        @access(FULL)
        async def discard_kept():
            """Discard the files of finished jobs, except downloads waiting for a device."""
            return {"discarded": await asyncio.to_thread(self.jobs.discard_kept)}
