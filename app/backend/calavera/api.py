"""HTTP API and static frontend.

All routes live under /api and return JSON. Errors use the shape
`{"error": "<message for the user>"}`. Live updates are pushed over
Server-Sent Events at /api/events.

The routes are in routes/, one module per area; this module puts the app
together, guards every request and serves the page. With the music library
(`library`, see extension.py) its routes and marks are added; without it,
Calavera downloads to the user's device only.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.types import Scope

from . import __version__
from .access import NEEDS_FULL, PUBLIC, RESTRICTED, access, check
from .auth import Auth
from .catalog import Catalog
from .config import LOCAL_HOSTS, Config, host_name, is_ip
from .config import load as load_config
from .context import Context
from .db import Database
from .extension import Library
from .jobs import JobManager
from .proxy import ProxyHeaders
from .routes import auth as auth_routes
from .routes import catalog as catalog_routes
from .routes import jobs as job_routes
from .routes import settings as settings_routes
from .settings import Settings
from .wrapper import WrapperClient

# Request bodies are small JSON documents; anything larger is refused before
# it is read.
MAX_BODY_BYTES = 64 * 1024

# The page may load its own files and album artwork from Apple's CDN, nothing
# else, and may not be embedded in another site.
CONTENT_SECURITY_POLICY = "; ".join([
    "default-src 'self'",
    "img-src 'self' https://*.mzstatic.com data:",
    "style-src 'self' 'unsafe-inline'",  # React sets inline style attributes
    "script-src 'self'",
    "connect-src 'self'",
    "frame-ancestors 'none'",
    "base-uri 'self'",
    "form-action 'self'",
])

# Without a session, only these of the API answer: enough to load the page
# and sign in. The page itself (index.html, /assets) is public too; it holds
# nothing but the app.
PUBLIC_API = {"/api/health", "/api/auth", "/api/auth/login", "/api/auth/setup", "/api/auth/setup-code"}


class HashedAssets(StaticFiles):
    """The built frontend's /assets: every name there changes with its content
    (vite.config.ts), so a browser may keep a file for good."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


def create_app(config: Config | None = None, library: Library | None = None) -> FastAPI:
    """The app. `library`: the music library (calavera_library), or None
    to download to the user's device only."""
    config = config or load_config()
    db = Database(config.db_path)
    catalog = Catalog()
    wrapper = WrapperClient(config.wrapper_url, config.supervisor_url, config.control_token_file)
    settings_model = library.settings_model if library else Settings
    auth = Auth(db, enabled=config.login, env_password=config.password, env_restricted=config.restricted_password)

    def get_settings() -> Settings:
        return settings_model(**(db.get_kv(settings_routes.SETTINGS_KEY) or {}))

    if library:
        jobs = library.make_jobs(config, db, catalog, wrapper, get_settings)
    else:
        jobs = JobManager(config, db, catalog, wrapper, get_settings)
    ctx = Context(
        config=config, db=db, auth=auth, catalog=catalog, wrapper=wrapper, jobs=jobs, library=library,
        settings_model=settings_model, get_settings=get_settings,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        auth.start()
        jobs.start()
        if library:
            library.start()
        yield
        await jobs.stop()
        if library:
            await library.stop()
        await catalog.close()
        await wrapper.close()
        db.close()

    # The API explorer is off unless asked for: it loads its scripts from a
    # CDN, so its page cannot have the Content-Security-Policy.
    docs = config.api_docs
    app = FastAPI(
        title="Calavera", version=__version__, lifespan=lifespan, redoc_url=None,
        docs_url="/api/docs" if docs else None, openapi_url="/api/openapi.json" if docs else None,
        dependencies=[Depends(check(ctx.is_restricted))],
    )
    allowed_hosts = {host_name(h) for h in (*LOCAL_HOSTS, *config.allowed_hosts)}

    # -- errors and request guard ------------------------------------------------
    def error(status: int, message: str) -> JSONResponse:
        return JSONResponse({"error": message}, status_code=status)

    @app.exception_handler(HTTPException)
    async def _http_error(_request: Request, exc: HTTPException):
        return error(exc.status_code, str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_request: Request, exc: RequestValidationError):
        first = exc.errors()[0] if exc.errors() else {}
        field = ".".join(str(p) for p in first.get("loc", ()) if p != "body")
        return error(422, f"Invalid request: {field}: {first.get('msg', 'invalid value')}".replace(": :", ":"))

    def guarded(request: Request) -> Response | None:
        """A refusal for a request that may not reach the app, or None."""
        # Without these checks any web page open in the user's browser could
        # use it (and with the login off, or before it: the whole UI). A page
        # on another site is refused by the Origin check, and its requests
        # carry no session cookie (SameSite=Strict). A page that rebinds its
        # own domain to this address (DNS rebinding) passes the Origin check,
        # as both headers then name its domain; it is refused by the Host
        # check. Then: the login, for the API.
        host = host_name(request.headers.get("host", ""))
        if host not in allowed_hosts and not is_ip(host):
            return PlainTextResponse(
                f"Calavera does not answer to the host name {host!r}. If that is how you reach it, add it to "
                "ALLOWED_HOSTS in .env and run: docker compose up -d", status_code=421)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin and urlparse(origin).netloc != request.headers.get("host"):
                return error(403, "Cross-site request refused.")
            length = request.headers.get("content-length")
            if "chunked" in request.headers.get("transfer-encoding", "").lower():
                return error(411, "The request needs a Content-Length.")
            if length and (not length.isdigit() or int(length) > MAX_BODY_BYTES):
                return error(413, "The request is too large.")
        path = request.url.path
        if (path == "/api" or path.startswith("/api/")) and path not in PUBLIC_API and not ctx.signed_in(request):
            # `login`: Calavera's own login; a 401 from a proxy in front lacks it.
            return JSONResponse({"error": "Sign in again.", "login": True}, status_code=401)
        # The API explorer is not one of the routes `check` runs before.
        if docs and path.startswith(("/api/docs", "/api/openapi")) and ctx.is_restricted(request):
            return error(403, NEEDS_FULL)
        return None

    @app.middleware("http")
    async def _same_origin_only(request: Request, call_next):
        response = guarded(request) or await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        if not (docs and request.url.path.startswith("/api/docs")):
            response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
        return response

    # Added last, so it runs first.
    app.add_middleware(ProxyHeaders, trusted=config.trusted_proxies)

    # -- routes --------------------------------------------------------------------
    if library:
        library.add_routes(app)
    for area in (auth_routes, settings_routes, job_routes, catalog_routes):
        app.include_router(area.routes(ctx))

    # -- frontend ----------------------------------------------------------------
    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "DELETE"], include_in_schema=False)
    @access(RESTRICTED)
    async def _unknown_api(rest: str):
        raise HTTPException(404, "No such API endpoint.")

    if config.static_dir.is_dir():
        app.mount("/assets", HashedAssets(directory=config.static_dir / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        @access(PUBLIC)
        async def _frontend(path: str):
            # Single-page app: real files are served as-is, every other path
            # gets index.html and is routed in the browser. Outside /assets
            # names do not change with the content, so the browser must ask
            # each time whether there is a new version.
            candidate = (config.static_dir / path).resolve()
            if path and candidate.is_file() and config.static_dir.resolve() in candidate.parents:
                return FileResponse(candidate, headers={"Cache-Control": "no-cache"})
            return FileResponse(config.static_dir / "index.html", headers={"Cache-Control": "no-cache"})

    return app
