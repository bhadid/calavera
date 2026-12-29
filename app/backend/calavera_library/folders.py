"""Importing finished albums into the music library.

The library is the user's whole collection, so the rules are strict:

* Nothing in the library is ever overwritten, renamed or deleted. Imports do
  their writing in one hidden folder at the library's root, the workspace
  (`.calavera-incoming`, see _Workspace), and move a finished album, or a
  verified track, into place with a rename or hard link that never replaces
  anything. The only deleting function, `_Workspace.discard`, removes only
  what the import created itself inside the workspace, one file or empty
  folder at a time; tests check that no other code here deletes or renames.
* If the artist folder exists (compared case-insensitively) the album goes
  inside it; otherwise the artist folder is created.
* If the album folder exists under that artist, the whole album is skipped,
  unless the caller explicitly asks to merge. Merging adds only tracks that
  are not there yet (compared by file name without extension, so a track that
  exists as .m4a is not added again as .flac) and still never replaces a file.
* If the library looks unmounted (missing, empty or read-only) nothing is
  written.
* The album is copied into the workspace, every file is read back and its
  SHA-256 compared, and only then is it moved into place. A failed import
  leaves the library as it was.

Everything here blocks; call it via asyncio.to_thread.
"""
from __future__ import annotations

import errno
import hashlib
import os
import stat
import uuid
from dataclasses import dataclass
from pathlib import Path

from calavera import audio
from calavera.naming import folder_name, norm as _norm, stem_key, track_key  # noqa: F401 (part of this module's interface)

TMP_PREFIX = ".calavera-importing-"
# The folder at the library's root where imports do their writing (see _Workspace).
WORKSPACE = ".calavera-incoming"
# Anything a music library may hold; used to recognise tracks that are
# already present, whatever their format.
AUDIO_EXTS = (".flac", ".m4a", ".mp3", ".ogg", ".opus", ".wav", ".aac", ".aiff", ".wv", ".ape")


@dataclass(frozen=True)
class ImportResult:
    status: str   # "imported" | "exists" | "failed"
    message: str
    path: str = ""   # album folder inside the library, relative to its root
    added: int = 0   # tracks copied by this import
    skipped: int = 0  # tracks left out because the library already had them


def find_entry(parent: Path, name: str) -> str | None:
    """Name of the entry in `parent` matching `name` case-insensitively.
    An exact match wins."""
    try:
        entries = os.listdir(parent)
    except OSError:
        return None
    if name in entries:
        return name
    wanted = _norm(name)
    return next((e for e in sorted(entries) if _norm(e) == wanted), None)


def find_album(library: Path, artist: str, album: str) -> str | None:
    """Relative path of an existing album folder, or None."""
    artist_entry = find_entry(library, folder_name(artist))
    if artist_entry is None:
        return None
    album_entry = find_entry(library / artist_entry, folder_name(album))
    return f"{artist_entry}/{album_entry}" if album_entry else None


def album_path(library: Path, artist: str, album: str) -> str:
    """Where an album is or would be in the library, relative to its root:
    the existing album folder, else the folder an import would create, inside
    the existing artist folder if there is one."""
    found = find_album(library, artist, album)
    if found:
        return found
    artist_entry = find_entry(library, folder_name(artist)) or folder_name(artist)
    return f"{artist_entry}/{folder_name(album)}"


def audio_files(folder: Path) -> list[str]:
    """Names of the audio files in an album folder, sorted."""
    try:
        return sorted(e for e in os.listdir(folder) if os.path.splitext(e)[1].lower() in AUDIO_EXTS)
    except OSError:
        return []


def track_keys(folder: Path) -> set[str]:
    """Keys of the audio files already in an album folder."""
    return {track_key(e) for e in audio_files(folder)}


def find_song(folder: Path, files: list[str], song: dict) -> str | None:
    """Which of `files` (see audio_files) in an album folder is `song`, or None.

    For a song looked up without its album. Files are numbered by position on
    the whole album, and Apple gives such a song only its number on its disc.
    On disc 1 the two are the same, so the name settles it; otherwise a file
    with the song's title has to carry its disc and track number in the tags.
    Only reads."""
    title = _norm(folder_name(song["name"]))
    disc, number = song.get("disc_number", 1), song["track_number"]
    titled = []
    for name in files:
        prefix, dot, rest = track_key(name).partition(". ")
        if dot and prefix.isdecimal() and rest == title:
            if disc == 1 and int(prefix) == number:
                return name
            titled.append(name)
    return next((name for name in titled if audio.read_numbers(folder / name) == (disc, number)), None)


