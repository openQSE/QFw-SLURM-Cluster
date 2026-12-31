#!/usr/bin/env python3
"""Sample a serialized LUCJ circuit through QFw inside a qfw-slurm allocation.

Performs target-aware layout search and ISA transpilation (matching qcsc-prefect's
SABRE + optimization_level=3 pipeline) when the QFw backend exposes a device
topology, and falls back to generic universal-basis transpilation on all-to-all
simulators or mock backends whose qubit count differs from the circuit.
"""

import argparse
import gzip
import json
import os
import socket
import time

from qiskit import qpy, transpile
from qiskit.passmanager import ConditionalController
from qiskit.transpiler import PassManager, generate_preset_pass_manager
from qiskit.transpiler.passes import (
    ApplyLayout,
    BarrierBeforeFinalMeasurements,
    EnlargeWithAncilla,
    FullAncillaAllocation,
    Optimize1qGatesDecomposition,
    RemoveIdentityEquivalent,
    SabreLayout,
    SetLayout,
)

GZIP_MAGIC = b"\x1f\x8b"
TRANSPILE_SEED = 6538


def load_circuit(path):
    with open(path, "rb") as handle:
        magic = handle.read(2)
    opener = gzip.open if magic == GZIP_MAGIC else open
    with opener(path, "rb") as handle:
        circuits = qpy.load(handle)
    if len(circuits) != 1:
        raise SystemExit(f"{path} holds {len(circuits)} circuits, expected one")
    return circuits[0]


def reservation_options(service_id=None):
    """The reservation qfw-slurm injected, as QFwBackend.run options."""
    from qfw_qiskit.reservation_set import (
        parse_qfw_reservations,
        select_qpm_reservation,
    )

    reservations = parse_qfw_reservations(required=False)
    if not reservations:
        return {}, None
    selected = select_qpm_reservation(reservations, service_id=service_id)
    options = {"reservation_id": selected.reservation_id}
    token = os.environ.get("QFW_RESERVATION_TOKEN")
    if token:
        options["token"] = token
    return options, selected


def _post_optimization(target):
    if "rzz" not in target.operation_names:
        return None
    try:
        from qiskit_ibm_runtime.transpiler.passes import FoldRzzAngle
    except ImportError:
        return None
    return PassManager(
        [
            FoldRzzAngle(),
            Optimize1qGatesDecomposition(target=target),
            RemoveIdentityEquivalent(target=target),
        ]
    )


def compile_for_target(
    circuit,
    target,
    target_source,
    provider,
    *,
    optimization_level=3,
    max_iterations=8,
    swap_trials=10,
    layout_trials=1024,
    seed=TRANSPILE_SEED,
):
    """Compile a PRE_INIT-decomposed circuit for a QFw backend target."""
    coupling_map = target.build_coupling_map() if target is not None else None
    has_device_topology = (
        target is not None
        and str(target_source).startswith("device:")
        and coupling_map is not None
        and len(coupling_map.get_edges()) > 0
        and target.num_qubits >= circuit.num_qubits
        and (provider != "fake-iqm" or target.num_qubits == circuit.num_qubits)
    )
    if not has_device_topology:
        compiled = transpile(
            circuit,
            basis_gates=["rz", "sx", "x", "cx"],
            optimization_level=optimization_level,
            seed_transpiler=seed,
        )
        return compiled, "generic-basis"

    post_opt = _post_optimization(target)

    search_pm = generate_preset_pass_manager(
        optimization_level=optimization_level,
        seed_transpiler=seed,
        target=target,
    )
    if post_opt is not None:
        search_pm.post_optimization = post_opt
    search_pm.layout = PassManager(
        [
            BarrierBeforeFinalMeasurements(
                label="qiskit.transpiler.internal.routing.protection.barrier",
            ),
            SabreLayout(
                coupling_map=coupling_map,
                seed=seed,
                max_iterations=max_iterations,
                layout_trials=layout_trials,
                swap_trials=swap_trials,
            ),
            ConditionalController(
                tasks=[
                    FullAncillaAllocation(coupling_map=coupling_map),
                    EnlargeWithAncilla(),
                    ApplyLayout(),
                ],
                condition=lambda propset: propset["final_layout"] is None,
            ),
        ]
    )
    isa_trial = search_pm.run(circuit)
    layout = isa_trial.layout.initial_virtual_layout(filter_ancillas=True)

    final_pm = generate_preset_pass_manager(
        optimization_level=optimization_level,
        seed_transpiler=seed,
        target=target,
    )
    if post_opt is not None:
        final_pm.post_optimization = post_opt
    final_pm.layout = PassManager(
        [
            BarrierBeforeFinalMeasurements(
                label="qiskit.transpiler.internal.routing.protection.barrier",
            ),
            SetLayout(layout=layout),
            FullAncillaAllocation(coupling_map=coupling_map),
            EnlargeWithAncilla(),
            ApplyLayout(),
        ]
    )
    return final_pm.run(circuit), "target-aware"


