"""Songs on the second disc of an album: their files are numbered by the
position on the whole album, not by the number on the disc."""
import subprocess
import time

import mutagen
import pytest
from fastapi.testclient import TestClient
from mutagen.flac import FLAC
from mutagen.id3 import ID3, TPOS, TRCK
from mutagen.mp4 import MP4

import variants
from calavera import audio
from calavera.catalog import Catalog
from calavera.config import Config
from calavera.db import Database
from calavera_library import folders

SONG = {"id": "22", "name": "In the Air Tonight", "artist": "Phil Collins", "album_artist": "Phil Collins",
        "album": "The Singles", "artists": [], "track_number": 2, "disc_number": 2}
FILE = "19. In the Air Tonight.flac"


def make_audio(path, *codec):
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=0.1", *codec, str(path)], check=True,
    )
    return path


def make_flac(path, disc, track):
    f = FLAC(make_audio(path))
    f["DISCNUMBER"], f["TRACKNUMBER"] = str(disc), str(track)
    f.save()
    return path


@pytest.fixture
def folder(tmp_path):
    folder = tmp_path / "library" / "Phil Collins" / "The Singles"
    folder.mkdir(parents=True)
    make_flac(folder / FILE, 2, 2)
    return folder


def test_disc_and_track_number_are_read_from_every_kind_of_tag(tmp_path):
    assert audio.read_numbers(make_flac(tmp_path / "a.flac", 2, 3)) == (2, 3)
    m4a = MP4(make_audio(tmp_path / "b.m4a", "-c:a", "alac"))
    m4a["disk"], m4a["trkn"] = [(2, 2)], [(3, 13)]
    m4a.save()
    assert audio.read_numbers(tmp_path / "b.m4a") == (2, 3)
    mp3 = tmp_path / "c.mp3"
    mp3.write_bytes((b"\xff\xfb\x90\x00" + bytes(413)) * 20)  # silent MPEG frames
    tags = ID3()
    tags.add(TPOS(encoding=3, text="2/2"))
    tags.add(TRCK(encoding=3, text="3/13"))
    tags.save(mp3)
    assert audio.read_numbers(mp3) == (2, 3)


def test_files_without_usable_numbers(tmp_path):
    path = make_audio(tmp_path / "a.flac")
    assert audio.read_numbers(path) is None
    f = mutagen.File(path)
    f["TRACKNUMBER"] = "4"
    f.save()
    assert audio.read_numbers(path) == (1, 4)
    (tmp_path / "b.flac").write_bytes(b"not audio")
    assert audio.read_numbers(tmp_path / "b.flac") is None


def test_a_song_is_found_by_title_and_tags(folder):
    find = lambda **other: folders.find_song(folder, folders.audio_files(folder), {**SONG, **other})  # noqa: E731
    assert find() == FILE
    assert find(name="Sussudio") is None
    # The same title elsewhere on the album is another song.
    assert find(disc_number=1) is None
    assert find(track_number=3) is None


def test_a_song_of_the_same_name_and_number_on_disc_one_is_not_taken_for_it(folder):
    (folder / FILE).unlink()
    make_flac(folder / "02. In the Air Tonight.flac", 1, 2)
    assert folders.find_song(folder, folders.audio_files(folder), SONG) is None


@pytest.fixture
def http(tmp_path, folder, monkeypatch):
    async def album(self, storefront, album_id, language=""):
        first = {**SONG, "id": "2", "name": "Two Hearts", "disc_number": 1, "position": 2, "available": True}
        return {"id": album_id, "name": "The Singles", "artist": "Phil Collins", "artists": [], "upc": "",
                "tracks": [first, {**SONG, "position": 19, "available": True}]}

    async def search(self, storefront, term, language="", limit=20):
        return {"albums": [], "songs": [dict(SONG)], "artists": []}

    async def song(self, storefront, song_id, language=""):
        return dict(SONG)

    for name, answer in (("album", album), ("search", search), ("song", song)):
        monkeypatch.setattr(Catalog, name, answer)
    for name in ("data", "staging"):
        (tmp_path / name).mkdir()
    config = Config(
        data_dir=tmp_path / "data", staging_dir=tmp_path / "staging",
        static_dir=tmp_path / "none", wrapper_url="http://127.0.0.1:9", supervisor_url="http://127.0.0.1:9",
        control_token_file=tmp_path / "token", amdl_bin="amdl", ffmpeg_bin="ffmpeg", login=False,
    )
    return TestClient(variants.create_app(config, tmp_path / "library"), base_url="http://localhost")


def test_the_album_page_and_search_mark_it(http):
    assert http.put("/api/settings", json={"storefront": "de"}).status_code == 200
    tracks = http.get("/api/catalog/albums/1?sf=de").json()["tracks"]
    assert [t["in_library"] for t in tracks] == [False, True]
    songs = http.get("/api/catalog/search?q=tonight").json()["songs"]
    assert songs[0]["in_library"] == "Phil Collins/The Singles"


def test_it_is_saved_to_a_device_from_the_library(http, tmp_path, folder):
    db = Database(tmp_path / "data" / "calavera.db")
    db.insert_job({
        "id": "song", "url": "https://music.apple.com/de/song/x/22", "kind": "song", "storefront": "de",
        "apple_id": "22", "status": "done", "options": {}, "created_at": time.time(), "finished_at": time.time(),
        "title": SONG["name"], "result": [{"status": "imported", "path": "Phil Collins/The Singles"}],
    })
    db.close()
    r = http.get("/api/jobs/song/download")
    assert r.status_code == 200 and r.content == (folder / FILE).read_bytes()
