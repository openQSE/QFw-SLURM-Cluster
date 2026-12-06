# Run the Prefect SQD Closed Loop

Run the [QCSC-Prefect](https://github.com/qiskit-community/qcsc-prefect) SQD workflow on QFw-SLURM. Each differential evolution (DE) iteration launches four walkers, each performing sampling, configuration recovery and SBD diagonalization. Prefect manages the workflow; Slurm schedules the quantum and solver jobs.

## Prerequisites

- A running QFw-SLURM cluster with access to GitHub and PyPI.
- A configured QFw device and credentials for quantum execution.

Run commands from the QFw-SLURM-Cluster repository root unless otherwise indicated. Examples use `user-a` and `slurmctld`.

## 1. Configure and provision the cluster

For simulated quantum execution, follow the [IBM QSA simulator recipe](start-ibm-qsa-sim.md) to configure `ibm-fake-lagos`.

For real quantum execution, update:

- `config/device-access.yaml`: logical device ID, provider backend and capabilities. For `ibm-156-nh`, set `provider-device-id` to the desired IBM backend.
- `config/qpu-users.json`: enabled credentials for the application user and selected device (API key and service CRN for IBM).

Do not commit credentials. Reprovision after changing these files to synchronize them into the containers.

**Optional: enable the Prefect UI.** Append `docker-compose.prefect.yml` to `COMPOSE_FILE` in `.env`, preserving existing entries. For example:

```text
COMPOSE_FILE=docker-compose.yml:docker-compose.telemetry.yml:docker-compose.prefect.yml
```

If the cluster already exists, recreate `slurmctld` before provisioning.

```bash
tools/provision-qfw-cluster.sh
./do_ssh.sh
```

Inside the cluster:

```bash
qfw-site-services start
exit
```

Use the [IBM job recipe](run-ibm-job.md) to test IBM quantum access separately if needed.

## 2. Provision the Prefect environment

For H2 and N2:

```bash
tools/provision-prefect.sh
```

For C2, use the same workflow revision with the additional C2 FCIDUMP:

```bash
QCSC_PREFECT_REPO=https://github.com/shwetasalaria/qcsc-prefect.git \
QCSC_PREFECT_REF=6fc1f3ebbca1ced1fcbdedd5106bad737fac95eb \
tools/provision-prefect.sh
```

Provisioning installs dependencies, builds the native SBD solver and creates the shared workspace at `/workspace/qfw-container-base/qfw-prefect`. Stop any active deployment before reprovisioning and preserve local checkout changes.

The default upstream revision is `95385887afe0ee6e4c02598e4ab74909574315b7`. Newer upstream revisions may have a different repository layout. Reprovisioning from the C2 fork has not yet been tested end to end.

## 3. Start Prefect

```bash
PREFECT_RAY_NUM_CPUS=4 tools/prefect-sqd start
tools/prefect-sqd status
```

Check that the server is healthy and `riken-sqd-de/riken_sqd_de` is listed. `PREFECT_RAY_NUM_CPUS` controls Ray's CPU capacity for the walkers.

If the UI is enabled, open <http://127.0.0.1:4200>. For a remote Docker host, first run locally:

```bash
ssh -L 4200:127.0.0.1:4200 <user>@<remote-host>
```

## 4. Configure workflow blocks

Choose one of the following configurations. The `blocks` command creates the SBD execution and solver blocks, runtime options and the `qfw-runner` block. Do not change blocks during an active run.

### Default configuration

```bash
SBD_SHOTS=500 \
QFW_PREFECT_DEVICE=ibm-fake-lagos \
tools/prefect-sqd blocks
```

This generates a fast, low-accuracy solver configuration at `/workspace/home/user-a/sbd_blocks.toml`.

| Variable | Purpose |
| --- | --- |
| `QFW_PREFECT_DEVICE` | Configured logical QFw device |
| `SBD_SHOTS` | Sampling shots |
| `SBD_ACCOUNT` | Slurm account (default: `qfw-test`) |
| `SBD_PARTITION` | Partition (default: `normal`) |
| `SBD_MPIPROCS` | MPI processes per node (default: 4) |
| `SBD_WALLTIME` | Solver walltime |
| `SBD_WORK_DIR` | Solver job directory |

### Custom configuration

Copy and edit the existing QCSC-Prefect TOML template inside the container:

```bash
docker exec -it -u user-a slurmctld bash
cd /workspace/qfw-container-base/qfw-prefect/qcsc-prefect
cp algorithms/sbd/sbd_blocks.slurm.example.toml "$HOME/sbd_blocks.custom.toml"
vi "$HOME/sbd_blocks.custom.toml"
```

Set the account, partition, paths and solver parameters. Keep the template's block and variable names. See the C2 example below for a validated configuration.

Return to the host and create the blocks:

```bash
exit
SBD_CONFIG=/workspace/home/user-a/sbd_blocks.custom.toml \
QFW_PREFECT_DEVICE=ibm-fake-lagos \
tools/prefect-sqd blocks
```

`SBD_CONFIG` is an absolute, readable path inside the container. It replaces the generated default TOML. Set shots and resource parameters in the custom TOML, and select the appropriate configured device when creating blocks.

## 5. Run the SQD workflow

```text
tools/prefect-sqd run <quantum-source> <SQD-dimension> <DE-iterations>
```

Select a molecular input and sampling source:

| Molecule | FCIDUMP | Sampling source |
| --- | --- | --- |
| H2 | `fcidump_H2_STO3G.txt` | `qfw` (fake Lagos pipe-cleaner) |
| N2 | `fcidump_N2_MO.txt` (default) | `random` or `qfw` |
| C2 | `fcidump_C2_MO.txt` (20 qubits) | `random` or `qfw` |

`random` tests orchestration and classical execution without quantum jobs.
`qfw` submits sampling through the configured QFw device (simulated or real).
`SBD_FCIDUMP` selects an input relative to the QCSC-Prefect checkout.
Each DE iteration launches four walkers.

Before running, create blocks as described in Step 4. For `qfw`, select the
intended device using `QFW_PREFECT_DEVICE`. Block setup also creates a QFw block
for random-source runs. The CLI waits for completion; alternatively, use
**Run → Custom run** in the Prefect UI.

### 5.1 H2: fake-Lagos pipe-cleaner

Configure fake Lagos (Step 1) and create default blocks (Step 4) with
`SBD_SHOTS=500` and `QFW_PREFECT_DEVICE=ibm-fake-lagos`.

```bash
SBD_FCIDUMP=algorithms/sbd/data/fcidump_H2_STO3G.txt \
  tools/prefect-sqd run qfw 10000 1
```

### 5.2 N2

Use the default or custom blocks. For quantum sampling, select your configured
QFw device and desired shot count when creating blocks.

Random sampling:

```bash
tools/prefect-sqd run random 10000 1
```

Quantum sampling:

```bash
tools/prefect-sqd run qfw 10000 1
```

### 5.3 C2 (20 qubits)

C2/STO-3G uses CAS(12,10), with a maximum fixed-spin subspace dimension of 44,100.
Provision the C2-enabled revision (Step 2), then customize the existing TOML
as described in Step 4 using the following validated settings. Adjust the
account, partition and paths for your cluster.

```toml
hpc_target = "slurm"
project = "default"
queue = "normal"
work_dir = "/workspace/home/user-a/sbd_jobs"
sbd_executable = "/workspace/qfw-container-base/qfw-prefect/qcsc-prefect/algorithms/sbd/native/diag"
launcher = "mpirun"
walltime = "00:15:00"
num_nodes = 1
mpiprocs = 4
ompthreads = 1
modules = []
mpi_options = []
command_block_name = "cmd-sbd-diag"
execution_profile_block_name = "exec-sbd-mpi"
hpc_profile_block_name = "hpc-slurm-sbd"
solver_block_name = "davidson-solver"
options_variable_name = "sqd_options"
task_comm_size = 1
adet_comm_size = 2
bdet_comm_size = 2
block = 10
iteration = 5
tolerance = 0.00001
carryover_ratio = 0.1
solver_mode = "cpu"
shots = 100000
```

Resource settings are per walker. `iteration` is the Davidson solver limit,
not the DE iteration count. Use `mpirun` on the container testbed because its
`srun` did not establish an MPI communicator; use the site-supported launcher
elsewhere.

Create custom blocks (example device shown):

```bash
SBD_CONFIG=/workspace/home/user-a/sbd_blocks.custom.toml \
QFW_PREFECT_DEVICE=ibm-156-nh \
tools/prefect-sqd blocks
```

Random sampling:

```bash
SBD_FCIDUMP=algorithms/sbd/data/fcidump_C2_MO.txt \
  tools/prefect-sqd run random 10000 1
```

Quantum sampling:

```bash
SBD_FCIDUMP=algorithms/sbd/data/fcidump_C2_MO.txt \
  tools/prefect-sqd run qfw 10000 1
```

Recreate blocks first if switching devices.

Optional full-subspace reference check:

```bash
SBD_FCIDUMP=algorithms/sbd/data/fcidump_C2_MO.txt \
tools/prefect-sqd run random 44100 1
```

| Random-source result | Total energy (Ha) |
| --- | ---: |
| D = 10,000 (best walker) | -74.664418 |
| D = 44,100 (full space) | -74.690211 |
| Independent singlet FCI reference | -74.690211 |

The tested full-space run used five DE iterations; the one-iteration command is a shorter reference check.

**Validation:** Random-source C2 runs passed on the container testbed. C2
quantum execution and Janus resource placement remain untested.

## 6. Monitor execution

Active and completed Slurm jobs:

```bash
docker exec slurmctld squeue -u user-a
docker exec slurmctld sacct -u user-a -X \
  --format=JobID,JobName%20,State,ExitCode,Elapsed,NodeList
```

Inspect walker energies and execution metrics in the `sqd-telemetry` artifact in the Prefect UI. Solver scripts and output are in the configured `work_dir` (default `/workspace/home/user-a/sbd_jobs/`). The deployment log is `/workspace/home/user-a/sbd-deploy.log`.

## 7. Stop Prefect

```bash
tools/prefect-sqd stop
```

The shared workspace, blocks and run history are retained.

## How it works

With `quantum_source=qfw`, Prefect submits sampling as a Slurm job using `run_sampler_job()`. The sampler runs under `qfw-srun`, obtains the device target through QPM telemetry, transpiles and executes the circuit, and returns counts to the walker. The walker continues with configuration recovery and Slurm-based SBD diagonalization.

The provisioning script installs `qfw_sampler.py` and `qfw_slurm_sampler.py` under the workspace `bin/` directory. `QFW_SLURM_BIN` selects this directory. For IBM/QRMI devices, ensure `run_circuit`, `get_backend_info`, `get_task_timing` and `get_task_metadata` capabilities are enabled. Other devices must provide the target needed for transpilation.

See the [upstream tutorial at the pinned revision](https://github.com/qiskit-community/qcsc-prefect/blob/95385887afe0ee6e4c02598e4ab74909574315b7/docs/tutorials/run_sbd_closed_loop_workflow_qfw-slurm.md) for workflow details. Dependency overrides and build steps are documented in `tools/provision-prefect.sh`.