def filter_reset_mitigation_counts(counts):
    """Retain only shots whose initial reset-check register measured all zeros."""
    filtered = {}
    for bitstring, count in counts.items():
        registers = str(bitstring).split()
        if len(registers) != 2:
            raise RuntimeError(
                "Expected QFw reset-mitigation counts to contain "
                f"two classical registers, got {bitstring!r}."
            )
        test_bits, meas_bits = registers[0], registers[1]
        if int(test_bits, 2).bit_count() == 0:
            filtered[meas_bits] = filtered.get(meas_bits, 0) + int(count)
    if not filtered:
        raise RuntimeError("Reset mitigation removed all samples from the QFw sampler result.")
    return filtered


def two_qubit_gate_count(circuit):
    return sum(1 for inst in circuit.data if len(inst.qubits) == 2)


def main():
    from qfw_qiskit import QFwBackend

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--circuit", required=True,
                        help="QPY file, plain or gzip-compressed, one circuit")
    parser.add_argument("--shots", type=int, default=1024)
    parser.add_argument("--provider", default="nwqsim",
                        help="QFw provider selector, as QFwBackend(provider=)")
    parser.add_argument("--service-id", default=None,
                        help="QPM service to use when several are reserved")
    parser.add_argument("--out", required=True, help="counts JSON to write")
    parser.add_argument("--optimization-level", type=int, default=3)
    parser.add_argument("--sabre-max-iterations", type=int, default=8)
    parser.add_argument("--sabre-swap-trials", type=int, default=10)
    parser.add_argument("--sabre-layout-trials", type=int, default=1024)
    parser.add_argument("--use-reset-mitigation", action="store_true")
    args = parser.parse_args()

    circuit = load_circuit(args.circuit)
    options, reservation = reservation_options(args.service_id)
    service_id = args.service_id
    if service_id is None and reservation is not None:
        service_id = reservation.service_id

    started = time.time()
    backend = (
        QFwBackend(provider=None, service_id=service_id)
        if service_id is not None
        else QFwBackend(provider=args.provider, service_id=None)
    )
    target = getattr(backend, "target", None)
    target_source = getattr(backend, "target_source", "") or ""
    isa_circuit, compilation_mode = compile_for_target(
        circuit,
        target,
        target_source,
        args.provider,
        optimization_level=args.optimization_level,
        max_iterations=args.sabre_max_iterations,
        swap_trials=args.sabre_swap_trials,
        layout_trials=args.sabre_layout_trials,
    )
    job = backend.run(isa_circuit, shots=args.shots, **options)
    result = job.result()
    raw_counts = {str(key): int(value) for key, value in result.get_counts(isa_circuit).items()}
    raw_shots = sum(raw_counts.values())
    counts = (
        filter_reset_mitigation_counts(raw_counts)
        if args.use_reset_mitigation
        else raw_counts
    )
    retained_shots = sum(counts.values())
    elapsed = time.time() - started

    record = {
        "counts": counts,
        "shots": retained_shots,
        "raw_shots": raw_shots,
        "shot_retention_rate": round(retained_shots / raw_shots, 6) if raw_shots else 0.0,
        "provider": args.provider,
        "backend": backend.name,
        "service_id": reservation.service_id if reservation else None,
        "reservation_id": reservation.reservation_id if reservation else None,
        "circuit": {
            "name": isa_circuit.name,
            "num_qubits": isa_circuit.num_qubits,
            "num_clbits": isa_circuit.num_clbits,
            "depth": isa_circuit.depth(),
            "two_qubit_gates": two_qubit_gate_count(isa_circuit),
            "compilation_mode": compilation_mode,
            "target_source": target_source,
        },
        "job_id": getattr(job, "job_id", lambda: None)(),
        "slurm_job_id": os.environ.get("SLURM_JOB_ID"),
        "host": socket.gethostname(),
        "time_taken_sec": getattr(result, "time_taken", None),
        "elapsed_sec": round(elapsed, 3),
    }
    tmp = f"{args.out}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(tmp, args.out)
    print(
        f"sqd_sampler: {retained_shots}/{raw_shots} shots on {backend.name} "
        f"({compilation_mode}, depth={isa_circuit.depth()}, 2q={record['circuit']['two_qubit_gates']}) "
        f"reservation {record['reservation_id']} in {elapsed:.1f}s, "
        f"{len(counts)} distinct outcomes -> {args.out}"
    )


if __name__ == "__main__":
    main()
