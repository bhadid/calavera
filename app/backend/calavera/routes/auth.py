"""Calavera's own login: see calavera/auth.py."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..access import FULL, PUBLIC, RESTRICTED, access, restricted_only
from ..auth import COOKIE, SESSION_SECONDS, AuthError, device_name, label
from ..context import Context
from ..proxy import client_key


class Password(BaseModel):
    password: str = Field(min_length=1, max_length=1024)


class SetupCode(BaseModel):
    code: str = Field(min_length=1, max_length=20)


class Setup(Password):
    code: str = Field(min_length=1, max_length=20)


class NewPassword(BaseModel):
    current: str = Field(min_length=1, max_length=1024)
    new: str = Field(min_length=1, max_length=1024)


class ChosenPassword(BaseModel):
    password: str = Field(min_length=1, max_length=1024)


class SessionName(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    person: str | None = Field(default=None, max_length=200)


class Person(BaseModel):
    name: str = Field(min_length=1, max_length=200)


def routes(ctx: Context) -> APIRouter:
    router = APIRouter()
    auth, jobs, get_settings = ctx.auth, ctx.jobs, ctx.get_settings

    def client(request: Request) -> str:
        return client_key(request.client.host if request.client else None)

    def device(request: Request) -> str:
        return device_name(request.headers.get("user-agent", ""))

    def with_session(request: Request, token: str, body: dict | None = None) -> JSONResponse:
        response = JSONResponse(body or {"ok": True})
        secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"
        response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, path="/", httponly=True, samesite="strict", secure=secure)
        return response

    async def not_restricted_only(request: Request) -> None:
        """The first password is not chosen where only restricted access is allowed."""
        if restricted_only(request):
            raise HTTPException(404, "No such API endpoint.")

    @router.get("/api/auth")
    @access(PUBLIC)
    async def auth_state(request: Request):
        token = request.cookies.get(COOKIE)
        state = await asyncio.to_thread(auth.state, token, restricted_only(request))
        # The name and accent of this Calavera, for the sign-in page and the browser tab.
        settings = get_settings()
        state["name"] = settings.name
        state["accent"] = settings.accent
        # Each page load renews the cookie, so it lasts as long as the session.
        if auth.enabled and state["signed_in"] and token:
            return with_session(request, token, state)
        return state

    @router.post("/api/auth/setup", dependencies=[Depends(not_restricted_only)])
    @access(PUBLIC)
    async def auth_setup(request: Request, body: Setup):
        try:
            token = await asyncio.to_thread(auth.setup, body.code, body.password, client(request), device(request))
        except AuthError as e:
            raise HTTPException(e.status, str(e)) from e
        return with_session(request, token)

    @router.post("/api/auth/setup-code", dependencies=[Depends(not_restricted_only)])
    @access(PUBLIC)
    async def auth_setup_code(request: Request, body: SetupCode):
        try:
            await asyncio.to_thread(auth.check_setup_code, body.code, client(request))
        except AuthError as e:
            raise HTTPException(e.status, str(e)) from e
        return {"ok": True}

    @router.post("/api/auth/login")
    @access(PUBLIC)
    async def auth_login(request: Request, body: Password):
        try:
            token = await asyncio.to_thread(
                auth.login, body.password, client(request), device(request), restricted_only(request))
        except AuthError as e:
            raise HTTPException(e.status, str(e)) from e
        return with_session(request, token)

    @router.post("/api/auth/logout")
    @access(RESTRICTED)
    async def auth_logout(request: Request):
        await asyncio.to_thread(auth.end_session, request.cookies.get(COOKIE))
        jobs.sessions_ended()
        response = JSONResponse({"ok": True})
        response.delete_cookie(COOKIE, path="/")
        return response

    @router.put("/api/auth/person")
    @access(RESTRICTED)
    async def set_person(request: Request, body: Person):
        """Whose browser this is: asked once, with restricted access only."""
        try:
            session = auth.set_person(request.cookies.get(COOKIE), body.name)
        except AuthError as e:
            raise HTTPException(e.status, str(e)) from e
        jobs.session_renamed(session["id"], label(session))
        return {"name": session["person"]}

    @router.post("/api/auth/password")
    @access(FULL)
    async def auth_password(request: Request, body: NewPassword):
        try:
            await asyncio.to_thread(auth.change_password, body.current, body.new, request.cookies.get(COOKIE), client(request))
        except AuthError as e:
            raise HTTPException(e.status, str(e)) from e
        jobs.sessions_ended()
        return {"ok": True}

    # -- the password for restricted access -----------------------------------------
    @router.get("/api/auth/restricted")
    @access(FULL)
    async def restricted_state():
        return auth.restricted_state()

    @router.put("/api/auth/restricted")
    @access(FULL)
    async def set_restricted(body: ChosenPassword):
        try:
            await asyncio.to_thread(auth.set_restricted_password, body.password)
        except AuthError as e:
            raise HTTPException(e.status, str(e)) from e
        jobs.sessions_ended()
        return auth.restricted_state()

    @router.delete("/api/auth/restricted")
    @access(FULL)
    async def remove_restricted():
        try:
            auth.remove_restricted_password()
        except AuthError as e:
            raise HTTPException(e.status, str(e)) from e
        jobs.sessions_ended()
        return auth.restricted_state()

    # -- the signed-in browsers ----------------------------------------------------
    @router.get("/api/auth/sessions")
    @access(FULL)
    async def list_sessions(request: Request):
        """The signed-in browsers, this one first. None with LOGIN=off."""
        return {"sessions": auth.sessions(request.cookies.get(COOKIE)) if auth.enabled else []}

    @router.put("/api/auth/sessions/{session_id}")
    @access(FULL)
    async def rename_session(session_id: str, body: SessionName):
        try:
            session = auth.rename_session(session_id, body.name, body.person)
        except AuthError as e:
            raise HTTPException(e.status, str(e)) from e
        jobs.session_renamed(session_id, label(session))
        return {"name": session["name"], "person": session["person"]}

    @router.delete("/api/auth/sessions/{session_id}")
    @access(FULL)
    async def end_session(session_id: str):
        try:
            auth.end_session_by_id(session_id)
        except AuthError as e:
            raise HTTPException(e.status, str(e)) from e
        jobs.sessions_ended()
        return {"ok": True}

    @router.delete("/api/auth/sessions")
    @access(FULL)
    async def end_other_sessions(request: Request):
        """Signs out every browser but this one."""
        ended = auth.end_other_sessions(request.cookies.get(COOKIE))
        jobs.sessions_ended()
        return {"ended": ended}

    return router
