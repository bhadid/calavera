"""Health and status, the settings, and the Apple account."""
from __future__ import annotations

import asyncio
import shutil

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError

from .. import __version__
from ..access import FULL, PUBLIC, RESTRICTED, access, restricted_only
from ..context import Context
from ..settings import FileChoices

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
    @access(PUBLIC)
    async def health(request: Request):
        return {"status": "ok"} if restricted_only(request) else {"status": "ok", "version": __version__}

    @router.get("/api/status")
    @access(RESTRICTED)
    async def status(request: Request):
        try:
            du = shutil.disk_usage(config.staging_dir)
            staging = {"free_bytes": du.free, "total_bytes": du.total}
        except OSError:
            staging = {"free_bytes": None, "total_bytes": None}
        session = ctx.session(request)
        settings = get_settings()
        # When downloads are deleted, for the Queue's countdowns.
        keep = {"hours": settings.keep_ready_hours, "after_download": settings.delete_after_download,
                "days": getattr(settings, "keep_files_days", None)}
        # What files are like, for those who may choose their own (FileChoices).
        files = settings.model_dump(include=set(FileChoices.model_fields))
        described = {"id": session["id"], "name": session["name"], "access": session["access"]} if session else None
        wrapper_state = await wrapper.status()
        # The log has a route of its own.
        del wrapper_state["log_tail"]
        if ctx.is_restricted(request):
            # Only what search and downloads need: whether they work, not why
            # not, and nothing about the account, the library or the disks.
            return {
                "version": __version__, "in_memory": config.data_dir is None, "session": described, "keep": keep,
                "files": files,
                "wrapper": {
                    "reachable": wrapper_state["reachable"], "phase": wrapper_state["phase"], "ready": wrapper_state["ready"],
                    "session": wrapper_state["session"], "regions": [], "problem": None,
                    "login": {"state": "idle", "message": "", "twofa_deadline": None},
                    "auth": {"ok": bool(wrapper_state["auth"].get("ok", True)), "problem": None, "since": None},
                },
                "library": None, "staging": {"free_bytes": None, "total_bytes": None}, "storefront": await storefront(),
            }
        extra = await asyncio.to_thread(library.status) if library else {"library": None, "staging": {}}
        return {
            "version": __version__,
            "in_memory": config.data_dir is None,
            # This browser's sign-in; null with LOGIN=off.
            "session": described,
            "keep": keep,
            "files": files,
            "wrapper": wrapper_state,
            "library": extra["library"],
            "staging": {**staging, **extra["staging"]},
            "storefront": await storefront(),
        }

    # -- settings ----------------------------------------------------------------
    @router.get("/api/settings")
    @access(FULL)
    async def read_settings():
        return {"settings": get_settings().model_dump(), "defaults": settings_model().model_dump()}

    @router.put("/api/settings")
    @access(FULL)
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
    @router.get("/api/account/log")
    @access(FULL)
    async def account_log():
        """The wrapper's last log lines, without secrets (see the supervisor)."""
        return {"lines": (await wrapper.status())["log_tail"]}

    @router.post("/api/account/login")
    @access(FULL)
    async def account_login(body: Login):
        # The password is forwarded to the wrapper container and not kept here.
        status_code, payload = await wrapper.login(body.email, body.password)
        if status_code >= 400:
            raise HTTPException(status_code, payload.get("error", "The sign-in could not be started."))
        return {"ok": True}

    @router.post("/api/account/code")
    @access(FULL)
    async def account_code(body: Code):
        status_code, payload = await wrapper.submit_code(body.code)
        if status_code >= 400:
            raise HTTPException(status_code, payload.get("error", "The code could not be submitted."))
        return {"ok": True}

    @router.post("/api/account/logout")
    @access(FULL)
    async def account_logout():
        """Delete the Apple session from the wrapper."""
        if db.list_jobs(["running"]):
            raise HTTPException(409, "A download is running. Cancel it or let it finish, then sign out.")
        status_code, payload = await wrapper.sign_out()
        if status_code >= 400:
            raise HTTPException(status_code, payload.get("error", "Signing out did not work."))
        return {"ok": True}

    return router