def folder_barcode(folder: Path) -> str | None:
    """The barcode in the tags of an album folder's files, from the first
    of its first few audio files that has one, or None. Only reads."""
    for name in audio_files(folder)[:3]:
        code = audio.read_barcode(folder / name)
        if code:
            return code
    return None


def same_barcode(a: str, b: str) -> bool:
    """Whether two barcodes name the same release. Apple writes 14 digits,
    other sources often 12 or 13; the difference is leading zeros."""
    return bool(a) and bool(b) and a.lstrip("0") == b.lstrip("0")


def other_edition_message(relative: str) -> str:
    return (
        f"The library folder '{relative}' holds a different edition of this album (its files carry another "
        f"barcode). Nothing was added to it."
    )


def library_problem(library: Path, staging: Path | None = None) -> str | None:
    """Why the library must not be written to right now, or None if it is fine.
    With `staging`: also when staging is the library itself, as staging is
    cleaned up with recursive deletes that must never reach the library."""
    if not library.is_dir():
        return f"The library folder {library} does not exist."
    if staging is not None and _same_folder(library, staging):
        return "The staging folder is the library folder. Set STAGING_PATH in .env to a folder of its own."
    try:
        visible = [e for e in os.listdir(library) if not e.startswith(".")]
    except OSError as e:
        return f"The library folder is not readable ({e.strerror})."
    if not visible:
        return "The library folder is empty, so it is probably not mounted."
    if not os.access(library, os.W_OK):
        return "The library folder is not writable."
    return None


def _same_folder(a: Path, b: Path) -> bool:
    try:
        sa, sb = os.stat(a), os.stat(b)
    except OSError:
        return False
    return (sa.st_dev, sa.st_ino) == (sb.st_dev, sb.st_ino)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class _Workspace:
    """Where an import does its writing: `<library>/.calavera-incoming/`.

    The library's only deletions happen here, and only through `discard`,
    the one function in this module allowed to delete anything (a test
    checks that). It removes an entry only if all of these hold:

    * it is inside the workspace, reached through open folder handles one
      name at a time, never following a symlink and never through "..";
    * this import created it, and it is still that very file or folder:
      its device and inode number match the receipt taken when it was made,
      and for a file also its size and modification time to the nanosecond
      (an inode number can be given to a new file once the old one is gone);
    * it is a file, or an empty folder (rmdir, which the system refuses for
      a folder with anything in it). Nothing is deleted recursively.

    Whatever fails a check stays where it is. A crash leaves the workspace
    as it was (receipts live in memory); Settings then shows the leftovers,
    to be removed by hand. Being safe matters more than being tidy here.

    A finished album leaves the workspace by one rename into its place, so
    the workspace must be on the library's file system. Where the library
    spans several (mergerfs, for one, can refuse such a rename) the import
    falls back to the folder next to the album; see `_import_in_place`.
    """

    def __init__(self, library: Path) -> None:
        self.library = library
        self.root = library / WORKSPACE
        self.token = uuid.uuid4().hex
        self._receipts: dict[tuple[str, ...], tuple] = {}
        self._order: list[tuple[str, ...]] = []

    # -- creating, with a receipt for each entry ---------------------------------
    def _record(self, parts: tuple[str, ...], is_dir: bool) -> None:
        st = os.lstat(self.root.joinpath(*parts)) if parts else os.lstat(self.root)
        self._receipts[parts] = _identity(st, is_dir)
        self._order.append(parts)

    def open(self, mode: int) -> Path:
        """Create the workspace folder for this import: `<workspace>/<token>/`."""
        try:
            os.mkdir(self.root, mode)
            self._record((), True)
        except FileExistsError:
            st = os.lstat(self.root)
            if not stat.S_ISDIR(st.st_mode):
                raise OSError(f"'{WORKSPACE}' in the library is not a folder") from None
        self.mkdir((self.token,), mode)
        return self.root / self.token

    def mkdir(self, parts: tuple[str, ...], mode: int) -> Path:
        path = self.root.joinpath(*parts)
        os.mkdir(path, mode)
        self._record(parts, True)
        return path

    def copy_in(self, src: Path, parts: tuple[str, ...], mode: int) -> str:
        """Copy `src` to a new file in the workspace. Returns its SHA-256."""
        digest = _copy_new(src, self.root.joinpath(*parts), mode)
        self._record(parts, False)
        return digest

    def moved_out(self, parts: tuple[str, ...]) -> None:
        """`parts` and all below it left the workspace (renamed into the
        library): they are the library's now and can no longer be discarded."""
        for key in [k for k in self._receipts if k[: len(parts)] == parts]:
            del self._receipts[key]

    # -- deleting: only here --------------------------------------------------------
    def discard(self, parts: tuple[str, ...]) -> bool:
        """Delete one entry this import created, if it passes every check
        above. Returns whether it was deleted."""
        receipt = self._receipts.get(parts)
        if receipt is None or any(p in ("", ".", "..") or "/" in p or "\0" in p for p in parts):
            return False
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        library_fd = os.open(self.library, flags)
        fds = [library_fd]
        try:
            # The workspace itself (empty `parts`) is an entry of the library.
            names = (WORKSPACE, *parts)
            for name in names[:-1]:
                fds.append(os.open(name, flags, dir_fd=fds[-1]))
            st = os.stat(names[-1], dir_fd=fds[-1], follow_symlinks=False)
            is_dir = receipt[0]
            if stat.S_ISLNK(st.st_mode) or stat.S_ISDIR(st.st_mode) != is_dir or _identity(st, is_dir) != receipt:
                return False
            if is_dir:
                os.rmdir(names[-1], dir_fd=fds[-1])
            else:
                os.unlink(names[-1], dir_fd=fds[-1])
        except OSError:
            return False
        finally:
            for fd in reversed(fds):
                os.close(fd)
        del self._receipts[parts]
        return True

    def close(self) -> None:
        """Discard what is left of this import, newest first: files, then
        the folders, which go only if they are empty by then."""
        for parts in reversed(self._order):
            if parts in self._receipts:
                self.discard(parts)
        self._order.clear()


