"""What the routes (routes/) work with: the app's parts, put together once by
create_app (api.py)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Request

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
        """The session a request belongs to; None without one (LOGIN=off)."""
        return self.auth.session(request.cookies.get(COOKIE)) if self.auth.enabled else None

    def signed_in(self, request: Request) -> bool:
        return not self.auth.enabled or self.session(request) is not None

    async def storefront(self) -> str:
        configured = self.get_settings().storefront
        if configured:
            return configured
        regions = await self.wrapper.regions()
        return regions[0] if regions else "us"
