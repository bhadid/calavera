"""The library's deleting rules: only the workspace, only what an import
created itself, never recursively. All against scratch folders."""
import ast
import errno
import os
from pathlib import Path

import pytest

from calavera_library import folders as library
from calavera_library.folders import WORKSPACE, _Workspace

from test_folders import tree  # noqa: F401  (same helper)


@pytest.fixture
def lib(tmp_path):
    root = tmp_path / "library"
    (root / "Other Artist" / "Old Album").mkdir(parents=True)
    (root / "Other Artist" / "Old Album" / "keep.flac").write_text("precious")
    return root


@pytest.fixture
def album(tmp_path):
    src = tmp_path / "staging" / "New Artist" / "Album One"
    src.mkdir(parents=True)
    (src / "01. a.flac").write_bytes(b"audio" * 1000)
    (src / "cover.jpg").write_bytes(b"jpeg")
    return src


# -- what an import leaves behind ------------------------------------------------
def test_an_import_leaves_only_the_album(lib, album):
    before = tree(lib)
    assert library.import_album(album, lib, "New Artist", "Album One").status == "imported"
    added = sorted(set(tree(lib)) - set(before))
    assert [e[0] for e in added] == ["New Artist/", "New Artist/Album One/", "New Artist/Album One/01. a.flac", "New Artist/Album One/cover.jpg"]
    assert set(before) <= set(tree(lib))


def test_a_failed_import_of_a_new_artist_leaves_nothing(lib, album, monkeypatch):
    monkeypatch.setattr(library, "_sha256", lambda _p: "different")
    before = tree(lib)
    result = library.import_album(album, lib, "New Artist", "Album One")
    assert result.status == "failed" and "The library is as it was" in result.message
    assert tree(lib) == before  # no album, no empty artist folder, no workspace


def test_a_failed_merge_leaves_nothing(lib, album, monkeypatch):
    folder = lib / "New Artist" / "Album One"
    folder.mkdir(parents=True)
    (folder / "02. b.flac").write_text("old")
    (album / "03. c.flac").write_text("new")
    before = tree(lib)
    original = library._copy_new
    calls = []

    def failing_copy(src, dst, mode):
        calls.append(src)
        if len(calls) == 2:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        return original(src, dst, mode)

    monkeypatch.setattr(library, "_copy_new", failing_copy)
    result = library.merge_album(album, lib, "New Artist", "Album One")
    assert result.status == "failed" and result.message.startswith("The library is full.")
    assert tree(lib) == before  # all-or-nothing: nothing goes in before every file is verified


def test_an_existing_workspace_with_a_leftover_is_left_alone(lib, album):
    leftover = lib / WORKSPACE / "0123abcd" / "half.flac"
    leftover.parent.mkdir(parents=True)
    leftover.write_text("from a crash")
    assert library.leftovers(lib) == 1
    assert library.import_album(album, lib, "New Artist", "Album One").status == "imported"
    assert leftover.read_text() == "from a crash"
    assert sorted(os.listdir(lib / WORKSPACE)) == ["0123abcd"]


def test_a_workspace_that_is_not_a_folder_stops_the_import(lib, album):
    (lib / WORKSPACE).write_text("someone's file")
    result = library.import_album(album, lib, "New Artist", "Album One")
    assert result.status == "failed"
    assert (lib / WORKSPACE).read_text() == "someone's file"
    assert not (lib / "New Artist").exists()


# -- the one deleting function ---------------------------------------------------
def opened(lib):
    ws = _Workspace(lib)
    ws.open(0o755)
    return ws


def test_discard_needs_a_receipt(lib):
    ws = opened(lib)
    foreign = ws.root / ws.token / "foreign.flac"
    foreign.write_text("not ours")
    assert ws.discard((ws.token, "foreign.flac")) is False
    ws.close()
    assert foreign.read_text() == "not ours"
    assert (ws.root / ws.token).is_dir()  # rmdir refused: not empty


def test_discard_refuses_a_file_swapped_under_the_same_name(lib, tmp_path):
    ws = opened(lib)
    src = tmp_path / "src.flac"
    src.write_text("ours")
    ws.copy_in(src, (ws.token, "a.flac"), 0o644)
    path = ws.root / ws.token / "a.flac"
    os.unlink(path)  # the test plays the intruder
    path.write_text("someone else's")
    assert ws.discard((ws.token, "a.flac")) is False
    assert path.read_text() == "someone else's"


