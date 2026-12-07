"""Entry point: `python -m calavera`.

With CALAVERA_LIBRARY_DIR set, Calavera adds finished downloads to the music
library there (calavera_library); without it, downloads go to the user's
device. A library that is configured but not there stops the start: a
library install must never quietly carry on without its library.
"""
import os
import sys
from pathlib import Path

from fastapi import FastAPI

from .api import create_app
from .config import load
from .server import run

NO_LIBRARY = (
    "CALAVERA_LIBRARY_DIR is {path}, but there is no folder there. With Docker "
    "Compose: LIBRARY_PATH is set in .env, but compose.library.yaml, which "
    "mounts it, is not used. Add COMPOSE_FILE=compose.yaml:compose.library.yaml "
    "to .env, or empty LIBRARY_PATH to run without a library."
)


class LibraryMissing(Exception):
    pass


def build_app() -> FastAPI:
    config = load()
    library_dir = os.environ.get("CALAVERA_LIBRARY_DIR", "").strip()
    if not library_dir:
        return create_app(config)
    if not Path(library_dir).is_dir():
        raise LibraryMissing(NO_LIBRARY.format(path=library_dir))
    # The only place the core and the library meet.
    from calavera_library.extension import LibraryExtension
    return create_app(config, library=LibraryExtension.from_env(Path(library_dir)))


if __name__ == "__main__":
    try:
        app = build_app()
    except LibraryMissing as e:
        sys.exit(f"Calavera cannot start: {e}")
    run(app)