def _identity(st: os.stat_result, is_dir: bool) -> tuple:
    """What a receipt holds. A folder's modification time changes as files
    come and go, so a folder is known by device and inode; it is only ever
    removed empty."""
    if is_dir:
        return (True, st.st_dev, st.st_ino)
    return (False, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


def leftovers(library: Path) -> int:
    """How many earlier imports left something in the workspace (after a
    crash). Only reads."""
    try:
        return sum(1 for e in os.listdir(library / WORKSPACE) if not e.startswith("."))
    except OSError:
        return 0


def _copy_new(src: Path, dst: Path, mode: int) -> str:
    """Copy src to dst, failing if dst exists. Returns the SHA-256 of src."""
    h = hashlib.sha256()
    fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, "wb") as out, open(src, "rb") as inp:
        for chunk in iter(lambda: inp.read(1 << 20), b""):
            h.update(chunk)
            out.write(chunk)
        out.flush()
        os.fsync(out.fileno())
    return h.hexdigest()


def _move_into_place(src: Path, final: Path) -> None:
    """Give a finished folder or file its place in the library, never
    replacing anything: the target must not exist. (A rename replaces an
    existing empty folder; the check right before keeps that window to a
    moment, and what it could replace is an empty folder.)"""
    if os.path.lexists(final):
        raise FileExistsError(f"'{final.name}' appeared in the library during the copy")
    os.rename(src, final)


def _full(error: OSError) -> str:
    return "The library is full. " if error.errno == errno.ENOSPC else ""


