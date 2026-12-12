#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
exec 9>campaign.lock
flock -n 9
test ! -e campaign.json
finish() { local status=$?; printf '%s\n' "$status" > job-exit.tmp; mv job-exit.tmp job-exit; }
trap finish EXIT
export PYTHONPATH="$PWD:$PWD/python"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 LC_ALL=C
lscpu > platform.txt
lscpu -e=CPU,CORE,SOCKET,NODE > topology.txt
for item in cpu.max cpuset.cpus.effective memory.max; do cat "/sys/fs/cgroup/$item" > "$item"; done
taskset -c 20 python3 -u -m scripts.claasp_bench.balanced_paper . --host-slot "$1"
