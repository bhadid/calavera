"""What the core asks of the music library, when there is one.

The music library lives in its own package, calavera_library, which is
loaded only when a library is configured (CALAVERA_LIBRARY_DIR).
`create_app(library=...)` takes an object of this shape
(calavera_library.extension.LibraryExtension); without one, Calavera only
downloads to the user's device. This package never imports calavera_library:
only the entry point (__main__.py) brings the two together.
"""
from __future__ import annotations

from typing import Any, Protocol

from fastapi import FastAPI, Response

from .catalog import Catalog
from .config import Config
from .db import Database
from .jobs import JobManager
from .settings import Settings
from .wrapper import WrapperClient


class Library(Protocol):
    # The settings, with the library's own added (`keep_files_days`, ...).
    settings_model: type[Settings]

    def make_jobs(self, config: Config, db: Database, catalog: Catalog, wrapper: WrapperClient, get_settings) -> JobManager:
        """The job manager: the core's, extended to import (LibraryJobs)."""
        ...

    def start(self) -> None: ...

    async def stop(self) -> None: ...

    def status(self) -> dict[str, Any]:
        """The library's part of /api/status: `library`, and keys to add to
        `staging`. Blocks; called in a thread."""
        ...

    def annotate_albums(self, albums: list[dict]) -> None:
        """Mark each album with `in_library`. Blocks; called in a thread."""
        ...

    def annotate_songs(self, songs: list[dict]) -> None:
        """Mark each song with `in_library`. Blocks; called in a thread."""
        ...

    def annotate_album(self, album: dict) -> None:
        """Mark an album page: `library_path`, `edition`, each track's
        `in_library`. Blocks; called in a thread."""
        ...

    async def download(self, job: dict) -> Response:
        """A finished job's album, straight from the library."""
        ...

    def add_routes(self, app: FastAPI) -> None:
        """The library's own API routes (media server, import, kept files)."""
        ...
