#!/bin/bash
#
# Closed-loop SQD on COMPSs: streamflow/sqd's stages as COMPSs tasks in one
# allocation, sampling through QFw on the site NWQ-Sim QPM. One node runs the
# COMPSs master and the QFw gateway, the other two the tasks.
#
# SQD_CASE picks the molecule:
#   h2   H2/STO-3G, 4 qubits, 4 walkers (streamflow/sqd's default)
#   h4   linear H4/STO-3G, 8 qubits, 8 walkers (streamflow/sqd's larger case)
#   he2  He2, the He4 FMO dimer fragment He1-4.FCIDUMP-2-1, 20 qubits, 4
#        walkers, with the Tierkreis demo's sqd_he2_input.json settings
# SQD_NO_GATEWAY=1, to compare, gives each task its own defw-python instead
# of the job's QFw gateway.
#
#SBATCH --job-name=compss-sqd
#SBATCH --account=qfw-test
#SBATCH --partition=normal
#SBATCH --nodes=3
#SBATCH --ntasks-per-node=1
#SBATCH --time=00:30:00
#SBATCH --output=compss-sqd-%j.out
# One circuit per walker per iteration; the bounds cover the largest case.
#SBATCH --qpu=nwqsim
#SBATCH --workload-kind=hybrid
#SBATCH --circ-count=64
#SBATCH --max-qubits=20
#SBATCH --max-depth=5000
#SBATCH --max-shots=4096

export QFW_SHARED_ROOT=${QFW_SHARED_ROOT:-/workspace/qfw-container-base}
# streamflow/sqd/setup-local.sh installs the application environment and SBD.
sqd=${QFW_SHARED_ROOT}/streamflow-sqd
app=${QFW_SHARED_ROOT}/compss-examples/sqd
case ${SQD_CASE:-h2} in
	h2) fcidump=${sqd}/data/h2.FCIDUMP; settings=${sqd}/settings.json ;;
	h4) fcidump=${sqd}/data/h4.FCIDUMP; settings=${sqd}/settings-h4.json ;;
	he2) fcidump=${QFW_SHARED_ROOT}/compss-examples/chemistry/chemistry_he/He4/He1-4.FCIDUMP-2-1
		settings=${app}/settings-he2.json ;;
	*) echo "Unknown SQD_CASE ${SQD_CASE}" >&2; exit 2 ;;
esac

# The numerical libraries get one thread each, as in streamflow/sqd: COMPSs
# already runs four tasks per worker.
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1

source "${QFW_INSTALL_PREFIX:-/opt/openqse/qfw}/bin/qfw-activate" \
	--venv "${QFW_VENV:-/opt/openqse/qfw-venv}"
set -euo pipefail

# Job IDs restart when the cluster is rebuilt, so the time keeps the name new.
run=${PWD}/compss-sqd-${SLURM_JOB_ID}-$(date +%Y%m%dT%H%M%S)
mkdir "${run}"
# The exact answer in this basis, to compare SQD against.
"${sqd}/application/bin/python" "${sqd}/reference.py" "${fcidump}" > "${run}/reference.json"

qfw-setup --site-config "${QFW_SITE_CONFIG:-/etc/openqse/qfw/site.yaml}"
trap 'qfw-teardown || true' EXIT

# Tasks import ffsim, PySCF and qiskit-addon-sqd from the application
# environment, and the stages from sqd.py next to sqd_compss.py, a copy of
# streamflow/sqd's. run-local.sh --trace sets COMPSS_TRACING.
qfw-compss-launch ${COMPSS_TRACING:+--tracing} ${SQD_NO_GATEWAY:+--no-gateway} \
	--pythonpath "${app}" \
	--pythonpath "${sqd}/application/lib/python3.12/site-packages" \
	--launch-option=--graph=true \
	--launch-option=--summary \
	"${app}/sqd_compss.py" \
	--fcidump "${fcidump}" --config "${settings}" \
	--solver "${sqd}/source/algorithms/sbd/native/diag" \
	--workdir "${run}/work" --reference "${run}/reference.json" \
	--output "${run}/result.json"
