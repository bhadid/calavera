"""How much disk space a job needs, and telling the user when there is not
enough.

Pure functions apart from `folder_size`, so the numbers can be tested
directly. A job is checked before it downloads (jobs.py, `_check_space`):

    staging needs  the tracks + the largest track once more + a margin
    library needs  the tracks

The extra track covers the moment two copies of one track exist side by
side: amdl's file while it decrypts, and the ALAC and FLAC copies while one
track is converted (audio.convert_to_flac deletes the ALAC file only after
the FLAC file is verified). When staging and the library are on the same
file system, both needs count against it, as the import copies before
staging is emptied.

Estimates err on the large side: a job refused that would just have fit is
better than a download that fills the disk halfway through.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

MB = 1 << 20
GB = 1 << 30

# Lossless size as a share of uncompressed PCM, by sample rate. Measured on
# 400 FLAC files of a real music library, mostly electronic music
# (2026-11-28); the values sit near the 95th percentile, as loud modern
# masters compress poorly. Higher rates compress better: the extra bandwidth is mostly empty.
#   16/44.1  median 0.72, p95 0.84     24/44.1-48  median 0.82, p95 0.94
#   24/96    median 0.68, p95 0.74     24/192      median 0.52, p95 0.57
# ALAC and FLAC come out within a few per cent of each other.
_FACTORS = ((48_000, 0.9), (96_000, 0.8), (192_000, 0.65))

# Cover art embedded in every track, by Settings.cover_size (JPEG, pixels).
_COVER_BYTES = {1400: MB // 2, 3000: 2 * MB, 5000: 6 * MB}

MARGIN = 50 * MB  # amdl's and ffmpeg's small files, the cover.jpg, the log
UNKNOWN_SECONDS = 3600  # when the catalogue cannot say how long a job is
HIRES_MAX = 192_000
LOSSLESS_MAX = 48_000

_ENOSPC = os.strerror(28).lower()  # "no space left on device", as Go, ffmpeg and Python say it


@dataclass(frozen=True)
class Quality:
    bit_depth: int
    sample_rate: int


@dataclass(frozen=True)
class Estimate:
    staging: int  # bytes free in staging needed for the download
    library: int  # bytes the finished tracks take in the library
    tracks: int


def factor(sample_rate: int) -> float:
    for up_to, value in _FACTORS:
        if sample_rate <= up_to:
            return value
    return _FACTORS[-1][1]


def track_bytes(duration_ms: int, quality: Quality, cover_size: int) -> int:
    """The size of one downloaded track, generously."""
    pcm = duration_ms / 1000 * quality.sample_rate * quality.bit_depth * 2 / 8
    return int(pcm * factor(quality.sample_rate)) + _COVER_BYTES.get(cover_size, 6 * MB)


def assumed_quality(cap: int, hires: bool, listed: dict | None = None) -> Quality:
    """The highest quality a download can come in, at or below the user's cap.

    `listed` is Catalog.album_quality(): exact for lossless albums, a range
    for hi-res ones. Without it, Apple's traits say only lossless or hi-res,
    and the largest version of each is assumed (24-bit, at the cap)."""
    if listed:
        return Quality(listed["bit_depth"], min(listed["sample_rate_max"], cap))
    return Quality(24, min(cap, HIRES_MAX if hires else LOSSLESS_MAX))


def estimate(durations_ms: list[int], quality: Quality, cover_size: int) -> Estimate:
    """What downloading these tracks needs. An empty list means the length is
    unknown; one hour is assumed."""
    sizes = [track_bytes(d, quality, cover_size) for d in durations_ms if d > 0]
    if not sizes:
        sizes = [track_bytes(UNKNOWN_SECONDS * 1000, quality, cover_size)]
    total = sum(sizes)
    return Estimate(staging=total + max(sizes) + MARGIN, library=total, tracks=len(sizes))


def fmt_bytes(n: int) -> str:
    """"1.6 GB", "640 MB": like the interface's `bytes()` (units of 1024)."""
    value, unit = float(n), "B"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            break
        value /= 1024
    return f"{value:.0f} {unit}" if value >= 100 or unit == "B" else f"{value:.1f} {unit}"


def out_of_space(text: str) -> bool:
    """Whether an error message says the disk is full."""
    return _ENOSPC in text.lower()


def folder_size(path: Path) -> int:
    """Bytes in the files under `path`; 0 if it does not exist."""
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


def same_disk(a: Path, b: Path) -> bool:
    """Whether two folders are on one file system (bind mounts keep the
    host's device numbers)."""
    try:
        return os.stat(a).st_dev == os.stat(b).st_dev
    except OSError:
        return False
