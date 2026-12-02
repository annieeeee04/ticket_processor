"""Build the Lambda package: backend/dist/lambda.zip.

    uv run python scripts/build_lambda.py --version 0.4.0 --commit abc1234

Installs only the runtime dependencies (no dev or train groups) as Linux x86_64 wheels for
Python 3.12, so it builds the same package on a Mac or in CI, then adds the app, migrations,
the seed data and build.json (the version /api/health reports).
"""

import argparse
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
REPO = BACKEND.parent
OUT = BACKEND / "dist"
BUILD = OUT / "lambda"
ZIP = OUT / "lambda.zip"
SKIP = {"__pycache__", "tests", "test"}


def run(*cmd: str) -> str:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, cwd=BACKEND).stdout


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True)
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()

    shutil.rmtree(OUT, ignore_errors=True)
    BUILD.mkdir(parents=True)

    requirements = OUT / "requirements.txt"
    requirements.write_text(
        run(
            "uv",
            "export",
            "--locked",
            "--no-dev",
            "--no-default-groups",
            "--no-hashes",
            "--format",
            "requirements-txt",
        )
    )
    run(
        "uv", "pip", "install",
        "--requirements", str(requirements),
        "--target", str(BUILD),
        "--python-platform", "x86_64-manylinux2014",
        "--python-version", "3.12",
        "--only-binary", ":all:",
    )  # fmt: skip
    # boto3 comes with the Lambda runtime; don't ship a second copy.
    for extra in ("boto3", "botocore"):
        shutil.rmtree(BUILD / extra, ignore_errors=True)

    shutil.copytree(BACKEND / "app", BUILD / "app", ignore=shutil.ignore_patterns(*SKIP))
    shutil.copytree(BACKEND / "migrations", BUILD / "migrations", ignore=shutil.ignore_patterns(*SKIP))
    shutil.copytree(REPO / "seed", BUILD / "seed")
    shutil.copy(BACKEND / "alembic.ini", BUILD / "alembic.ini")
    shutil.copy(BACKEND / "index.py", BUILD / "index.py")
    (BUILD / "build.json").write_text(json.dumps({"version": args.version, "commit": args.commit[:7]}))

    with zipfile.ZipFile(ZIP, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(BUILD.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                z.write(path, path.relative_to(BUILD))
    size = ZIP.stat().st_size / 1e6
    print(f"{ZIP} ({size:.1f} MB)")
    if size > 50:
        sys.exit("Over Lambda's 50 MB direct-upload limit")


if __name__ == "__main__":
    main()
