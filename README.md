# [QFw]-SLURM Environment

[QFw]-SLURM Environment is a Docker Compose based [Slurm] cluster for [QFw]
development, integration testing, and profiling. The image is a complete QFw
system. A host-mounted development install can override it when needed.

The environment supports two common workflows:

- Run the image-contained [QFw] installation from `/opt/openqse/qfw`.
- Mount a development [QFw] checkout at `/workspace/qfw-container-base/QFw` and
  build or run that checkout inside the [Slurm] containers.

This is not meant to model production HPC performance. It is meant to give a
repeatable [Slurm], MPI, [libfabric], [DEFw], and [QFw] test environment.

The image also includes the lower-level interface libraries that the [QFw]
QPU front-end shim routes to: [QRMI] (Rust library, Python bindings, and the
SLURM SPANK plugin) and [QDMI] (via IQM's `iqm-qdmi` reference implementation).

## Table Of Contents

- [Build The Environment](#build-the-environment)
- [Start And Use The Cluster](#start-and-use-the-cluster)
- [Operational Recipes](docs/recipes/README.md)
- [Build And Run QFw](#build-and-run-qfw)
- [Running Against The IQM QPU](IQM-ACCESS.md) — credentials, remote access, hardware smoke tests
- [Telemetry Dashboard (Optional)](#telemetry-dashboard-optional)
- [COMPSs + QFw](compss/README.md) — run Python applications in parallel across the cluster, with tasks that use QFw
- [Design Overview](#design-overview)
- [Detailed Reference](#detailed-reference)
- [Troubleshooting](#troubleshooting)

## Build The Environment

Image and developer builds install QDMI packages from the QFw checkout's
`setup/qdmi-requirements.txt`. Select a QFw ref that contains this file and
use a matching checkout on the shared mount for developer builds.

<details open>
<summary>Build a local image or configure a pulled image</summary>

All commands assume you are in this repository:

```bash
cd QFw-SLURM-Cluster
```

Required host tools:

- Docker
- Docker Compose

Build the image locally with the default settings:

```bash
./do_configure.sh
./do_build.sh
```

Build a release-candidate image from matching QFw and qfw-slurm release tags:

```bash
git switch release/v0.1

./do_configure.sh \
  --qfw-ref v0.1.0-rc.1 \
  --qfw-slurm-ref v0.1.0-rc.1
./do_build.sh
```

The cluster branch controls this repository's files. The QFw, qfw-slurm, and
MQT Core sources installed into the image come from the refs passed to
`do_configure.sh`. Release builds should pass matching QFw and qfw-slurm
release tags explicitly.

If `--prefix` is omitted, `do_configure.sh` creates and uses:

```text
./shared-dir
```

Build with an explicit host mount and image name:

```bash
./do_configure.sh \
  --prefix /path/to/shared-dir \
  --image-name qfw-slurm-cluster \
  --image-tag rocky10.1 \
  --qfw-build-jobs 4 \
  --qfw-ref main

./do_build.sh
```

Build and tag an image for GHCR:

```bash
./do_configure.sh \
  --prefix /path/to/shared-dir \
  --image ghcr.io/openqse/qfw-slurm-cluster:20260503-v1.0 \
  --qfw-build-jobs 4

./do_build.sh
```

Use an already-built image without rebuilding:

```bash
docker pull ghcr.io/openqse/qfw-slurm-cluster:20260503-v1.0

./do_configure.sh \
  --prefix /path/to/shared-dir \
  --image ghcr.io/openqse/qfw-slurm-cluster:20260503-v1.0

./do_startup.sh
```

Do not run `./do_build.sh` in the prebuilt-image workflow unless you intend to
rebuild the image locally.

Prebuilt images are amd64 only. On other hosts, such as Apple silicon, a slim
build leaves out the native QRMI build, TNQVM and the MQT compiler, none of
which the NWQ-Sim path needs. `--with-compss` adds COMPSs, for running Python
applications in parallel; see [compss/README.md](compss/README.md):

```bash
./do_configure.sh --slim --with-compss --image-tag rocky10.1-compss
./do_build.sh
```

For a private GHCR image, log in first with a GitHub token that has
`read:packages` access:

```bash
echo "${GHCR_TOKEN}" | docker login ghcr.io \
  -u <github-username> \
  --password-stdin
```

</details>

## Start And Use The Cluster

<details open>
<summary>Start, enter, inspect, and stop the [Slurm] cluster</summary>

Start the cluster and register it with [Slurm]DBD:

```bash
./do_startup.sh
```

Enter the [Slurm] controller:

```bash
./do_ssh.sh
```

Enter a compute node:

```bash
./do_ssh.sh c1
./do_ssh.sh c2
```

Inspect [Slurm] from inside `slurmctld`:

```bash
sinfo
scontrol show nodes
squeue
```

Run a simple [Slurm] command. Every job must name an account: qfw-slurm rejects
one that does not, even when the user has a default account. Root's account is
`root`, and the test users' is `qfw-test`:

```bash
srun --account=root -N1 -n1 hostname
```

Allocate two nodes interactively:

```bash
salloc --account=root -N2 -n2
srun hostname
```

Stop the cluster without deleting named volumes:

```bash
./do_stop.sh
```

Stop and remove containers plus named volumes:

```bash
./do_stop.sh delete
```

If you rebuild an image and need existing containers recreated from the new
image:

```bash
./do_restart.sh --force-recreate
```

</details>

To validate the QRMI/QDMI shim (local routing/normalization and device introspection on IQM hardware) or run the `mqt-cc` smoke test, see [TESTING.md](TESTING.md).

## Telemetry Dashboard (Optional)

QFw's job path emits OpenTelemetry spans and metrics (see
`docs/design/benchmarking.md` in [QFw]). `docker-compose.telemetry.yml` adds
the stack that shows them live: an OpenTelemetry Collector, Prometheus, Tempo
and Grafana, with QFw's dashboards provisioned. On a running cluster:

```bash
./do_telemetry.sh up
```

and open Grafana at `http://localhost:3000/`. The cluster's containers only
report once they carry the QFw telemetry variables, which the overlay sets
when they are created, so for a deployment that should report from the first
job configure it in before starting:

```bash
./do_configure.sh --telemetry ...
./do_startup.sh
```

Everything about the stack, what reports and how, the dashboards, the
Prometheus metric names and troubleshooting is in
[telemetry/README.md](telemetry/README.md). Without the overlay nothing in
QFw changes.
For a site without containers, the same stack installs on one host as plain
processes: [Deploy the telemetry stack on bare metal](docs/recipes/deploy-telemetry-baremetal.md).

## Build And Run [QFw]

<details open>
<summary>Use the official image installation</summary>

Every cluster image contains QFw, DEFw, the QFw Python environment, NWQ-Sim,
TNQVM, libfabric, and their environment modulefiles. Enter `slurmctld`,
activate QFw, and run a test without any separate build step:

```bash
./do_ssh.sh
salloc --account=root --nodes=1 --ntasks=1 --time=00:30:00
export QFW_SHARED_ROOT=/workspace/qfw-container-base
export QFW_RUN_BASE_DIR="${QFW_SHARED_ROOT}/qfw-runs"
source "${QFW_PREFIX}/bin/qfw-activate" --venv "${QFW_VENV}"
cd "${QFW_SHARE_DIR}/examples"
./qfw_qiskit_simple.sh 4
qfw-deactivate
exit  # relinquish the interactive allocation
```

`qfw-setup` reads the selected service definition and loads its declared
modules into the managed PRTE and QPM processes. For example, NWQ-Sim loads
`libfabric` and `nwqsim`; TNQVM loads `libfabric` and `tnqvm`. The caller does
not need to load those modules manually.

Inspect the installations directly when diagnosing the image:

```bash
module avail
module load libfabric nwqsim
command -v circuit_runner.nwqsim
module unload nwqsim libfabric

module load libfabric tnqvm
command -v circuit_runner.tnqvm
module unload tnqvm libfabric
```

</details>

<details>
<summary>Build and use a development QFw override</summary>

Use this path only when you want to build a host-mounted [QFw] checkout.
`do_configure.sh` writes `QFW_CONTAINER_BASE` into `qfw-install.env` and
`.env`. Docker Compose bind-mounts that host directory into every [Slurm]
container at:

```text
/workspace/qfw-container-base
```

Create development directories only as needed. A typical layout is:

```text
shared-dir/
  QFw/          # optional active QFw checkout
  qfw-venv/     # optional Python venv created inside the container
  qfw-build/    # optional QFw build tree
  qfw-install/  # optional QFw install tree
  benchmarks/   # optional benchmark outputs
  rocm/         # optional ROCm prefix for ROCm/HIP builds
  mqt-core/     # optional active MQT Core checkout
```

1. Configure the host mount and clone [QFw] and MQT Core:

```bash
QFW_CONTAINER_BASE=/path/to/shared-dir

./do_configure.sh --prefix "${QFW_CONTAINER_BASE}" \
  --qfw-ref main

git clone --recursive git@github.com:openQSE/QFw.git \
  "${QFW_CONTAINER_BASE}/QFw"
git clone https://github.com/munich-quantum-toolkit/core.git \
  "${QFW_CONTAINER_BASE}/mqt-core"
```

2. Start the cluster, then build the shared override from the host:

```bash
./do_startup.sh
./do_qfw_build.sh --clean
```

3. Enter `slurmctld`, explicitly select the override, and test it:

```bash
./do_ssh.sh
source /workspace/qfw-container-base/qfw-install/bin/qfw-activate \
  --venv /workspace/qfw-container-base/qfw-venv
cd "${QFW_SHARE_DIR}/examples"
./qfw_mpi_smoke.sh
qfw-deactivate
```

The override changes neither the official image installation nor the simulator
modules. Building development versions of simulator dependencies is a separate,
explicit operation described by QFw's `tools/dependencies/README.md`.

</details>

## Design Overview

<details>
<summary>High-level architecture</summary>

The environment has three important layers:

- Host workspace: scripts and optional mounted QFw development artifacts.
- Docker image: [Slurm], [OpenMPI], [libfabric], modules, and image-contained [QFw].
- Compose cluster: [Slurm] services and compute nodes using the image and mount.

```mermaid
flowchart TB
    host["Host workspace\nQFW_CONTAINER_BASE"] -->|bind mount| mount["/workspace/qfw-container-base\noptional QFw, venv, build, install, rocm"]

    subgraph img["Docker image"]
        slurm["Slurm runtime"]
        mpi["libfabric + OpenMPI/PRRTE"]
        image_qfw["/opt/openqse/qfw\nQFw + DEFw"]
        modules["libfabric, NWQ-Sim, TNQVM\nenvironment modules"]
    end

    subgraph cluster["Docker Compose cluster"]
        mysql["mysql"]
        dbd["slurmdbd"]
        ctl["slurmctld"]
        rest["slurmrestd\nlocalhost:6820"]
        subgraph nodes["compute nodes"]
            c1["c1..c4\nnormal partition"]
            c5["c5..c8\nquantum partition"]
        end
    end

    mount --> ctl
    mount --> c1
    mount --> c5
    image_qfw --> ctl
    image_qfw --> c1
    image_qfw --> c5
    modules --> c1
    modules --> c5
    mysql --> dbd
    dbd --> ctl
    ctl --> c1
    ctl --> c5
    ctl --> rest
```

[QFw] runtime tests commonly use a heterogeneous [Slurm] allocation. The
application runs on group 0, while resource-manager and QPM services run on
group 1. QPM services may launch simulators through MPI/PRTE or talk directly
to a device or service backend.

QPM service examples include [TNQVM] and [NWQ-Sim].

```mermaid
flowchart LR
    subgraph g0["Slurm het-group 0"]
        app["QFw application\nQiskit/PennyLane/test script"]
    end

    subgraph g1["Slurm het-group 1"]
        resmgr["QFw resource manager"]
        qpm["QPM service\nTNQVM, NWQ-Sim, IQM, etc."]
        dvm["PRTE DVM\noptional MPI launch layer"]
        target["Simulator or hardware backend"]
    end

    app --> resmgr
    resmgr --> qpm
    qpm --> dvm
    dvm --> target
    qpm -.-> target
```

</details>

## Detailed Reference

<details>
<summary>What the image contains</summary>

The image builds and installs:

- [Slurm]
- Rocky 10 system Python 3.12
- `environment-modules`
- GCC toolchain from Rocky 10
- [libfabric]
- [OpenMPI] with the bundled [PRRTE] checkout
- OSU Micro-Benchmarks
- [QFw] and [DEFw] under `/opt/openqse/qfw`
- [QFw] Python venv under `/opt/openqse/qfw-venv`
- [NWQ-Sim] under `/opt/openqse/nwqsim`
- [TNQVM], XACC, and ExaTN under `/opt/openqse/tnqvm`
- prebuilt [TNQVM] and [NWQ-Sim] circuit runners:
  `circuit_runner.tnqvm` and `circuit_runner.nwqsim`
- [QFw] build dependencies such as `cmake`, `gcc-gfortran`, `openblas-devel`,
  `swig`, `ninja-build`, and a pinned Rust toolchain under
  `/opt/qfw/rust`
- [QRMI] runtime: `libqrmi.so` and `qrmi.h` under `/opt/qfw/qrmi/`, the `qrmi`
  Python wheel installed into the [QFw] venv, and the SLURM SPANK plugin
  installed into `/usr/lib64/slurm/`
- [QDMI] runtime: MQT Core and the IQM and Amazon Braket provider packages,
  installed into the [QFw] venv from its QDMI requirements

The image-level runtime environment includes:

```text
/opt/qfw/openmpi/bin
/opt/qfw/libfabric/bin
/opt/qfw/openmpi/lib
/opt/qfw/libfabric/lib
/opt/qfw/qrmi/lib
```

QFw activation adds the official QFw paths. Simulator and libfabric paths are
added only to managed services by the service definition's environment module
contract, or interactively with `module load`.

`qfw-activate` is still explicit. The image entrypoint does not globally source
it because activation rewires the Python environment.

</details>

<details>
<summary>Helper scripts and generated files</summary>

`./do_configure.sh` prepares the host workspace and writes:

- `qfw-install.env`, used by helper scripts
- `.env`, used by Docker Compose

Useful options:

```bash
./do_configure.sh --help
./do_configure.sh --dry-run
./do_configure.sh --prefix /path/to/shared-dir
./do_configure.sh --image ghcr.io/openqse/qfw-slurm-cluster:20260503-v1.0
./do_configure.sh --qfw-build-jobs 4
./do_configure.sh --qfw-ref main
```

`./do_build.sh` builds the configured image:

```bash
./do_build.sh
./do_build.sh --dry-run
./do_build.sh --no-cache
```

`--no-cache` rebuilds every image layer. It leaves the running containers and
the named volumes alone.

`--force` is a full reset followed by a `--no-cache` build. It first runs
`./do_stop.sh delete`, which stops the cluster and removes its containers and
every named volume: the Slurm accounting database, the Slurm configuration and
logs, the `/data` job directory, the MUNGE key, root's SSH key, and the
telemetry data when the telemetry overlay is configured. If the build then
fails, there is no cluster until a build succeeds and `./do_startup.sh` has
run. Use it only when you mean to start from nothing.

`qfw-install.env` keeps the QFw, qfw-slurm and MQT Core refs that
`do_configure.sh` wrote, and they win over the defaults of this repository. A
`git pull` that moves a default does not change the file. Before it builds,
`./do_build.sh` therefore names every ref that is not the default of the
checkout. Rerun `./do_configure.sh` with your options to take the defaults.

`./do_startup.sh` starts the Compose services, waits for `slurmdbd`, and runs
`./register_cluster.sh`.

`./do_images.sh` lists local image variants:

```bash
./do_images.sh
./do_images.sh --configured
./do_images.sh --configured --history
./do_images.sh --repo ghcr.io/openqse/qfw-slurm-cluster --tag 20260503-v1.0
```

</details>

<details>
<summary>Cluster topology</summary>

`docker-compose.yml` starts:

- `mysql`: [Slurm] accounting database
- `slurmdbd`: [Slurm] database daemon
- `slurmctld`: [Slurm] controller
- `slurmrestd`: [Slurm] REST daemon, exposed on `localhost:6820`
- `c1` through `c8`: compute nodes running `slurmd`

The current [Slurm] config defines:

- `normal`: `c1` through `c4`
- `quantum`: `c5` through `c8`

The quantum nodes carry example `Gres` and `Features` values for QPU-oriented
testing.

Each [Slurm] service runs with Docker `init: true` so exited child processes are
reaped correctly inside containers.

</details>

<details>
<summary>Persistent mounts and volumes</summary>

The host [QFw] workspace is mounted into all [Slurm] service containers:

```text
${QFW_CONTAINER_BASE}:/workspace/qfw-container-base
```

Other important shared paths are:

- `/data`: backed by the `slurm_jobdir` named volume, useful for [Slurm] job
  outputs.
- `/mnt`: backed by `./shared-dir`, useful for host-managed scripts visible in
  the containers.
- `/etc/slurm`: backed by the `etc_slurm` named volume after the cluster is
  created.

The `/etc/slurm` volume is important. The Docker image copies repository [Slurm]
configuration into `/etc/slurm` during build, but once the named volume exists,
the volume overrides the image-baked files. `./do_startup.sh` refreshes the
files in the volume that differ from the checkout before it provisions, and
restarts the containers when it does. Use `./update_slurmfiles.sh` to refresh
live [Slurm] config by hand without rebuilding:

```bash
./update_slurmfiles.sh slurm.conf
./update_slurmfiles.sh slurm.conf gres.conf rest.conf
```

If you change the configured host mount path after containers already exist,
recreate the containers:

```bash
./do_restart.sh --force-recreate
```

For a full reset, including named volumes:

```bash
./do_stop.sh delete
./do_startup.sh
```

</details>

<details>
<summary>Modules, ROCm, and MPI checks</summary>

The image includes `environment-modules` and modulefiles in:

```text
/etc/modulefiles
```

Typical interactive use:

```bash
module use /etc/modulefiles
module avail
module load gcc-native/13.2 cmake openblas swig
module load libfabric nwqsim
module load libfabric tnqvm
```

ROCm can be provided as an optional mounted prefix. If you need it, create and
use:

```text
/workspace/qfw-container-base/rocm
```

Override it if needed:

```bash
export QFW_ROCM_ROOT=/workspace/qfw-container-base/rocm
module use /etc/modulefiles
module load rocm
```

Run a direct `mpirun` sanity check inside a container shell:

```bash
export OMPI_ALLOW_RUN_AS_ROOT=1
export OMPI_ALLOW_RUN_AS_ROOT_CONFIRM=1

mpirun -np 2 \
  /opt/qfw/osu-micro-benchmarks/libexec/osu-micro-benchmarks/mpi/pt2pt/osu_latency
```

Run the same check across two nodes of a [Slurm] allocation. As root it needs
the two variables above:

```bash
salloc --account=root -N2 -n2 \
  mpirun -np 2 --map-by ppr:1:node --bind-to none \
  /opt/qfw/osu-micro-benchmarks/libexec/osu-micro-benchmarks/mpi/pt2pt/osu_latency
```

`mpirun` starts its own daemons on the allocated nodes. `srun` cannot start
[OpenMPI] ranks itself here: this [Slurm] has no PMIx plugin, so each rank
would start alone. `--bind-to none` matters because the nodes are containers
that share the host's cores, and the default binding puts both ranks on one
core.

</details>

<details>
<summary>Submitting jobs and using REST</summary>

Submit a simple batch job from inside `slurmctld`:

```bash
cd /data
sbatch --account=root --wrap="hostname"
cat /data/slurm-<jobid>.out
```

Submit a script from the host-managed shared directory:

```bash
sbatch --account=root /mnt/simple.sbatch
```

Run commands immediately:

```bash
srun --account=root -N1 -n1 hostname
srun --account=root -N2 -n2 hostname
```

The [Slurm] REST daemon is exposed on:

```text
http://localhost:6820
```

The `rest-testing/` directory contains example REST scripts and client code.

</details>

<details>
<summary>Image names, GHCR, and local image inspection</summary>

Docker image repository names must be lowercase and may contain path components
separated by `/`, using letters, digits, `.`, `_`, and `-`.

Good examples:

```text
qfw-slurm-cluster:rocky10.1
ghcr.io/openqse/qfw-slurm-cluster:20260503-v1.0
```

Inspect the configured local image:

```bash
./do_images.sh --configured
```

Inspect image layer sizes before pushing to GHCR:

```bash
./do_images.sh --configured --history
```

GHCR allows up to 10 GB per layer and has an upload timeout. A total image can
be larger than 10 GB if each individual layer is below the layer limit.

</details>

<details>
<summary>Adding nodes or changing [Slurm] config</summary>

To add more compute nodes:

1. Add a new service to `docker-compose.yml` using `c1` through `c8` as a
   template.
2. Add the node to `slurm.conf`.
3. Refresh the live cluster config.

Example refresh:

```bash
./update_slurmfiles.sh slurm.conf
docker compose --env-file qfw-install.env restart
./register_cluster.sh
```

`./do_startup.sh` does this refresh itself for every one of `slurm.conf`,
`slurmdbd.conf`, `cgroup.conf`, `rest.conf` and `gres.conf` that differs from
the checkout, before it registers and provisions.

Rebuild the image only when you change image contents, such as:

- `Dockerfile`
- installed packages
- source-built dependencies such as [libfabric] or [OpenMPI]
- modulefiles under `modulefiles/`

For plain [Slurm] config changes, use `./update_slurmfiles.sh ...`.

</details>

<details>
<summary>Notes and caveats</summary>

- This is a Docker-based virtual [Slurm] cluster, not a hardware-faithful HPC
  system.
- It is useful for [QFw] integration testing, launcher debugging, service
  bring-up, and software-overhead profiling.
- It will not reproduce production interconnect behavior.
- The image patches [Slurm]'s completion profile script so non-interactive shells
  do not fail before [QFw] SSH and [PRRTE] startup paths run.
- The Compose stack shares `/root/.ssh` across [Slurm] containers and starts
  `sshd`, so root-to-root SSH between containers works for [QFw] launch paths.
- [QFw] does not require a shared host filesystem for all internal infrastructure
  paths, but some simulators may have their own file-sharing assumptions. For
  example, multi-rank [NWQ-Sim] statevector dumps expect the dump path to be
  visible to all MPI ranks.

</details>

## Troubleshooting

<details>
<summary>Common fixes</summary>

If `qfw-install.env` is missing:

```bash
./do_configure.sh
```

If `./do_build.sh` names a ref that you did not choose, `qfw-install.env` is
older than the checkout. Write it again, with every option you configured with:

```bash
./do_configure.sh [the options you used before]
```

`do_configure.sh` writes `qfw-install.env` and `.env` from scratch, so an option
you leave out returns to its default. Without `--telemetry`, for example,
`COMPOSE_FILE` is no longer written and the helper scripts leave the telemetry
overlay out.

If Compose still uses an old mount path:

```bash
./do_restart.sh --force-recreate
```

If [Slurm] config changes are not visible inside the running containers:

```bash
./update_slurmfiles.sh slurm.conf gres.conf rest.conf cgroup.conf
```

If `./tools/provision-qfw-cluster.sh` reports that a container is not running
(older checkouts failed instead with Docker's `is not running` or podman's
`container state improper`), the cluster was created before that node was
added: the volume's `slurm.conf` has no entry for it, so its `slurmd` exits at
once. `./do_startup.sh` refreshes the volume, restarts the containers and
provisions:

```bash
./do_startup.sh
```

To rebuild the mounted developer venv from scratch:

```bash
docker exec slurmctld rm -rf /workspace/qfw-container-base/qfw-venv
./do_qfw_build.sh
```

If Docker cache is suspect, rebuild every layer and recreate the containers
from the new image. The named volumes are kept:

```bash
./do_build.sh --no-cache
./do_restart.sh --force-recreate
./do_startup.sh
```

The containers are new, so start the site services again as in
[Start all site services](docs/recipes/start-all-site-services.md).

Do not use `./do_build.sh --force` for this. It removes the containers and
every named volume before it builds, the Slurm accounting database included,
and a build that then fails leaves no cluster to go back to.

If you only need to see what a helper would run:

```bash
./do_configure.sh --dry-run
./do_build.sh --dry-run
./do_startup.sh --dry-run
./do_restart.sh --dry-run
```

</details>

<details>
<summary>SELinux hosts (Fedora, RHEL, Rocky, CentOS Stream)</summary>

The compose file bind-mounts three host paths into the cluster containers:

```text
${QFW_CONTAINER_BASE}        -> /workspace/qfw-container-base
${QFW_CONTAINER_BASE}/home   -> /workspace/home
./shared-dir                 -> /mnt
```

These matter even if you never build a development override. Test users' home
directories and their `qfw-runs` live under `/workspace/home`, and the site
services publish their directory-service connection file under
`/workspace/qfw-container-base`.

On a host with SELinux enforcing, a bind mount keeps whatever label the host
directory already carries, container processes run as `container_t`, and access
is denied:

```text
$ podman exec -ti slurmctld ls -l /workspace/qfw-container-base
ls: cannot open directory '/workspace/qfw-container-base': Permission denied
```

Every one of those mounts therefore carries the `:z` suffix, which asks the
container runtime to relabel the directories as shared container content. It is
`:z` rather than `:Z` because most services mount the same paths, and `:Z` would
give each service a private label and lock the others out. Nothing is required
on your side. The suffix is ignored on hosts without SELinux, so macOS, Debian
and Ubuntu are unaffected.

If you add a service, give its bind mounts the same suffix. A service without it
can appear to work, because the other services relabel the same directories, and
then fail when it happens to start first or is started on its own.

`./do_qfw_build.sh` checks for an unreadable mount before it looks for a [QFw]
checkout, and names the label as the likely cause instead of reporting a missing
clone:

```text
The shared mount /workspace/qfw-container-base exists but its contents cannot be read.
On an SELinux host this is the bind-mount label, not a missing checkout.
```

There are two cases where `:z` is not the right tool:

- Relabelling is recursive and happens in place. `QFW_CONTAINER_BASE` defaults to
  `./shared-dir` inside this repository, which is the intended target. Do not
  point it at your home directory or another broadly shared path.
- The filesystem has to support extended attributes. Relabelling fails on NFS and
  similar, so a shared directory on a network filesystem needs another approach.

In either case, remove the suffix and label a repository-local directory
yourself:

```bash
sudo semanage fcontext -a -t container_file_t "$(pwd)/shared-dir(/.*)?"
sudo restorecon -R shared-dir
```

`chcon -Rt container_file_t shared-dir` has the same immediate effect and is
useful for a one-off test, but it does not survive `restorecon` or a filesystem
relabel. When it is reverted, access fails again with nothing to connect the
failure to a relabel that happened days earlier.

</details>

[DEFw]: https://github.com/openQSE/DEFw
[libfabric]: https://github.com/ofiwg/libfabric
[NWQ-Sim]: https://github.com/pnnl/NWQ-Sim
[OpenMPI]: https://github.com/open-mpi/ompi
[PRRTE]: https://github.com/openpmix/prrte
[QDMI]: https://pypi.org/project/iqm-qdmi/
[QFw]: https://github.com/openQSE/QFw
[QRMI]: https://github.com/qiskit-community/qrmi
[Slurm]: https://github.com/SchedMD/slurm
[TNQVM]: https://github.com/ornl-qci/tnqvm
