"""The catalogue routes with their memory, against a stand-in for Apple."""
import pytest
from fastapi.testclient import TestClient

from calavera import api
from calavera.catalog import Catalog, CatalogError
from calavera.config import Config

import variants


@pytest.fixture
def apple(monkeypatch):
    """Counts what is asked of Apple; set `down` to make it unreachable."""
    state = {"asked": 0, "down": False}

    async def artist(self, storefront, artist_id, language=""):
        state["asked"] += 1
        if state["down"]:
            raise CatalogError("Apple Music asked for a pause.")
        album = {"id": "1", "name": "Album", "artist": "Artist", "artists": [], "single": False, "release_date": "2020"}
        shelf = {"group": "albums", "items": [album], "more": False}
        return {"id": artist_id, "name": "Artist", "artwork": "", "url": "", "shelves": [shelf]}

    async def artist_albums(self, storefront, artist_id, language=""):
        state["asked"] += 1
        if state["down"]:
            raise CatalogError("Apple Music asked for a pause.")
        grouped = {"id": "1", "name": "Album", "artist": "Artist", "grouped": True}
        other = {"id": "2", "name": "Album", "artist": "Artist", "grouped": False, "group": "albums", "other_release": True}
        return {"id": artist_id, "name": "Artist", "albums": [grouped, other], "more": False}

    async def album(self, storefront, album_id, language=""):
        state["asked"] += 1
        return {"id": album_id, "name": "While(1<2)", "artist": "deadmau5", "artists": state.get("artists", []),
                "artwork": state.get("artwork", "https://is1.mzstatic.com/a.jpg/600x600bb.jpg")}

    async def cover(self, url):
        state["cover"] = url
        return b"jpeg", "image/jpeg"

    monkeypatch.setattr(Catalog, "artist", artist)
    monkeypatch.setattr(Catalog, "album", album)
    monkeypatch.setattr(Catalog, "cover", cover)
    monkeypatch.setattr(Catalog, "artist_albums", artist_albums)
    return state


@pytest.fixture
def client(tmp_path):
    for name in ("data", "staging", "library/Someone"):
        (tmp_path / name).mkdir(parents=True)
    config = Config(
        data_dir=tmp_path / "data", staging_dir=tmp_path / "staging",
        static_dir=tmp_path / "none", wrapper_url="http://127.0.0.1:9", supervisor_url="http://127.0.0.1:9",
        control_token_file=tmp_path / "token", amdl_bin="amdl", ffmpeg_bin="ffmpeg", login=False,
    )
    client = TestClient(variants.create_app(config, tmp_path / "library"), base_url="http://localhost")
    assert client.put("/api/settings", json={"storefront": "de"}).status_code == 200
    return client, tmp_path / "library"


def test_an_artist_page_is_asked_of_apple_once_and_again_when_fresh(apple, client):
    http, _ = client
    first = http.get("/api/catalog/artists/7").json()
    assert first["stale_since"] is None and apple["asked"] == 1
    assert http.get("/api/catalog/artists/7").json() == first and apple["asked"] == 1
    http.get("/api/catalog/artists/7?fresh=1")
    assert apple["asked"] == 2


@pytest.mark.library
def test_in_library_is_worked_out_anew_for_a_remembered_answer(apple, client):
    http, library = client
    assert http.get("/api/catalog/artists/7").json()["shelves"][0]["items"][0]["in_library"] is None
    (library / "Artist" / "Album").mkdir(parents=True)
    assert http.get("/api/catalog/artists/7").json()["shelves"][0]["items"][0]["in_library"] == "Artist/Album"
    assert apple["asked"] == 1


def test_when_apple_cannot_be_reached_the_old_answer_comes_with_its_time(apple, client):
    http, _ = client
    http.get("/api/catalog/artists/7")
    apple["down"] = True
    again = http.get("/api/catalog/artists/7?fresh=1")
    assert again.status_code == 200 and again.json()["stale_since"] > 0 and again.json()["name"] == "Artist"
    # Nothing remembered for this one: the error is shown.
    other = http.get("/api/catalog/artists/8")
    assert other.status_code == 502 and "pause" in other.json()["error"]


