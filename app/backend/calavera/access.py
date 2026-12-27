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

A reverse proxy can also limit a whole host name to restricted access, by
adding the header X-Calavera-Access to each request it passes on. Such a
request never gets more than restricted access, whatever it signs in with
(see context.py). The header only takes access away, so it does not matter
who sends it: forging it gains nothing.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import HTTPException, Request

PUBLIC = "public"          # also without a session (see PUBLIC_API in api.py)
RESTRICTED = "restricted"  # every session
FULL = "full"              # only sessions with full access

NEEDS_FULL = "This needs full access."

RESTRICTED_HEADER = "x-calavera-access"


def restricted_only(request: Request) -> bool:
    """Whether a request came in where restricted access is the most there
    is. The header's value does not matter: a typo in the proxy's
    configuration must not open full access."""
    return RESTRICTED_HEADER in request.headers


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
