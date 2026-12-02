"""Entry point: `python -m calavera_library`, Calavera with the music library."""
from calavera.api import create_app
from calavera.server import run

from .extension import LibraryExtension

if __name__ == "__main__":
    run(create_app(library=LibraryExtension.from_env()))
