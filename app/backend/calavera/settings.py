"""User-changeable settings, stored in the database as one JSON document.

To add a setting: add a field with a default here (or, for one that only
concerns the music library, in calavera_library/settings.py), use it where
needed, and expose it in the frontend's Settings page. Stored documents
missing the new field pick up the default automatically.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

# Longest name for this Calavera; longer ones do not fit above the navigation.
NAME_MAX = 30

SampleRate = Literal[44100, 48000, 96000, 192000]
CoverSize = Literal[1400, 3000, 5000]


def tidy_line(value: str) -> str:
    """One line of text: control characters dropped, runs of white space
    made one space, none at either end."""
    return " ".join("".join(c for c in value if c.isprintable() or c.isspace()).split())


class Settings(BaseModel):
    model_config = {"extra": "ignore"}

    # This Calavera's name, above the navigation and in the browser tab, for
    # every browser. Empty: "Calavera". Shown on the sign-in page too, so it
    # is public (GET /api/auth).
    name: str = Field(default="", max_length=NAME_MAX)
    # The accent colour's hue (0-359) for every browser; None: monochrome.
    # Public too (GET /api/auth), so the sign-in page is in it.
    accent: int | None = Field(default=None, ge=0, lt=360)

    # Convert each ALAC track to FLAC and delete the ALAC file once the FLAC
    # has been verified to decode to identical audio.
    flac: bool = True
    # Highest sample rate to download (Hz). The best version at or below it is used.
    max_sample_rate: SampleRate = 96000
    # Metadata language, e.g. "en-GB". Empty: the store's default language.
    language: str = Field(default="", max_length=16, pattern=r"^([a-z]{2,3}(-[A-Za-z]{2,4}){0,2})?$")
    # Store used for search. Empty: the store of the signed-in account.
    storefront: str = Field(default="", max_length=2, pattern=r"^([a-z]{2})?$")
    # Embed synced lyrics when Apple has them.
    lyrics: bool = True
    # Embedded cover size in pixels (square).
    cover_size: CoverSize = 3000
    # Delete a download for the user's device shortly after it was sent
    # completely (see jobs.FETCHED_GRACE).
    delete_after_download: bool = True
    # Hours a download for the user's device waits in staging before its
    # files are deleted, when it is not downloaded (or the above is off).
    keep_ready_hours: int = Field(default=24, ge=1, le=168)

    @field_validator("name", mode="before")
    @classmethod
    def _tidy_name(cls, value: object) -> object:
        return tidy_line(value) if isinstance(value, str) else value


class FileChoices(BaseModel):
    """The settings above that someone with restricted access may choose for
    their own downloads. They come with each download and are stored with the
    job; what is absent follows the settings."""
    model_config = {"extra": "forbid"}

    flac: bool | None = None
    max_sample_rate: SampleRate | None = None
    lyrics: bool | None = None
    cover_size: CoverSize | None = None

    def chosen(self) -> dict:
        return self.model_dump(exclude_none=True)
