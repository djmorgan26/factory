# Sandbox image. factory builds it on first use and tags it with a hash of this
# folder's inputs, so a change here rebuilds it.
#
# The base is pinned by digest on the FROM line below, where Dependabot bumps it.
# sandbox.base_image in factory.toml swaps in another image.
ARG BASE_IMAGE=pinned-base
FROM ghcr.io/astral-sh/uv:0.13.16-python3.13-trixie-slim@sha256:ad12de099cb6fbf8dcc656b201ea7d6817989b6378142f525be2cbe60b630a33 AS pinned-base
FROM ${BASE_IMAGE}

# git is not pinned to a version: Debian removes superseded versions from its
# mirrors, so a pin breaks the build at the next security fix. The base digest fixes
# the Debian release; apt installs that release's current, patched git.
RUN apt-get update \
 && apt-get install -y --no-install-recommends git \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 1000 agent \
 && mkdir /work && chown agent:agent /work

# Python comes from the image, packages from allowlisted indexes only.
ENV UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    UV_CACHE_DIR=/tmp/uv-cache \
    HOME=/tmp \
    PYTHONDONTWRITEBYTECODE=1

COPY egress_proxy.py /opt/factory/egress_proxy.py

USER agent
WORKDIR /work
