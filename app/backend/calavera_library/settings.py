"""Settings that only concern the music library; see calavera/settings.py."""
from __future__ import annotations

from pydantic import Field

from calavera.settings import Settings


class LibrarySettings(Settings):
    # Days the files of a download that was not imported (it failed, was
    # interrupted, or found the album already in the library) stay in
    # staging, for "Keep N tracks" and "Add missing tracks".
    keep_files_days: int = Field(default=7, ge=1, le=30)
    # Ask the media server (Settings or .env) to scan the library after each import.
    scan_after_import: bool = True
