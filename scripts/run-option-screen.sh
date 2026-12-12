#!/usr/bin/env bash
# Entrypoint for a staged container screen. Use a fresh directory per campaign.
set -euo pipefail

if [[ $# -ne 1 || ! "$1" =~ ^[0-9]+$ ]]; then
    echo "usage: $0 LOGICAL_CPU" >&2
    exit 2
fi

cd "$(dirname "$0")"
exec 9>campaign.lock
flock -n 9
if [[ -e campaign.json || -e job-exit ]]; then
    echo "This campaign directory has already been used." >&2
    exit 2
fi

finish() {
    local status="$?"
    printf '%s\n' "$status" > job-exit.tmp
    mv job-exit.tmp job-exit
}
trap finish EXIT

export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 LC_ALL=C
lscpu > platform.txt
lscpu -e=CPU,CORE,SOCKET,NODE > topology.txt
for item in cpu.max cpuset.cpus.effective memory.max; do
    cat "/sys/fs/cgroup/$item" > "$item"
done
taskset -c "$1" python3 -u -m scripts.claasp_bench.option_screen .
