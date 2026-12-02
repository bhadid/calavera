from calavera_library.settings import LibrarySettings


def test_defaults():
    s = LibrarySettings()
    assert s.scan_after_import is True and s.keep_files_days == 7
    assert s.flac is True  # the core settings are part of it