def import_album(src_dir: Path, library: Path, artist: str, album: str) -> ImportResult:
    """Copy the album in `src_dir` to `<library>/<artist>/<album>/`.

    `artist` and `album` are folder names. `src_dir` is not modified; the
    caller removes it after a successful import. The album (and the artist
    folder, if there is none yet) is built in the workspace, checked, and
    moved into place with one rename; if anything fails, the workspace is
    cleaned up and the library is as it was.
    """
    files = sorted(p for p in src_dir.iterdir() if p.is_file())
    if not files:
        return ImportResult("failed", "There is nothing to import.")
    problem = library_problem(library)
    if problem:
        return ImportResult("failed", problem)

    artist_entry = find_entry(library, artist)
    if artist_entry is not None:
        if not (library / artist_entry).is_dir():
            return ImportResult("failed", f"'{artist_entry}' in the library is not a folder.")
        existing = find_entry(library / artist_entry, album)
        if existing is not None:
            return ImportResult(
                "exists",
                f"The library already has '{artist_entry}/{existing}'. Nothing in the library was touched.",
                f"{artist_entry}/{existing}",
            )
    artist_name = artist_entry or artist
    tracks = sum(1 for f in files if f.suffix.lower() in AUDIO_EXTS)
    done = ImportResult("imported", f"Copied {len(files)} files and verified them.", f"{artist_name}/{album}", added=tracks)

    ws = _Workspace(library)
    try:
        library_mode = library.stat().st_mode & 0o777
        dir_mode = (library / artist_entry).stat().st_mode & 0o777 if artist_entry else library_mode
        ws.open(library_mode)
        # Built as <token>/<artist>/<album>/ for a new artist, else <token>/<album>/.
        top = (ws.token, artist) if artist_entry is None else (ws.token, album)
        album_parts = (*top, album) if artist_entry is None else top
        ws.mkdir(top, library_mode if artist_entry is None else dir_mode)
        if artist_entry is None:
            ws.mkdir(album_parts, dir_mode)
        sums = {f.name: ws.copy_in(f, (*album_parts, f.name), dir_mode & 0o666) for f in files}
        built = ws.root.joinpath(*album_parts)
        for name, digest in sums.items():
            if _sha256(built / name) != digest:
                raise OSError(f"checksum mismatch after copying {name}")
        final = library / artist if artist_entry is None else library / artist_entry / album
        try:
            _move_into_place(ws.root.joinpath(*top), final)
        except OSError as e:
            if e.errno != errno.EXDEV:
                raise
            ws.close()
            return _import_in_place(files, library, artist, album, artist_entry, done)
        ws.moved_out(top)
    except OSError as e:
        return ImportResult("failed", _full(e) + f"Copying to the library failed ({e}). The library is as it was.")
    finally:
        ws.close()
    return done


def _import_in_place(
    files: list[Path], library: Path, artist: str, album: str, artist_entry: str | None, done: ImportResult
) -> ImportResult:
    """The import for a library whose folders are on several file systems,
    so that nothing can be renamed out of the workspace: the album is built
    in a hidden folder next to where it belongs and renamed in place. Nothing
    is ever deleted here; after a failure a folder starting with TMP_PREFIX
    may be left for the user to remove."""
    try:
        if artist_entry is None:
            artist_dir = library / artist
            os.mkdir(artist_dir, library.stat().st_mode & 0o777)
        else:
            artist_dir = library / artist_entry
        dir_mode = artist_dir.stat().st_mode & 0o777
        tmp_dir = artist_dir / f"{TMP_PREFIX}{uuid.uuid4().hex[:8]}"
        os.mkdir(tmp_dir, dir_mode)
        sums = {f.name: _copy_new(f, tmp_dir / f.name, dir_mode & 0o666) for f in files}
        for name, digest in sums.items():
            if _sha256(tmp_dir / name) != digest:
                raise OSError(f"checksum mismatch after copying {name}")
        _move_into_place(tmp_dir, artist_dir / album)
    except OSError as e:
        return ImportResult(
            "failed",
            _full(e) + f"Copying to the library failed ({e}). If a folder starting with '{TMP_PREFIX}' was left "
            f"in the artist folder, it was created by this import and can be removed by hand.",
        )
    return done


def _link_new(src: Path, final: Path) -> bool:
    """Give a verified file its final name without ever replacing an existing
    file: a hard link, which the system refuses if the name is taken.
    Returns False if it was. Without hard links (some network shares), a
    rename after a check."""
    try:
        os.link(src, final)
        return True
    except FileExistsError:
        return False
    except OSError as e:
        if e.errno in (errno.EXDEV,):
            raise
        if os.path.lexists(final):
            return False
        os.rename(src, final)
        return True


