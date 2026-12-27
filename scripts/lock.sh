#!/bin/sh
# Resolve requirements/*.in into fully pinned, hashed requirements/*.txt for amd64 and arm64.
#   scripts/lock.sh            keep existing pins, apply changes made in *.in
#   scripts/lock.sh --upgrade  also move indirect dependencies to their newest versions
# Releases younger than 7 days are skipped, so a hijacked upload has time to be noticed.
set -eu
cd "$(dirname "$0")/.."
UV_IMAGE=ghcr.io/astral-sh/uv:0.14.0-python3.13-trixie-slim@sha256:c6596cb2d83b5631eadfed47fc0e764ff04410627982464a773739d93a8a23a6
for name in eda cad firmware; do
    docker run --rm -v "$PWD:/repo" -w /repo "$UV_IMAGE" uv pip compile \
        --universal --python-version 3.13 --no-python-downloads \
        --exclude-newer "7 days" --generate-hashes --no-header --quiet "$@" \
        --output-file "requirements/$name.txt" "requirements/$name.in"
done
