# Browsers plus what the browser probes need. Built once on the machine that runs the tests,
# because the test cluster has no internet. The project's own tests go in last.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
ARG PLAYWRIGHT
ARG AXE
ARG NPM_REGISTRY
# The certificate is mounted only for this step, and only behind a TLS-inspecting proxy.
RUN --mount=type=secret,id=ca,target=/run/ca.pem \
    if [ -f /run/ca.pem ]; then export NODE_EXTRA_CA_CERTS=/run/ca.pem; fi; \
    npm install --prefix /probe --ignore-scripts --no-audit --no-fund --registry "${NPM_REGISTRY}" \
      "@playwright/test@${PLAYWRIGHT}" "axe-core@${AXE}"
COPY *.mjs /probe/browser/
COPY tests /probe/tests
WORKDIR /probe
