# Run the Prefect SQD Closed Loop

Run the [QCSC-Prefect](https://github.com/qiskit-community/qcsc-prefect) SQD workflow on QFw-SLURM. Each differential evolution (DE) iteration launches a configurable number of walkers, each performing sampling, configuration recovery and SBD diagonalization. Prefect manages the workflow; Slurm schedules the quantum and classical jobs.

## Prerequisites

- A configured QFw-SLURM-Cluster environment with access to GitHub and PyPI.
- Device access and credentials for quantum execution.

Run all commands from the QFw-SLURM-Cluster repository root unless otherwise indicated. Examples use `user-a` and `slurmctld`.

## 1. Configure and provision the cluster

For simulated quantum execution, follow the [IBM QSA simulator recipe](start-ibm-qsa-sim.md) to configure `ibm-fake-lagos`.

For real quantum execution, update:

- `config/device-access.yaml`: configure the logical device ID,
  provider backend and capabilities. For `ibm-156-nh`, set
  `provider-device-id` to the desired IBM Quantum backend.
- `config/qpu-users.json`: configure credentials for the application
  user and selected device (API key and service CRN for IBM).

For random sampling, the quantum device credentials are not required
for the sampling stage.

### Enable the Prefect UI

Append `docker-compose.prefect.yml` to `COMPOSE_FILE` in `.env`,
preserving existing entries. For example:

```text
COMPOSE_FILE=docker-compose.yml:docker-compose.telemetry.yml:docker-compose.prefect.yml
```

If the cluster already exists, recreate `slurmctld` before provisioning.

### Provision the cluster and start QFw services

```bash
tools/provision-qfw-cluster.sh
./do_ssh.sh
```

Inside the cluster:

```bash
qfw-site-services start
exit
```

Optionally, use the [IBM job recipe](run-ibm-job.md) to verify IBM
quantum access before running the SQD workflow.

## 2. Provision the Prefect environment

```bash
tools/provision-prefect.sh
```

This installs the workflow dependencies, checks out QCSC-Prefect
at a validated revision and builds the native SBD solver.

The environment is created in the shared workspace:

```text
/workspace/qfw-container-base/qfw-prefect
```

### Optional: Use a different repository or revision

Override `QCSC_PREFECT_REPO` and `QCSC_PREFECT_REF` to provision
from a different repository, commit or branch.

The default repository and revision are:

- Repository: `https://github.com/qiskit-community/qcsc-prefect.git`
- Revision: `95385887afe0ee6e4c02598e4ab74909574315b7`

The provisioning script can be rerun. Stop any active Prefect
deployment and preserve local checkout changes before reprovisioning.

## 3. Start Prefect

Start the Prefect server and serve the SQD workflow deployment:

```bash
PREFECT_RAY_NUM_CPUS=4 tools/prefect-sqd start
```
`PREFECT_RAY_NUM_CPUS` controls the logical CPU capacity of the
Ray task runner. To enable concurrent execution of all walkers
within a DE iteration, match this value to the number of walkers,
subject to available host resources.

The default workflow configuration uses four walkers. This setting
is independent of the CPU resources allocated to individual Slurm jobs.

Check the deployment status:

```bash
tools/prefect-sqd status
```

Verify that the server is healthy and `riken-sqd-de/riken_sqd_de`
is listed.

### Access the Prefect UI

For a local Docker host, open <http://127.0.0.1:4200>.

For a remote Docker host, first establish an SSH tunnel from
your local machine:

```bash
ssh -L 4200:127.0.0.1:4200 <user>@<remote-host>
```

Then open <http://127.0.0.1:4200> in your browser.

## 4. Configure workflow blocks

The `blocks` command uses a TOML configuration file to create
the SBD execution and solver blocks, sampling options and
the `qfw-runner` block in Prefect.

Choose either the default configuration for quick validation or
a custom configuration for your experiments.

### Default configuration

```bash
SBD_SHOTS=500 \
QFW_PREFECT_DEVICE=<device-id> \
tools/prefect-sqd blocks
```

Set `QFW_PREFECT_DEVICE` to the logical device ID configured in
`config/device-access.yaml`. For the included IBM Quantum configuration,
use `ibm-156-nh`; for the QSA simulator, use `ibm-fake-lagos`.

Adjust `SBD_SHOTS` as needed for your experiment.

The command generates a default TOML file at:

```text
/workspace/home/user-a/sbd_blocks.toml
```

This file is used to create the Prefect blocks with a fast,
low-accuracy solver preset.

The following environment variables can be set when creating blocks:

| Variable | Purpose |
| --- | --- |
| `QFW_PREFECT_DEVICE` | Configured logical QFw device |
| `SBD_SHOTS` | Number of sampling shots |
| `SBD_ACCOUNT` | Slurm account (default: `qfw-test`; adjust for your cluster) |
| `SBD_PARTITION` | Slurm partition (default: `normal`) |
| `SBD_MPIPROCS` | MPI processes per node (default: 4) |
| `SBD_WALLTIME` | Solver job walltime |
| `SBD_WORK_DIR` | Solver job directory |

### Custom configuration

Use a custom TOML file to configure HPC resources, execution
profiles, solver parameters and sampling options.

Enter the container and copy the existing QCSC-Prefect template:

```bash
docker exec -it -u user-a slurmctld bash
cd /workspace/qfw-container-base/qfw-prefect/qcsc-prefect

cp algorithms/sbd/sbd_blocks.slurm.example.toml \
   "$HOME/sbd_blocks.custom.toml"

vi "$HOME/sbd_blocks.custom.toml"
```

Update the resource configuration, solver parameters and sampling
options as needed. Keep the existing block and variable names.

Return to the host:

```bash
exit
```

Create the blocks using the custom TOML file:

```bash
SBD_CONFIG=/workspace/home/user-a/sbd_blocks.custom.toml \
QFW_PREFECT_DEVICE=<device-id> \
tools/prefect-sqd blocks
```

`SBD_CONFIG` must be an absolute, readable file path inside the
container. When specified, the command uses this file to create
the blocks instead of generating the default TOML.

### Update the configuration

The workflow loads its configuration from the registered Prefect
blocks and runtime variables, not directly from the TOML file.

Rerun the `blocks` command with the desired configuration to apply
any changes. Do not modify blocks while a workflow run is active.

## 5. Run the SQD workflow

Submit the SQD workflow by specifying the sampling source,
target subspace dimension and number of DE iterations:
```text
tools/prefect-sqd run <quantum-source> <SQD-dimension> <num-DE-iterations>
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

Before submitting a run, create the workflow blocks as described
in Step 4. The `run` command waits for the workflow to complete.
Alternatively, submit a workflow from the Prefect UI using
**Run → Custom run** on the deployment page.

### Configure the number of walkers (optional)

By default, each DE iteration launches four walkers. Set
`SBD_NUM_WALKERS` to customize the number of walkers (minimum: 4).

For example, to run with six walkers:

```bash
SBD_NUM_WALKERS=6 tools/prefect-sqd run random 10000 1
```

The number of walkers is independent of `PREFECT_RAY_NUM_CPUS`
(Step 3). A smaller Ray CPU capacity limits task concurrency
without changing the DE population size.



### 5.1 H2: fake-Lagos pipe-cleaner

This example uses H2/STO-3G with 2 electrons and 2 spatial
orbitals (CAS(2,2)), corresponding to 4 qubits, to validate
end-to-end quantum-HPC execution using the QSA simulator.

Configure fake Lagos (Step 1) and create the default blocks:

```bash
SBD_SHOTS=500 \
QFW_PREFECT_DEVICE=ibm-fake-lagos \
tools/prefect-sqd blocks
```

Run the workflow:

```bash
SBD_FCIDUMP=algorithms/sbd/data/fcidump_H2_STO3G.txt \
tools/prefect-sqd run qfw 10000 1
```

### 5.2 N2

This example uses N2 with 14 electrons and 18 spatial
orbitals (CAS(14,18)), corresponding to 36 qubits.

N2 is the default molecular input. Use the default or custom
blocks described in Step 4.

For random sampling:

```bash
tools/prefect-sqd run random 10000 1
```

For quantum sampling, create blocks with the desired QFw device
and shot count, then run:

```bash
tools/prefect-sqd run qfw 10000 1
```

### 5.3 C2

This example uses C2/STO-3G with 12 electrons and 10 spatial
orbitals (CAS(12,10)), corresponding to 20 qubits.

Provision the C2-enabled repository and revision (Step 2):

```bash
QCSC_PREFECT_REPO=https://github.com/shwetasalaria/qcsc-prefect.git \
QCSC_PREFECT_REF=6fc1f3ebbca1ced1fcbdedd5106bad737fac95eb \
tools/provision-prefect.sh
```
If reprovisioning, stop Prefect first and restart it afterward.
Create custom workflow blocks as described in Step 4.

For random sampling:

```bash
SBD_FCIDUMP=algorithms/sbd/data/fcidump_C2_MO.txt \
tools/prefect-sqd run random 10000 1
```

For quantum sampling:

```bash
SBD_FCIDUMP=algorithms/sbd/data/fcidump_C2_MO.txt \
tools/prefect-sqd run qfw 10000 1
```


## 6. Monitor execution

### Slurm jobs

View active jobs:

```bash
docker exec slurmctld squeue -u user-a
```

View job history:

```bash
docker exec slurmctld sacct -u user-a -X \
  --format=JobID,JobName%20,State,ExitCode,Elapsed,NodeList
```

### Prefect UI

Use the Prefect UI to monitor flow and task execution.
Inspect walker energies and execution metrics in the
`sqd-telemetry` artifact.

### Logs and solver output

| Output | Default location |
| --- | --- |
| SBD job scripts and solver output | `/workspace/home/user-a/sbd_jobs/` |
| Prefect deployment log | `/workspace/home/user-a/sbd-deploy.log` |

## 7. Stop Prefect

```bash
tools/prefect-sqd stop
```

The shared workspace, blocks and run history are retained.

## How it works

With `quantum_source=qfw`, each walker submits quantum sampling
as a Slurm job using `run_sampler_job()`.

The sampler runs under `qfw-srun`, obtains the device-specific
target through QPM telemetry, transpiles and executes the circuit,
and returns the measurement counts to the walker. The walker then
performs configuration recovery and submits the SBD diagonalization
as a Slurm MPI job.

The provisioning script installs `qfw_sampler.py` and
`qfw_slurm_sampler.py` under the workspace `bin/` directory.
`QFW_SLURM_BIN` can be used to override this location.

For IBM devices accessed through QRMI, enable the following
capabilities in `config/device-access.yaml`:

- `run_circuit`
- `get_backend_info`
- `get_task_timing`
- `get_task_metadata`

Other QFw-supported devices must provide the backend target
required for circuit transpilation.
