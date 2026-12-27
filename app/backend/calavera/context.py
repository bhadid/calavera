"""What the routes (routes/) work with: the app's parts, put together once by
create_app (api.py)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from fastapi import HTTPException, Request

from .access import FULL, restricted_only
from .auth import COOKIE, Auth
from .catalog import Catalog
from .config import Config
from .db import Database
from .extension import Library
from .jobs import JobManager
from .settings import Settings
from .wrapper import WrapperClient


@dataclass(frozen=True)
class Context:
    config: Config
    db: Database
    auth: Auth
    catalog: Catalog
    wrapper: WrapperClient
    jobs: JobManager
    library: Library | None
    settings_model: type[Settings]
    get_settings: Callable[[], Settings]

    def session(self, request: Request) -> dict | None:
        """The session a request belongs to; None without one (LOGIN=off).
        Where only restricted access is allowed, a full session is none."""
        if not self.auth.enabled:
            return None
        return self.auth.session(request.cookies.get(COOKIE), restricted_only(request))

    def signed_in(self, request: Request) -> bool:
        if not self.auth.enabled:  # everyone has full access, so nobody has restricted access
            return not restricted_only(request)
        return self.session(request) is not None

    def restricted_id(self, request: Request) -> str | None:
        """The session's id if it has restricted access, else None. Anything
        that is not known to have full access counts as restricted."""
        if not self.auth.enabled and not restricted_only(request):
            return None
        session = self.session(request)
        if not session:  # it ended while the request was on its way
            raise HTTPException(401, "Sign in again.")
        return None if session["access"] == FULL else session["id"]

    def is_restricted(self, request: Request) -> bool:
        return self.restricted_id(request) is not None

    def library_for(self, request: Request) -> Library | None:
        """The library, if this session may know about it."""
        return self.library if self.library and not self.is_restricted(request) else None

    async def storefront(self) -> str:
        configured = self.get_settings().storefront
        if configured:
            return configured
        regions = await self.wrapper.regions()
        return regions[0] if regions else "us"
