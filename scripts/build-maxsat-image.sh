#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

image=${MAXSAT_IMAGE:-claasp-bench-maxsat:mse2026-amd64}
archive_dir=${MAXSAT_ARCHIVE_DIR:-"${XDG_CACHE_HOME:-$HOME/.cache}/claasp-bench-maxsat/21358014"}
mkdir -p "$archive_dir"
cp docker/maxsat/SHA256SUMS "$archive_dir/"
while read -r checksum name; do
    if ! (cd "$archive_dir" && printf '%s  %s\n' "$checksum" "$name" | shasum -a 256 -c --status); then
        curl --fail --location --retry 3 --silent --show-error \
            "https://zenodo.org/api/records/21358014/files/$name/content" -o "$archive_dir/$name"
    fi
done < docker/maxsat/SHA256SUMS
(cd "$archive_dir" && shasum -a 256 -c SHA256SUMS)

set --
if [[ -n ${MAXSAT_BASE_IMAGE:-} ]]; then
    set -- --build-arg "BASE_IMAGE=$MAXSAT_BASE_IMAGE"
fi
docker buildx build --load --platform linux/amd64 --build-context "archives=$archive_dir" \
    "$@" --tag "$image" --file docker/maxsat/Dockerfile docker/maxsat
