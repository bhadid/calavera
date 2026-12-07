"""The app with the music library or without it. The Dockerfile's test
target runs the suite both ways; CALAVERA_TEST_LIBRARY=0 runs it without
(tests marked `library` are then skipped, and tests/library/ is not
collected)."""
import os
from pathlib import Path

from calavera import api
from calavera.config import Config

LIBRARY = os.environ.get("CALAVERA_TEST_LIBRARY", "1") == "1"


def create_app(config: Config, library_dir: Path):
    if not LIBRARY:
        return api.create_app(config)
    from calavera_library.config import LibraryConfig
    from calavera_library.extension import LibraryExtension
    return api.create_app(config, library=LibraryExtension(LibraryConfig(library_dir=library_dir)))


def job_manager(config: Config, library_dir: Path, db, catalog):
    """The job manager without a wrapper (it is not asked)."""
    if not LIBRARY:
        from calavera.jobs import JobManager
        from calavera.settings import Settings
        return JobManager(config, db, catalog, None, Settings)
    from calavera_library.config import LibraryConfig
    from calavera_library.jobs import LibraryJobs
    from calavera_library.settings import LibrarySettings
    return LibraryJobs(config, LibraryConfig(library_dir=library_dir), db, catalog, None, LibrarySettings)
