from calavera_library.settings import LibrarySettings


def test_defaults():
    s = LibrarySettings()
    assert s.scan_after_import is True and s.keep_files_days == 7
    assert s.flac is True  # the core settings are part of it


def test_the_librarys_settings_are_saved_through_the_api(tmp_path):
    from test_api_guard import make

    http = make(tmp_path)
    r = http.put("/api/settings", json={"keep_files_days": 3, "scan_after_import": False})
    assert r.status_code == 200
    saved = http.get("/api/settings").json()
    assert saved["settings"]["keep_files_days"] == 3 and saved["settings"]["scan_after_import"] is False
    assert saved["defaults"]["keep_files_days"] == 7
    assert http.put("/api/settings", json={"keep_files_days": 99}).status_code == 422
