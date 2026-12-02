"""Entry point: `python -m calavera`, Calavera without the music library
(downloads to the user's device only). With the library, the entry point is
`python -m calavera_library`."""
from .api import create_app
from .server import run

if __name__ == "__main__":
    run(create_app())
