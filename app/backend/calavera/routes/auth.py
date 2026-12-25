"""Calavera's own login: see calavera/auth.py."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..auth import COOKIE, SESSION_SECONDS, AuthError
from ..context import Context


class Password(BaseModel):
    password: str = Field(min_length=1, max_length=1024)


class SetupCode(BaseModel):
    code: str = Field(min_length=1, max_length=20)


class Setup(Password):
    code: str = Field(min_length=1, max_length=20)


class NewPassword(BaseModel):
    current: str = Field(min_length=1, max_length=1024)
    new: str = Field(min_length=1, max_length=1024)


def routes(ctx: Context) -> APIRouter:
    router = APIRouter()
    auth, get_settings = ctx.auth, ctx.get_settings

    def client(request: Request) -> str:
        return request.client.host if request.client else "?"

    def with_session(request: Request, token: str, body: dict | None = None) -> JSONResponse:
        response = JSONResponse(body or {"ok": True})
        secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"
        response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, path="/", httponly=True, samesite="strict", secure=secure)
        return response

    @router.get("/api/auth")
    async def auth_state(request: Request):
        token = request.cookies.get(COOKIE)
        state = await asyncio.to_thread(auth.state, token)
        # The name and accent of this Calavera, for the sign-in page and the browser tab.
        settings = get_settings()
        state["name"] = settings.name
        state["accent"] = settings.accent
        # Each page load renews the cookie, so it lasts as long as the session.
        if auth.enabled and state["signed_in"] and token:
            return with_session(request, token, state)
        return state

    @router.post("/api/auth/setup")
    async def auth_setup(request: Request, body: Setup):
        try:
            token = await asyncio.to_thread(auth.setup, body.code, body.password, client(request))
        except AuthError as e:
            raise HTTPException(e.status, str(e)) from e
        return with_session(request, token)

    @router.post("/api/auth/setup-code")
    async def auth_setup_code(request: Request, body: SetupCode):
        try:
            await asyncio.to_thread(auth.check_setup_code, body.code, client(request))
        except AuthError as e:
            raise HTTPException(e.status, str(e)) from e
        return {"ok": True}

    @router.post("/api/auth/login")
    async def auth_login(request: Request, body: Password):
        try:
            token = await asyncio.to_thread(auth.login, body.password, client(request))
        except AuthError as e:
            raise HTTPException(e.status, str(e)) from e
        return with_session(request, token)

    @router.post("/api/auth/logout")
    async def auth_logout(request: Request):
        await asyncio.to_thread(auth.end_session, request.cookies.get(COOKIE))
        response = JSONResponse({"ok": True})
        response.delete_cookie(COOKIE, path="/")
        return response

    @router.post("/api/auth/password")
    async def auth_password(request: Request, body: NewPassword):
        try:
            await asyncio.to_thread(auth.change_password, body.current, body.new, request.cookies.get(COOKIE), client(request))
        except AuthError as e:
            raise HTTPException(e.status, str(e)) from e
        return {"ok": True}

    return router
