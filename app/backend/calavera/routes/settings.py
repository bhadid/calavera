"""Health and status, the settings, and the Apple account."""
from __future__ import annotations

import asyncio
import shutil

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError

from .. import __version__
from ..context import Context

SETTINGS_KEY = "settings"


class Login(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)


class Code(BaseModel):
    code: str = Field(pattern=r"^\d{6}$")


def routes(ctx: Context) -> APIRouter:
    router = APIRouter()
    config, db, wrapper, library = ctx.config, ctx.db, ctx.wrapper, ctx.library
    settings_model, get_settings, storefront = ctx.settings_model, ctx.get_settings, ctx.storefront

    # -- status ------------------------------------------------------------------
    @router.get("/api/health")
    async def health():
        return {"status": "ok", "version": __version__}

    @router.get("/api/status")
    async def status(request: Request):
        try:
            du = shutil.disk_usage(config.staging_dir)
            staging = {"free_bytes": du.free, "total_bytes": du.total}
        except OSError:
            staging = {"free_bytes": None, "total_bytes": None}
        session = ctx.session(request)
        extra = await asyncio.to_thread(library.status) if library else {"library": None, "staging": {}}
        return {
            "version": __version__,
            "in_memory": config.data_dir is None,
            # This browser's sign-in; null with LOGIN=off.
            "session": {"id": session["id"], "name": session["name"]} if session else None,
            "wrapper": await wrapper.status(),
            "library": extra["library"],
            "staging": {**staging, **extra["staging"]},
            "storefront": await storefront(),
        }

    # -- settings ----------------------------------------------------------------
    @router.get("/api/settings")
    async def read_settings():
        return {"settings": get_settings().model_dump(), "defaults": settings_model().model_dump()}

    @router.put("/api/settings")
    async def write_settings(request: Request):
        try:
            body = await request.json()
            updated = settings_model(**{**get_settings().model_dump(), **(body if isinstance(body, dict) else {})})
        except ValidationError as e:
            first = e.errors()[0]
            raise HTTPException(422, f"{'.'.join(str(p) for p in first['loc'])}: {first['msg']}") from e
        except ValueError as e:
            raise HTTPException(400, "The request body is not valid JSON.") from e
        db.set_kv(SETTINGS_KEY, updated.model_dump())
        return {"settings": updated.model_dump()}

    # -- Apple account -----------------------------------------------------------
    @router.post("/api/account/login")
    async def account_login(body: Login):
        # The password is forwarded to the wrapper container and not kept here.
        status_code, payload = await wrapper.login(body.email, body.password)
        if status_code >= 400:
            raise HTTPException(status_code, payload.get("error", "The sign-in could not be started."))
        return {"ok": True}

    @router.post("/api/account/code")
    async def account_code(body: Code):
        status_code, payload = await wrapper.submit_code(body.code)
        if status_code >= 400:
            raise HTTPException(status_code, payload.get("error", "The code could not be submitted."))
        return {"ok": True}

    return router
