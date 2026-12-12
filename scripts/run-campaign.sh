#!/usr/bin/env bash
# Run a repository manifest or launch a prepared Linux campaign capsule.
set -euo pipefail

usage() {
    echo "usage: $0 {matrix MANIFEST ...|option-screen CPU|balanced-paper HOST_SLOT|socket-option-portfolio}" >&2
    exit 2
}

mode="${1:-}"
case "$mode" in
    matrix)
        shift
        cd "$(dirname "$0")/.."
        exec python3 -u -m scripts.claasp_bench.campaign run "$@"
        ;;
    option-screen)
        [[ $# -eq 2 && "$2" =~ ^[0-9]+$ ]] || usage
        command=(taskset -c "$2" python3 -u -m scripts.claasp_bench.option_screen .)
        ;;
    balanced-paper)
        [[ $# -eq 2 && "$2" =~ ^[13]$ ]] || usage
        command=(taskset -c 20 python3 -u -m scripts.claasp_bench.balanced_paper . --host-slot "$2")
        ;;
    socket-option-portfolio)
        [[ $# -eq 1 ]] || usage
        command=(python3 -u -m scripts.claasp_bench.socket_option_portfolio .)
        ;;
    *) usage ;;
esac

cd "$(dirname "$0")"
exec 9>campaign.lock
flock -n 9
if [[ -e campaign.json || -e job-exit ]]; then
    echo "This campaign directory has already been used." >&2
    exit 2
fi

finish() {
    local status=$?
    printf '%s\n' "$status" > job-exit.tmp
    mv job-exit.tmp job-exit
}
trap finish EXIT

if [[ "$mode" == balanced-paper ]]; then
    export PYTHONPATH="$PWD:$PWD/python"
fi
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 LC_ALL=C
lscpu > platform.txt
lscpu -e=CPU,CORE,SOCKET,NODE > topology.txt
for item in cpu.max cpuset.cpus.effective memory.max; do
    cat "/sys/fs/cgroup/$item" > "$item"
done
"${command[@]}"