def test_others_are_only_the_releases_outside_apples_grouping(apple, client):
    http, _ = client
    answer = http.get("/api/catalog/artists/7/others").json()
    assert [a["id"] for a in answer["items"]] == ["2"] and answer["more"] is False


def test_an_album_page_learns_whether_it_is_an_other_release(apple, client):
    http, _ = client
    apple["artists"] = [{"id": "7", "name": "Artist"}]
    assert http.get("/api/catalog/albums/2/other-release?sf=de").json() == {"other_release": True}
    assert http.get("/api/catalog/albums/1/other-release?sf=de").json() == {"other_release": False}
    # Album 1 was asked of Apple once more; the artist's releases were remembered.
    asked = apple["asked"]
    http.get("/api/catalog/albums/2/other-release?sf=de")
    assert apple["asked"] == asked


def test_an_album_without_artists_is_no_other_release_and_asks_nothing_more(apple, client):
    http, _ = client
    assert http.get("/api/catalog/albums/2/other-release?sf=de").json() == {"other_release": False}
    assert apple["asked"] == 1  # the album only


def test_an_artist_apple_cannot_be_asked_about_is_left_out(apple, client):
    http, _ = client
    apple["artists"] = [{"id": "7", "name": "Artist"}]
    apple["down"] = True  # for the artist's releases; the stand-in still answers for the album
    assert http.get("/api/catalog/albums/2/other-release?sf=de").json() == {"other_release": False}


def test_an_unknown_group_is_not_asked_of_apple(apple, client):
    http, _ = client
    assert http.get("/api/catalog/artists/7/groups/bootlegs").status_code == 404
    assert http.get("/api/catalog/artists/7/groups/all?offset=20000").status_code == 404
    assert http.get("/api/catalog/artists/7/groups/singles?offset=-1").status_code == 404
    assert apple["asked"] == 0


def test_a_cover_is_saved_under_the_artist_and_album_name(apple, client):
    http, _ = client
    answer = http.get("/api/catalog/albums/5/cover/anything.jpg?sf=de")
    assert answer.status_code == 200 and answer.content == b"jpeg" and answer.headers["content-type"] == "image/jpeg"
    assert answer.headers["content-disposition"] == "inline; filename*=UTF-8''deadmau5%20-%20While%281_2%29.jpg"
    assert apple["cover"] == "https://is1.mzstatic.com/a.jpg/600x600bb.jpg"


def test_a_cover_of_no_album_is_not_asked_for(apple, client):
    http, _ = client
    assert http.get("/api/catalog/albums/abc/cover/x.jpg").status_code == 422
    assert "cover" not in apple


@pytest.mark.library
def test_a_song_in_search_is_marked_when_its_albums_folder_has_it(apple, client, monkeypatch):
    http, library = client

    async def search(self, storefront, term, language="", limit=20):
        song = {"id": "9", "name": "Boui", "artist": "Monstergetdown", "album_artist": "deadmau5",
                "album": "mau5ville: Level 2 - EP", "track_number": 8, "disc_number": 1, "artists": []}
        other = {**song, "id": "10", "name": "Sunlight", "track_number": 7}
        return {"albums": [], "songs": [song, other], "artists": []}

    monkeypatch.setattr(Catalog, "search", search)
    folder = library / "deadmau5" / "mau5ville_ Level 2 - EP"
    folder.mkdir(parents=True)
    (folder / "08. Boui.flac").write_bytes(b"x")
    songs = http.get("/api/catalog/search?q=boui").json()["songs"]
    assert [s["in_library"] for s in songs] == ["deadmau5/mau5ville_ Level 2 - EP", None]
