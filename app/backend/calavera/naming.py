"""Names as the downloader writes them, and how tracks are recognised by name.

Used for the names of downloads to the device, for planning which tracks of
an album to get, and by the music library (calavera_library) to find what it
already has.
"""
from __future__ import annotations

import os
import re
import unicodedata

# Characters the downloader replaces with "_" when it builds folder names.
_FORBIDDEN = re.compile(r'[\\/<>:"|?*]')


def folder_name(name: str) -> str:
    """The folder name the downloader derives from an artist or album name."""
    return _FORBIDDEN.sub("_", name).strip()


def norm(name: str) -> str:
    """A name as compared: Unicode-normalised, trimmed, case-insensitive."""
    return unicodedata.normalize("NFC", name).strip().casefold()


def stem_key(stem: str) -> str:
    """How a track is recognised: its file name without the extension,
    compared case-insensitively."""
    return norm(stem)


def track_key(file_name: str) -> str:
    """The key of an audio file name, e.g. "01. One.flac"."""
    return stem_key(os.path.splitext(file_name)[0])
