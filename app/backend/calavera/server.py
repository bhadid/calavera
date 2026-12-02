"""Serving the app; shared by both entry points."""
import os

import uvicorn
from fastapi import FastAPI


def run(app: FastAPI) -> None:
    uvicorn.run(
        app,
        host=os.environ.get("CALAVERA_HOST", "0.0.0.0"),
        port=int(os.environ.get("CALAVERA_PORT", "8080")),
        log_level=os.environ.get("CALAVERA_LOG_LEVEL", "info"),
        access_log=False,
    )
