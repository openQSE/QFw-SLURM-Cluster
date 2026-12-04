# SQD Example

This example runs closed-loop sample-based quantum diagonalization (SQD) as a
COMPSs task graph. It is the same workflow as [`streamflow/sqd`](../../streamflow/sqd/README.md),
and it runs a copy of that example's stage code, so the two can be compared directly.
The difference is how the stages run. StreamFlow, like the Prefect and Tierkreis
SQD workflows on this cluster, submits every walker's sampling as a Slurm job of
its own, each with its own `qfw-setup`, `qfw-srun` and `qfw-teardown`. Here the
whole loop runs inside one allocation: each stage is a COMPSs task, and a
walker's sampling is a `QFwClient` call through the job's QFw gateway.

**This is an integration test.** In all three cases below the subspace holds every
configuration of the molecule, so SQD should find the exact energy in this basis.
The runs check the workflow end to end, not how well SQD converges.

## Run it

After [building the image and starting the cluster](../README.md#try-it-in-a-few-minutes),
set up `streamflow/sqd`'s environment once. It installs ffsim, PySCF and
qiskit-addon-sqd, and builds the SBD solver, which takes a while:

```bash
./streamflow/sqd/setup-local.sh
./compss/setup-local.sh
```

Then run one of the three cases, `h2` by default:

```bash
./compss/run-local.sh sqd h2
```

It prints the best energy next to the exact one, and how the walkers reached QFw:

```text
4 walkers, 2 iterations, 8 sampled circuits in 32 s
QFw clients via gateway; 5 of 8 reused a connected backend; opening one took 0.06 s (median), 0.35 s at most
best energy -1.1372838345 Hartree
FCI reference -1.1372838345 Hartree; error -1.33e-15 Hartree
```

| Case | Molecule | Qubits | Walkers | Settings from |
| --- | --- | --- | --- | --- |
| `h2` | H2 in STO-3G | 4 | 4 | `streamflow/sqd/settings.json` |
| `h4` | Linear H4 chain in STO-3G | 8 | 8 | `streamflow/sqd/settings-h4.json` |
| `he2` | Two helium atoms: the He4 FMO dimer fragment `He1-4.FCIDUMP-2-1` that the chemistry example also uses | 20 | 4 | [`settings-he2.json`](settings-he2.json), the Tierkreis demo's `sqd_he2_input.json` |

Before COMPSs starts, the batch script computes the exact (FCI) energy with
`streamflow/sqd/reference.py`. The run then reports the SQD error against it. Every
stage's files, including circuits, counts and SBD logs, are kept under
`~/compss-sqd-<job>-<time>/work/`, and the summary is in `~/compss-sqd-<job>-<time>/result.json`.

`SQD_NO_GATEWAY=1` in the job's environment gives each sampling task a
`defw-python` of its own instead of the gateway, to compare the two.

## What it does

```text
prepare ─► propose ─┬─► sample ─► solve ─┬─► select ─► propose ─► ... ─► best energy
                    ├─► sample ─► solve ─┤
                    └─►  ... one pair per walker
```

1. `prepare` reads the FCIDUMP, runs RHF and CCSD, and makes the starting LUCJ
   parameters for each walker.
2. `propose` builds one LUCJ circuit per walker. After the first iteration it mutates
   the walkers by differential evolution.
3. `sample`, one per walker, runs the walker's circuit on the reserved QPM through
   `QFwClient` and writes the counts as `streamflow/sqd`'s sampler does.
4. `solve`, one per walker, recovers configurations with qiskit-addon-sqd and runs
   SBD's Davidson solver on them, as one MPI rank on the worker that runs the task.
   This is the one stage that differs from `streamflow/sqd`'s, which runs SBD as a
   Slurm step of its own on as many ranks as the step has.
5. `select` keeps each walker's better parameters and the best energy, and the next
   iteration starts from there.

Each task takes one of COMPSs' slots: four per worker node, two worker nodes. A
walker's `sample` and `solve` run wherever a slot is free, often on different nodes;
the stages pass each other paths on the shared filesystem. A walker's `solve` starts
as soon as its own `sample` ends, and only `select` waits for every walker.

`sqd_compss.py` imports [`sqd.py`](sqd.py) and calls its `prepare`, `propose`, `solve`
and `select`, each in a directory of its own, because they write their files into the
current directory. `sqd.py` is a copy of `streamflow/sqd/sqd.py` with one change: its
`solve` runs SBD on one MPI rank and keeps the Slurm job's variables from `mpirun`, so
the rank stays on the worker that runs the task. Its header says which commit it was
copied from. The sampling is new: StreamFlow's sampling stage starts a Slurm job, and
this one is a `QFwClient` call.

## The reservation

The job reserves NWQ-Sim for up to 64 circuits of up to 20 qubits, depth 5000 and
4096 shots, which covers all three cases. One circuit is sampled per walker per
iteration.

## Large circuits

The `he2` circuits are about 67 KB of OpenQASM 2. DEFw v2's v1 compatibility layer
drops an `info["qasm"]` of 64 KiB or more instead of sending it, so the QPM refuses
the run with "a run needs a circuit and its format". `qfw_compss` therefore sends a
circuit that long as `info["circuit"]`, which DEFw carries up to 4 MiB; see
`LONG_QASM` in `qfw_compss/_server.py`. That workaround can go once DEFw's compat
layer checks the right limit. Any other QFw application that sends a circuit this
long to a QPM that reads only OpenQASM 2, NWQ-Sim's among them, hits the same
problem. DEFw v1 has no such limit, and QPMs read `info["circuit"]` on both versions,
so the workaround does no harm there.