def test_discard_never_follows_a_symlink(lib, tmp_path):
    ws = opened(lib)
    ws.mkdir((ws.token, "d"), 0o755)
    # Replace our folder by a link to the library's real album folder.
    os.rmdir(ws.root / ws.token / "d")
    os.symlink(lib / "Other Artist" / "Old Album", ws.root / ws.token / "d")
    assert ws.discard((ws.token, "d")) is False
    ws.close()
    assert (lib / "Other Artist" / "Old Album" / "keep.flac").read_text() == "precious"


@pytest.mark.parametrize("parts", [("..",), ("x", ".."), ("a/b",), ("",), (".",)])
def test_discard_refuses_odd_names(lib, parts):
    ws = opened(lib)
    assert ws.discard(parts) is False


def test_discard_only_reaches_inside_the_workspace(lib):
    ws = opened(lib)
    # Even a receipt for the library's own folder (which a bug could take)
    # cannot be used: names are looked up inside the workspace only.
    st = os.lstat(lib / "Other Artist")
    ws._receipts[("..", "Other Artist")] = library._identity(st, True)
    ws._receipts[("Other Artist",)] = library._identity(st, True)
    assert ws.discard(("..", "Other Artist")) is False
    assert ws.discard(("Other Artist",)) is False
    assert (lib / "Other Artist" / "Old Album" / "keep.flac").exists()


def test_a_folder_moved_into_the_library_can_no_longer_be_discarded(lib):
    ws = opened(lib)
    ws.mkdir((ws.token, "Album"), 0o755)
    os.rename(ws.root / ws.token / "Album", lib / "Album")
    ws.moved_out((ws.token, "Album"))
    ws.close()
    assert (lib / "Album").is_dir()
    assert not (lib / WORKSPACE).exists()


# -- libraries on several file systems ---------------------------------------------
def test_without_cross_folder_renames_the_import_happens_in_place(lib, album, monkeypatch):
    original = library._move_into_place

    def no_cross_rename(src, final):
        if WORKSPACE in str(src):
            raise OSError(errno.EXDEV, os.strerror(errno.EXDEV))
        return original(src, final)

    monkeypatch.setattr(library, "_move_into_place", no_cross_rename)
    result = library.import_album(album, lib, "New Artist", "Album One")
    assert result.status == "imported"
    assert (lib / "New Artist" / "Album One" / "01. a.flac").exists()
    assert not (lib / WORKSPACE).exists()


def test_without_cross_folder_links_the_merge_happens_in_place(lib, album, monkeypatch):
    folder = lib / "New Artist" / "Album One"
    folder.mkdir(parents=True)
    (folder / "02. b.flac").write_text("old")
    monkeypatch.setattr(library.os, "link", lambda a, b: (_ for _ in ()).throw(OSError(errno.EXDEV, "cross-device")))
    result = library.merge_album(album, lib, "New Artist", "Album One")
    assert (result.status, result.added) == ("imported", 1)
    assert (folder / "01. a.flac").exists() and (folder / "02. b.flac").read_text() == "old"
    assert not (lib / WORKSPACE).exists()
    assert not any(e.startswith(".") for e in os.listdir(folder))


# -- the rule, checked in the code -------------------------------------------------
DELETING = {"unlink", "rmdir", "rmtree", "remove", "removedirs", "replace", "truncate"}
RENAMING = {"rename", "renames"}


def calls_by_function():
    source = Path(library.__file__).read_text()
    tree_ = ast.parse(source)
    found = []

    def visit(node, where):
        for child in ast.iter_child_nodes(node):
            name = where
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = child.name
            if isinstance(child, ast.Call):
                func = child.func
                attr = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
                found.append((name, attr))
            visit(child, name)

    visit(tree_, "<module>")
    return found, source


def test_only_discard_deletes_anything_in_the_library():
    calls, source = calls_by_function()
    deleting = {(where, attr) for where, attr in calls if attr in DELETING}
    assert deleting == {("discard", "rmdir"), ("discard", "unlink")}
    assert "shutil" not in source


def test_only_the_placing_functions_rename():
    calls, _ = calls_by_function()
    renaming = {where for where, attr in calls if attr in RENAMING}
    assert renaming == {"_move_into_place", "_link_new"}


def test_staging_must_not_be_the_library(lib):
    assert "staging folder is the library folder" in library.library_problem(lib, lib)
    assert library.library_problem(lib, lib.parent) is None
