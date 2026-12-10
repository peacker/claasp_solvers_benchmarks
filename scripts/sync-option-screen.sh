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
transport="ssh -o BatchMode=yes -o ConnectTimeout=20 -o IdentitiesOnly=yes -i ~/.ssh/bigapn_hpc_ed25519 -o ControlPath=none -p $port"
while true; do
    if rsync -a --partial -e "$transport" --include='*/' \
        --include='/plan.json' --include='/campaign.json' --include='/control-results.json' \
        --include='/platform.txt' --include='/topology.txt' --include='/cpu.max' \
        --include='/cpuset.cpus.effective' --include='/memory.max' \
        --include='/checkpoint.json' --include='/job.log' --include='/job-exit' \
        --include='/runs/**' --include='/control/**' --exclude='*' \
        "ema@ssh.hpc-epyc.org:$remote/" "$destination/"; then
        date -u +'%Y-%m-%dT%H:%M:%SZ' > "$destination/last-synced"
        if [[ -f "$destination/job-exit" ]]; then
            exit "$(cat "$destination/job-exit")"
        fi
    fi
    sleep 900
done
