"""The app as the image under test runs it: with the music library (the full
edition) or without it (the kiosk edition). The Dockerfile's test targets set
CALAVERA_TEST_EDITION; without it, the full edition is tested."""
import os
from pathlib import Path

from calavera import api
from calavera.config import Config

FULL = os.environ.get("CALAVERA_TEST_EDITION", "full") == "full"


def create_app(config: Config, library_dir: Path):
    if not FULL:
        return api.create_app(config)
    from calavera_library.config import LibraryConfig
    from calavera_library.extension import LibraryExtension
    return api.create_app(config, library=LibraryExtension(LibraryConfig(library_dir=library_dir)))


def job_manager(config: Config, library_dir: Path, db, catalog):
    """The job manager without a wrapper (it is not asked)."""
    if not FULL:
        from calavera.jobs import JobManager
        from calavera.settings import Settings
        return JobManager(config, db, catalog, None, Settings)
    from calavera_library.config import LibraryConfig
    from calavera_library.jobs import LibraryJobs
    from calavera_library.settings import LibrarySettings
    return LibraryJobs(config, LibraryConfig(library_dir=library_dir), db, catalog, None, LibrarySettings)
