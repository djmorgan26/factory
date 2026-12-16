#!/bin/bash -eu
# ClusterFuzzLite's required entry point. It runs only inside the Linux build image.
#
# The image's Python is older than the package asks for, so the package goes on the
# bundler's path instead of being installed. Runtime dependencies are pinned by hash:
# regenerate requirements.txt with the uv command at its top.
pip3 install --require-hashes --no-deps --only-binary=:all: -r .clusterfuzzlite/requirements.txt

for fuzzer in fuzz/fuzz_*.py; do
  name=$(basename "$fuzzer" .py)
  compile_python_fuzzer "$fuzzer" --paths "$SRC/factory/src"
  zip -j -q "$OUT/${name}_seed_corpus.zip" "fuzz/corpus/$name"/*
done
