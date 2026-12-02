"""Entry point: `python -m calavera`, the kiosk edition. Calavera without the
music library: downloads go to the user's device, and nothing is kept: the
queue and the settings live in memory, whatever CALAVERA_DATA_DIR says.
With the library, the entry point is `python -m calavera_library`."""
from dataclasses import replace

from fastapi import FastAPI

from .api import create_app
from .config import load
from .server import run


def kiosk_app() -> FastAPI:
    return create_app(replace(load(), data_dir=None))


if __name__ == "__main__":
    run(kiosk_app())
