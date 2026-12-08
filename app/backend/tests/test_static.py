"""Serving the built frontend: only /assets may be cached without asking."""
from fastapi.testclient import TestClient

from calavera import api
from calavera.config import Config

import variants

IMMUTABLE = "public, max-age=31536000, immutable"


def make(tmp_path):
    for name in ("data", "staging", "library", "static/assets"):
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
    (tmp_path / "static/index.html").write_text("<!doctype html>")
    (tmp_path / "static/robots.txt").write_text("User-agent: *")
    (tmp_path / "static/assets/theme-0a1b2c3d.js").write_text("// theme")
    config = Config(
        data_dir=tmp_path / "data", staging_dir=tmp_path / "staging",
        static_dir=tmp_path / "static", wrapper_url="http://127.0.0.1:9", supervisor_url="http://127.0.0.1:9",
        control_token_file=tmp_path / "token", amdl_bin="amdl", ffmpeg_bin="ffmpeg", login=False,
    )
    return TestClient(variants.create_app(config, tmp_path / "library"), base_url="http://localhost")


def test_hashed_assets_are_kept_for_good(tmp_path):
    r = make(tmp_path).get("/assets/theme-0a1b2c3d.js")
    assert r.text == "// theme" and r.headers["cache-control"] == IMMUTABLE


def test_a_missing_asset_is_not_cached(tmp_path):
    r = make(tmp_path).get("/assets/theme-ffffffff.js")
    assert r.status_code == 404 and r.headers.get("cache-control") != IMMUTABLE


def test_the_page_is_checked_for_a_new_version(tmp_path):
    http = make(tmp_path)
    for path in ("/", "/settings"):
        r = http.get(path)
        assert r.text == "<!doctype html>" and r.headers["cache-control"] == "no-cache", path


def test_other_files_at_the_root_are_checked_too(tmp_path):
    r = make(tmp_path).get("/robots.txt")
    assert r.text == "User-agent: *" and r.headers["cache-control"] == "no-cache"
