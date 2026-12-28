#!/usr/bin/env bash
# Test one built image the way the projects use it.
#   tests/run.sh eda valentas/hardware-eda:dev
# Runs as root (local use) and as an unknown user (docker run --user), side by side.
set -euo pipefail
name=$1 image=$2
here=$(cd "$(dirname "$0")" && pwd)
tests="test_common test_${name}"
[[ $name != eda ]] || tests+=" test_board"
logs=$(mktemp -d)
trap 'rm -rf "$logs"' EXIT

pids=()
for uid in 0 12345; do
    docker run --rm --user "$uid:$uid" --tmpfs /work:mode=1777,exec -v "$here:/tests:ro" "$image" \
        "PYTHONPATH=/tests python3 -m unittest -v ${tests}" > "$logs/$uid" 2>&1 &
    pids+=($!)
done
# `bash -l` must find the same python.
# shellcheck disable=SC2016
docker run --rm --entrypoint /bin/bash "$image" -lc '[[ $(command -v python3) == /opt/venv/bin/python3 ]]'

failed=0
for pid in "${pids[@]}"; do wait "$pid" || failed=1; done
for uid in 0 12345; do
    echo "== ${image} as user ${uid}"
    cat "$logs/$uid"
done
exit "$failed"
