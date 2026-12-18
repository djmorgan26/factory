"""ClusterFuzzLite build: bundle each Atheris fuzzer in fuzz/ with its seed corpus.

Runs only inside the Linux build image (see Dockerfile), whose compile step calls it.
"""

import os
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    # The image's Python is older than the package asks for, so the package goes on the
    # bundler's path instead of being installed. Regenerate requirements.txt with the uv
    # command at its top; every file is pinned by hash.
    requirements = ROOT / ".clusterfuzzlite" / "requirements.txt"
    pip = [sys.executable, "-m", "pip", "install", "--require-hashes", "--no-deps"]
    subprocess.run([*pip, "--only-binary=:all:", "-r", str(requirements)], check=True)

    out = Path(os.environ["OUT"])
    for fuzzer in sorted((ROOT / "fuzz").glob("fuzz_*.py")):
        subprocess.run(
            ["compile_python_fuzzer", str(fuzzer), "--paths", str(ROOT / "src")], check=True
        )
        with zipfile.ZipFile(out / f"{fuzzer.stem}_seed_corpus.zip", "w") as seeds:
            for seed in sorted((ROOT / "fuzz" / "corpus" / fuzzer.stem).iterdir()):
                seeds.write(seed, seed.name)


if __name__ == "__main__":
    main()
