#!/usr/bin/env bash
# Run a declarative campaign from the repository.
set -euo pipefail

if [[ "${1:-}" != matrix ]]; then
    echo "usage: $0 matrix MANIFEST ..." >&2
    exit 2
fi

shift
cd "$(dirname "$0")/.."
exec python3 -u -m scripts.claasp_bench.campaign run "$@"
