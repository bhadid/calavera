"""Search, albums and artists in Apple's catalogue."""
from __future__ import annotations

import asyncio
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from .. import urls
from ..access import FULL, RESTRICTED, access
from ..catalog import GROUPS, CatalogError, NotInCatalog
from ..context import Context
from ..memory import ALBUM, ARTIST, QUALITY, SEARCH, STOREFRONTS, Memory
from ..naming import folder_name

# An album page checks at most this many of the album's artists for whether
# Apple leaves the album out of their releases (each costs a few requests).
MAX_ARTISTS_CHECKED = 3


def catalog_id(value: str) -> bool:
    """Whether `value` looks like an Apple catalogue id: ASCII digits only."""
    return value.isascii() and value.isdigit() and len(value) <= 20


def routes(ctx: Context) -> APIRouter:
    router = APIRouter()
    catalog = ctx.catalog
    get_settings, storefront = ctx.get_settings, ctx.storefront
    memory = Memory()

    # With the library, answers are marked with what it has; that is worked
    # out on every request, also for answers from the memory. A restricted
    # session gets none of it: as if there were no library.
    async def mark_owned(request: Request, albums: list[dict]) -> None:
        if library := ctx.library_for(request):
            await asyncio.to_thread(library.annotate_albums, albums)

    async def remembered(key: tuple, lifetime: float, fetch, fresh: bool) -> tuple:
        """A catalogue answer from the memory or from Apple; see memory.py.
        Also returns since when the answer is old, if Apple could not be
        reached, else None."""
        try:
            return await memory.get(key, lifetime, fetch, fresh)
        except CatalogError as e:
            raise HTTPException(502, str(e)) from e

    @router.get("/api/catalog/storefronts")
    @access(FULL)
    async def catalog_storefronts():
        """Apple's stores and the languages each offers, for the Account page."""
        stores, stale = await remembered(("storefronts",), STOREFRONTS, catalog.storefronts, False)
        return {"storefronts": stores, "stale_since": stale}

    @router.get("/api/catalog/search")
    @access(RESTRICTED)
    async def catalog_search(request: Request, q: str, fresh: bool = False):
        term = q.strip()
        if len(term) < 2:
            raise HTTPException(422, "Type at least two characters.")
        language = get_settings().language

        async def find() -> dict:
            # A pasted Apple Music link is resolved instead of searched for.
            try:
                parsed = urls.parse(term)
            except urls.UnsupportedUrl:
                return await catalog.search(await storefront(), term, language)
            if parsed.kind == "album":
                return {"albums": [await catalog.album(parsed.storefront, parsed.apple_id, language)], "songs": [], "artists": []}
            return {"albums": [], "songs": [await catalog.song(parsed.storefront, parsed.apple_id, language)], "artists": []}

        results, results["stale_since"] = await remembered(("search", await storefront(), language, term), SEARCH, find, fresh)
        await mark_owned(request, results["albums"])
        if library := ctx.library_for(request):
            await asyncio.to_thread(library.annotate_songs, results["songs"])
        return results

    def check_album(album_id: str, sf: str) -> None:
        if not catalog_id(album_id) or (sf and not (len(sf) == 2 and sf.isalpha())):
            raise HTTPException(422, "Not a valid album reference.")

    def check_artist(artist_id: str) -> None:
        # Ids go into the address of Apple's API; only digits may.
        if not catalog_id(artist_id):
            raise HTTPException(422, "Not a valid artist reference.")

    async def album_answer(album_id: str, sf: str, fresh: bool = False) -> dict:
        """An album from the memory or from Apple, with `stale_since` and
        the `storefront` it was looked up in."""
        check_album(album_id, sf)
        store, language = sf.lower() or await storefront(), get_settings().language
        album, album["stale_since"] = await remembered(
            ("album", store, language, album_id), ALBUM, lambda: catalog.album(store, album_id, language), fresh
        )
        album["storefront"] = store
        return album

    @router.get("/api/catalog/albums/{album_id}/other-release")
    @access(RESTRICTED)
    async def catalog_album_other_release(album_id: str, sf: str = ""):
        """Whether Apple leaves the album out of its grouping of the releases
        of any of the album's artists (`other_release`). Asked for after the
        album page is shown: it takes a few requests per artist, remembered
        like an artist page, and none when that artist's pages were just
        seen. An artist Apple cannot be asked about now is left out."""
        album = await album_answer(album_id, sf)
        for artist in (album.get("artists") or [])[:MAX_ARTISTS_CHECKED]:
            try:
                answer, _ = await outside_grouping(album["storefront"], artist["id"])
            except HTTPException:
                continue
            if any(a.get("id") == album_id for a in answer["items"]):
                return {"other_release": True}
        return {"other_release": False}

    @router.get("/api/catalog/albums/{album_id}")
    @access(RESTRICTED)
    async def catalog_album(request: Request, album_id: str, sf: str = "", fresh: bool = False):
        """An album with its tracks, each marked as available or not and as
        already in the library or not, and the album's folder in the library
        (`library_path`, existing or not), and whether an existing folder
        holds this edition (`edition`). `sf` is the store code of the link."""
        album = await album_answer(album_id, sf, fresh)
        await mark_owned(request, [album])
        if library := ctx.library_for(request):
            await asyncio.to_thread(library.annotate_album, album)
        return album

    @router.get("/api/catalog/albums/{album_id}/cover/{file_name}")
    @access(RESTRICTED)
    async def catalog_album_cover(album_id: str, file_name: str, sf: str = ""):
        """The album's cover at its largest. It comes through Calavera so
        that saving it suggests "Artist - Album.jpg" instead of Apple's
        "3000x3000bb.jpg": the browser takes the name from the end of the
        address (`file_name`, not used here) or from Content-Disposition."""
        album = await album_answer(album_id, sf)
        try:
            image, kind = await catalog.cover(album["artwork"])
        except NotInCatalog as e:
            raise HTTPException(404, str(e)) from e
        except CatalogError as e:
            raise HTTPException(502, str(e)) from e
        name = folder_name(f"{album['artist']} - {album['name']}") + ".jpg"
        return Response(image, media_type=kind, headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(name)}",
            "Cache-Control": "private, max-age=86400",
        })

    @router.get("/api/catalog/albums/{album_id}/quality")
    @access(RESTRICTED)
    async def catalog_album_quality(album_id: str, sf: str = "", fresh: bool = False):
        """The lossless quality the album is offered in:
        `{"quality": {"bit_depth", "sample_rate_min", "sample_rate_max"}}`,
        or null if unknown. The two rates differ for a hi-res album whose
        exact rate is not known."""
        check_album(album_id, sf)
        store = sf.lower() or await storefront()
        quality, _ = await remembered(("quality", store, album_id), QUALITY, lambda: catalog.album_quality(store, album_id), fresh)
        return {"quality": quality}

    @router.get("/api/catalog/artists/{artist_id}")
    @access(RESTRICTED)
    async def catalog_artist(request: Request, artist_id: str, fresh: bool = False):
        """An artist with the first releases of each group (`shelves`)."""
        check_artist(artist_id)
        store, language = await storefront(), get_settings().language
        artist, artist["stale_since"] = await remembered(
            ("artist", store, language, artist_id), ARTIST, lambda: catalog.artist(store, artist_id, language), fresh
        )
        await mark_owned(request, [a for shelf in artist["shelves"] for a in shelf["items"]])
        return artist

    @router.get("/api/catalog/artists/{artist_id}/groups/{group}")
    @access(RESTRICTED)
    async def catalog_artist_group(request: Request, artist_id: str, group: str, offset: int = 0, fresh: bool = False):
        """One page of an artist's group, or of all their releases newest
        first (`all`): `items`, and `next`, the offset of the following page
        or null."""
        check_artist(artist_id)
        if (group != "all" and group not in GROUPS.values()) or not 0 <= offset <= 10_000:
            raise HTTPException(404, "No such group.")
        store, language = await storefront(), get_settings().language
        page, page["stale_since"] = await remembered(
            ("artist-group", store, language, artist_id, group, offset), ARTIST,
            lambda: catalog.artist_group(store, artist_id, group, offset, language), fresh,
        )
        await mark_owned(request, page["items"])
        return page

    async def outside_grouping(store: str, artist_id: str, fresh: bool = False) -> tuple:
        """The releases Apple lists for an artist outside its own grouping,
        remembered like an artist page; with since when the answer is old."""
        language = get_settings().language

        async def others() -> dict:
            artist = await catalog.artist_albums(store, artist_id, language)
            return {"items": [a for a in artist["albums"] if not a["grouped"]], "more": artist["more"]}

        return await remembered(("artist-others", store, language, artist_id), ARTIST, others, fresh)

    @router.get("/api/catalog/artists/{artist_id}/others")
    @access(RESTRICTED)
    async def catalog_artist_others(request: Request, artist_id: str, fresh: bool = False):
        """The releases Apple lists for the artist outside its own grouping,
        each with the `group` it belongs to. Takes a few requests: every page
        of the full list and of the grouping."""
        check_artist(artist_id)
        answer, answer["stale_since"] = await outside_grouping(await storefront(), artist_id, fresh)
        await mark_owned(request, answer["items"])
        return answer

    return router
