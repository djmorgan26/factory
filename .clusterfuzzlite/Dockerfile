# ClusterFuzzLite build image for the Atheris fuzzers in fuzz/. Pinned by digest;
# Dependabot bumps it (see .github/dependabot.yml).
FROM gcr.io/oss-fuzz-base/base-builder-python:v1@sha256:5867ba493a4b12fc96938a23633fdd347fe06693468abc5f16b5670afe358f3d
COPY . $SRC/factory
WORKDIR $SRC/factory
# compile runs $SRC/build.sh. The steps are in build.py, since the repo keeps no shell scripts.
RUN printf '#!/bin/bash -eu\nexec python3 "$SRC/factory/.clusterfuzzlite/build.py"\n' > $SRC/build.sh
