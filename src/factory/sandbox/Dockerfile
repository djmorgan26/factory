# Sandbox image. factory builds it on first use and tags it with a hash of this
# folder's inputs, so a change here rebuilds it. The base comes from factory.toml.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}

# A base image that already has git (behind a firewall, say) needs no package mirror.
RUN { command -v git > /dev/null \
   || { apt-get update \
     && apt-get install -y --no-install-recommends git \
     && rm -rf /var/lib/apt/lists/*; }; } \
 && useradd --create-home --non-unique --uid 1000 agent \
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
