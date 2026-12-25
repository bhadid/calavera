"""Who may use a route.

Two passwords lead to two kinds of session: "full", and "restricted", for
people in the household who may search and download to their device and
nothing else (see auth.py). Every route of the API says who may use it:

    @router.get("/api/jobs")
    @access(RESTRICTED)

`check` runs before every route (api.py makes it a dependency of the whole
app) and refuses a restricted session everything that does not say
RESTRICTED or PUBLIC. So a route where it was forgotten needs full access;
tests/test_restricted.py also fails for it. What a restricted session sees
of what it may use (its own jobs, nothing of the library) is up to the route.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import HTTPException, Request

PUBLIC = "public"          # also without a session (see PUBLIC_API in api.py)
RESTRICTED = "restricted"  # every session
FULL = "full"              # only sessions with full access

NEEDS_FULL = "This needs full access to Calavera."


def access(level: str) -> Callable[[Any], Any]:
    def mark(endpoint: Any) -> Any:
        endpoint.access = level
        return endpoint
    return mark


def level_of(endpoint: Any) -> str | None:
    """What a route's function was marked with, or None."""
    return getattr(endpoint, "access", None)


def check(is_restricted: Callable[[Request], bool]) -> Callable[[Request], Any]:
    async def allowed(request: Request) -> None:
        if level_of(request.scope.get("endpoint")) not in (PUBLIC, RESTRICTED) and is_restricted(request):
            raise HTTPException(403, NEEDS_FULL)
    return allowed
