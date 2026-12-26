# Pi on top of the sandbox image. Versions come from factory.toml.
ARG SANDBOX_IMAGE
ARG NODE_IMAGE
FROM ${NODE_IMAGE} AS pi
ARG PI_VERSION
# The certificate is mounted only for this step, and only behind a TLS-inspecting proxy.
RUN --mount=type=secret,id=ca,target=/run/ca.pem \
    if [ -f /run/ca.pem ]; then export NODE_EXTRA_CA_CERTS=/run/ca.pem; fi; \
    npm install --global --ignore-scripts --no-audit --no-fund \
      "@earendil-works/pi-coding-agent@${PI_VERSION}"

FROM ${SANDBOX_IMAGE}
COPY --from=pi /usr/local/bin/node /usr/local/bin/node
COPY --from=pi /usr/local/lib/node_modules/@earendil-works /opt/pi/@earendil-works
