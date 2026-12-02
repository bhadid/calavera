# Calavera app image: API + job queue + built frontend, with the amdl
# downloader and a static ffmpeg. Two editions are built from it:
#
#   docker build .                        full: with the music library (default)
#   docker build --target kiosk .         kiosk: downloads to the device only;
#                                         the image has no library code at all
#   docker build --target test .          run the backend tests (full)
#   docker build --target test-kiosk .    run them without the library package
#
# Builds with this directory as its only context, also straight from git:
#   docker build https://github.com/bhadid/calavera.git#<tag>:app

ARG PYTHON_VERSION=3.12
ARG NODE_VERSION=22

# --- frontend: build the single-page app -------------------------------------
FROM node:${NODE_VERSION}-alpine AS frontend
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# --- amdl: official release binary, checksum-verified -------------------------
FROM debian:13.8-slim AS amdl
# The pinned amdl release and the SHA-256 of its amdl_linux_amd64. Updating
# them: see README, "Updating the pinned components"
# (.github/scripts/check-upstream.sh reads these two lines).
ARG AMDL_VERSION=v0.1.4
ARG AMDL_SHA256=1a3a4000edd74be98efccf7f611b97d47ef822d8e059805c6aaaef98f0477747
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl \
    && curl -fsSL -o /amdl "https://github.com/zhaarey/apple-music-downloader/releases/download/${AMDL_VERSION}/amdl_linux_amd64" \
    && echo "${AMDL_SHA256}  /amdl" | sha256sum -c - \
    && chmod 755 /amdl

# --- base: Python, tools and the core package (calavera) ---------------------
FROM python:${PYTHON_VERSION}-slim-bookworm AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 HOME=/tmp
RUN apt-get update && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*
# Static ffmpeg 7.1 (pinned by digest): FLAC conversion and audio verification.
COPY --from=mwader/static-ffmpeg@sha256:a8090df5f5608daef387e1b2e93b98aaacb4d92153ad904e7d715c725724fca4 /ffmpeg /usr/local/bin/ffmpeg
COPY --from=amdl /amdl /usr/local/bin/amdl
WORKDIR /app
COPY backend/requirements.txt ./
RUN pip install -r requirements.txt
COPY backend/calavera ./calavera

# --- tests: run the backend test suite at build time ---------------------------
FROM base AS test-base
COPY backend/requirements-dev.txt ./
RUN pip install -r requirements-dev.txt
COPY backend/tests ./tests

# The core alone: proves it runs without calavera_library, which is not
# copied here. Library tests are left out (tests/conftest.py).
FROM test-base AS test-kiosk
ENV CALAVERA_TEST_EDITION=kiosk
RUN python -m pytest -q tests

FROM test-base AS test
COPY backend/calavera_library ./calavera_library
RUN python -m pytest -q tests

# --- kiosk: downloads to the user's device only -----------------------------------
FROM base AS kiosk
COPY --from=frontend /src/dist /app/static
EXPOSE 8080
CMD ["python", "-m", "calavera"]

# --- full: with the music library (the default target) ----------------------------
FROM base AS full
COPY backend/calavera_library ./calavera_library
COPY --from=frontend /src/dist /app/static
EXPOSE 8080
CMD ["python", "-m", "calavera_library"]
