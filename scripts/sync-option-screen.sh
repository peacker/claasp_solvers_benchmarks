#!/usr/bin/env bash
# Copy campaign checkpoints to the client until all trials have finished.
set -euo pipefail

if [[ $# -ne 3 || ! "$1" =~ ^(31092|31096)$ || ! "$2" =~ ^[a-zA-Z0-9._-]+$ ]]; then
    echo "usage: $0 PORT REMOTE_DIRECTORY LOCAL_DIRECTORY" >&2
    exit 2
fi
port="$1"
remote="$2"
destination="$3"
mkdir -p "$destination"
archive=$(mktemp "$destination/.sync.XXXXXX")
trap 'rm -f "$archive"' EXIT
while true; do
    if ssh -o BatchMode=yes -o ConnectTimeout=20 -o IdentitiesOnly=yes \
        -i ~/.ssh/bigapn_hpc_ed25519 -o ControlPath=none -p "$port" \
        ema@ssh.hpc-epyc.org "bash -s -- '$remote'" > "$archive" <<'REMOTE'
set -euo pipefail
cd "$1"
files=()
for file in plan.json campaign.json control-results.json qualification.json platform.txt topology.txt \
    cpu.max cpuset.cpus.effective memory.max checkpoint.json job.log job-exit control; do
    if [[ -e "$file" ]]; then
        files+=("$file")
    fi
done
for directory in runs qualification; do
    if [[ -d "$directory" ]]; then
        while IFS= read -r -d '' record; do
            files+=("${record%/*}")
        done < <(find "$directory" -name result.json -print0)
    fi
done
tar --ignore-failed-read -czf - "${files[@]}"
REMOTE
    then
        tar -xzf "$archive" -C "$destination"
        date -u +'%Y-%m-%dT%H:%M:%SZ' > "$destination/last-synced"
        if [[ -f "$destination/job-exit" ]]; then
            exit "$(cat "$destination/job-exit")"
        fi
    fi
    sleep 900
done
