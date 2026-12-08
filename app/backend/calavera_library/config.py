"""The music library's deployment facts, read once from the environment.
The rest of the configuration is in calavera/config.py."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class LibraryConfig:
    library_dir: Path       # the music library (import destination); CALAVERA_LIBRARY_DIR
    # A media server to scan the library after each import (Subsonic API,
    # e.g. Navidrome), set in the environment. Off unless all three are set;
    # any of them locks it against changes in the UI. See media.py.
    subsonic_url: str = ""
    subsonic_user: str = ""
    subsonic_password: str = ""


def load(library_dir: Path) -> LibraryConfig:
    env = os.environ.get
    return LibraryConfig(
        library_dir=library_dir,
        subsonic_url=env("CALAVERA_SUBSONIC_URL", "").strip().rstrip("/"),
        subsonic_user=env("CALAVERA_SUBSONIC_USER", "").strip(),
        subsonic_password=env("CALAVERA_SUBSONIC_PASSWORD", ""),
    )