def merge_album(src_dir: Path, library: Path, artist: str, album: str) -> ImportResult:
    """Add the tracks in `src_dir` that the library's album folder lacks.

    If the album folder does not exist this is a normal import. Otherwise
    each new track is copied into the workspace, read back and checksummed,
    and then given its name in the album folder by a hard link, which never
    replaces a file. Files that are already there, in any audio format, are
    left untouched; so is an existing cover image.
    """
    problem = library_problem(library)
    if problem:
        return ImportResult("failed", problem)
    artist_entry = find_entry(library, artist)
    album_entry = find_entry(library / artist_entry, album) if artist_entry else None
    if album_entry is None:
        return import_album(src_dir, library, artist, album)

    dest = library / artist_entry / album_entry
    relative = f"{artist_entry}/{album_entry}"
    if not dest.is_dir():
        return ImportResult("failed", f"'{relative}' in the library is not a folder.")
    # Songs of one edition never go into the folder of another (explicit and
    # clean under the same title, say), going by the barcodes in the tags.
    theirs, ours = folder_barcode(dest), folder_barcode(src_dir)
    if theirs and ours and not same_barcode(theirs, ours):
        return ImportResult("failed", other_edition_message(relative), relative)
    files = sorted(p for p in src_dir.iterdir() if p.is_file())
    present_tracks = track_keys(dest)
    present_names = {_norm(e) for e in os.listdir(dest)}
    file_mode = dest.stat().st_mode & 0o666
    wanted = [
        f for f in files
        if not ((f.suffix.lower() in AUDIO_EXTS and track_key(f.name) in present_tracks) or _norm(f.name) in present_names)
    ]
    skipped = sum(1 for f in files if f not in wanted and f.suffix.lower() in AUDIO_EXTS)
    added = 0
    if wanted:
        ws = _Workspace(library)
        in_place = False
        try:
            ws.open(library.stat().st_mode & 0o777)
            for f in wanted:
                parts = (ws.token, f.name)
                digest = ws.copy_in(f, parts, file_mode)
                if _sha256(ws.root.joinpath(*parts)) != digest:
                    raise OSError(f"checksum mismatch after copying {f.name}")
            # Only once every file is verified does any of them go in.
            for f in wanted:
                parts = (ws.token, f.name)
                is_audio = f.suffix.lower() in AUDIO_EXTS
                if _link_new(ws.root.joinpath(*parts), dest / f.name):
                    added += is_audio
                    if not (ws.root.joinpath(*parts)).exists():
                        ws.moved_out(parts)  # renamed, not linked
                else:
                    skipped += is_audio
        except OSError as e:
            if e.errno != errno.EXDEV or added:
                return ImportResult(
                    "failed",
                    _full(e) + f"Adding to '{relative}' failed after {added} tracks ({e}). Tracks already added are "
                    "complete; nothing else in the library was changed.",
                    relative, added=added, skipped=skipped,
                )
            in_place = True
        finally:
            ws.close()
        if in_place:
            return _merge_in_place(wanted, dest, relative, file_mode, skipped)
    return _merge_result(relative, added, skipped)


def _merge_in_place(wanted: list[Path], dest: Path, relative: str, file_mode: int, skipped: int) -> ImportResult:
    """The merge for a library whose folders are on several file systems:
    each file is copied to a hidden name in the album folder, checked, and
    renamed to its name if that is still free. Nothing is ever deleted here;
    after a failure a file starting with TMP_PREFIX may be left."""
    added = 0
    try:
        for f in wanted:
            tmp = dest / f"{TMP_PREFIX}{uuid.uuid4().hex[:8]}-{f.name}"
            digest = _copy_new(f, tmp, file_mode)
            if _sha256(tmp) != digest:
                raise OSError(f"checksum mismatch after copying {f.name}")
            is_audio = f.suffix.lower() in AUDIO_EXTS
            try:
                _move_into_place(tmp, dest / f.name)
                added += is_audio
            except FileExistsError:
                # The name was taken meanwhile; the copy stays under its hidden name.
                skipped += is_audio
    except OSError as e:
        return ImportResult(
            "failed",
            _full(e) + f"Adding to '{relative}' failed after {added} tracks ({e}). Tracks already added are "
            f"complete; a leftover file starting with '{TMP_PREFIX}' can be removed by hand.",
            relative, added=added, skipped=skipped,
        )
    return _merge_result(relative, added, skipped)


def _merge_result(relative: str, added: int, skipped: int) -> ImportResult:
    if added == 0:
        return ImportResult(
            "exists", f"'{relative}' already has every one of these tracks. Nothing in the library was touched.",
            relative, skipped=skipped,
        )
    noun = "track" if added == 1 else "tracks"
    also = f"; {skipped} already there" if skipped else ""
    return ImportResult("imported", f"Added {added} {noun} to the existing folder and verified them{also}.", relative, added=added, skipped=skipped)
