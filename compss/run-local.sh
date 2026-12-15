#!/usr/bin/env bash
# Run a COMPSs example as a test user, wait for it and show the result.
set -euo pipefail
usage='Usage: run-local.sh hello|chemistry|sqd [h2|h4|he2] [--trace]   (prepare first with setup-local.sh)'
case "${1:-}" in
    hello) batch=hello/hello.sbatch ;;
    chemistry) batch=chemistry/chemistry-nwqsim.sbatch ;;
    sqd) batch=sqd/sqd.sbatch ;;
    --help) echo "${usage}"; exit 0 ;;
    *) echo "${usage}" >&2; exit 2 ;;
esac
name=$1
shift
sqd_case=h2
if [[ ${name} == sqd ]]; then
    case "${1:-}" in
        h2|h4|he2) sqd_case=$1; shift ;;
    esac
fi
case "${1:-}" in
    '') tracing='' ;;
    --trace) tracing=1 ;;
    *) echo "${usage}" >&2; exit 2 ;;
esac
script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
cluster_root=$(cd "${script_dir}/.." && pwd)
source "${cluster_root}/qfw-install.env"
app_user=${QFW_USER:-user-a}
[[ ${app_user} != root ]] || { echo 'Use a provisioned non-root user' >&2; exit 2; }

if [[ ${name} == sqd ]] && ! docker exec slurmctld test -x \
    /workspace/qfw-container-base/streamflow-sqd/source/algorithms/sbd/native/diag; then
    echo 'The sqd example uses streamflow/sqd'"'"'s environment and SBD; run ./streamflow/sqd/setup-local.sh first' >&2
    exit 2
fi
if [[ ${name} == chemistry && ! -f ${script_dir}/chemistry/chemistry_he/puccd.py ]]; then
    echo 'The chemistry example needs chemistry_he, which ./compss/setup-local.sh fetches' >&2
    exit 2
fi
batch=/workspace/qfw-container-base/compss-examples/${batch}
if ! docker exec slurmctld test -f "${batch}"; then
    echo 'Prepare the cluster first: ./compss/setup-local.sh' >&2
    exit 2
fi
if [[ -n ${tracing} ]] && ! docker exec slurmctld test -x /opt/COMPSs/Dependencies/extrae/bin/mpi2prv; then
    echo 'This image has no Extrae; build it with ./do_configure.sh --with-compss-tracing' >&2
    exit 2
fi
login_home=$(docker exec slurmctld getent passwd "${app_user}" | cut -d: -f6)
[[ ${login_home} == /workspace/home/* ]] || { echo 'User needs a shared home' >&2; exit 2; }
host_home=${QFW_CONTAINER_BASE}/home/${login_home#/workspace/home/}

# COMPSs workers from a job that was cancelled can stay behind and break the next
# one. No job is running, so nothing here is in use.
if [[ -z $(docker exec slurmctld squeue --noheader --user "${app_user}") ]]; then
    for node in c1 c2 c3; do
        docker exec "${node}" pkill -9 -u "${app_user}" -f 'COMPSs|compss' 2>/dev/null || true
    done
fi

echo "Running the ${name} example; this waits until the job ends"
# A login shell applies the test user's QFw profile.
status=0
job=$(docker exec --user "${app_user}" --workdir "${login_home}" \
    --env "HOME=${login_home}" --env "COMPSS_TRACING=${tracing}" \
    --env "SQD_CASE=${sqd_case}" slurmctld \
    bash -lc 'sbatch --parsable --wait "$1"' _ "${batch}") || status=$?
job=${job%%;*}
[[ ${job} =~ ^[0-9]+$ ]] || { echo "Submission failed: ${job}" >&2; exit 1; }
output=${host_home}/compss-${name}-${job}.out
echo "Job ${job}: exit status ${status}"
if [[ ${status} -ne 0 ]]; then
    tail -n 40 "${output}" >&2 || true
    echo "Output:  ${output}" >&2
    exit 1
fi
grep -hE '^hello: |^sqd: |FMO-VQE energy' "${output}" | sed -E 's/^(hello|sqd): //'
echo "Output:  ${output}"
if [[ -f ${output%.out}.json ]]; then
    echo "Results: ${output%.out}.json"
else
    for result in "${output%.out}"-*/result.json; do
        latest_result=${result}
    done
    if [[ -f ${latest_result:-} ]]; then
        echo "Results: ${latest_result}"
    fi
fi
for graph in "${host_home}/.qfw-compss/${job}"-*/.COMPSs/"${job}"/monitor/complete_graph.dot; do
    latest_graph=${graph}
done
echo "Graph:   ${latest_graph}"
if [[ -n ${tracing} ]]; then
    echo "Trace:   ${latest_graph%/monitor/complete_graph.dot}/trace/trace.prv"
fi
