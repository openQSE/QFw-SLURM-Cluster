import argparse
import math
import os
from pathlib import Path
import shutil
import subprocess

import numpy as np

from sqd_io import allocation, digest, emit, file, read, write


def determinant_basis(counts, problem, carryover, seed):
    from qiskit_addon_sqd.counts import counts_to_arrays
    from qiskit_addon_sqd.configuration_recovery import recover_configurations

    norb, nelec = problem["norb"], problem["nelec"]
    if (not counts or any(not isinstance(key, str) or len(key) != 2 * norb or set(key) - {"0", "1"}
                          or type(value) is not int or value < 1 for key, value in counts.items())):
        raise ValueError("Invalid quantum counts")
    strings, probabilities = counts_to_arrays(counts)
    occupied = np.array([1.0] * nelec + [0.0] * (norb - nelec))
    strings, probabilities = recover_configurations(strings, probabilities,
        avg_occupancies=(occupied, occupied), num_elec_a=nelec, num_elec_b=nelec, rand_seed=seed)
    # Post-select the required electron count independently for both spin halves.
    valid = (strings[:, :norb].sum(axis=1) == nelec) & (strings[:, norb:].sum(axis=1) == nelec)
    weights = {}
    for bits, probability in zip(strings[valid], probabilities[valid]):
        for half in (bits[:norb], bits[norb:]):
            value = int("".join("1" if bit else "0" for bit in half), 2)
            weights[value] = weights.get(value, 0.0) + float(probability)
    if not weights:
        raise ValueError("No valid configurations after SQD recovery")
    maximum = math.isqrt(problem["config"]["dimension"])
    basis = [(1 << nelec) - 1]
    for value in carryover:
        if type(value) is not int or not 0 <= value < (1 << norb) or value.bit_count() != nelec:
            raise ValueError("Invalid carryover configuration")
        if value not in basis and len(basis) < maximum:
            basis.append(value)
    rng = np.random.default_rng(seed)
    remaining = [value for value in weights if value not in basis]
    while remaining and len(basis) < maximum:
        probabilities = np.asarray([weights[value] for value in remaining])
        index = int(rng.choice(len(remaining), p=probabilities / probabilities.sum()))
        basis.append(remaining.pop(index))
    return basis


def solve(args):
    problem = read(args.problem / "problem.json")
    request = read(args.samples / "request.json")
    counts = read(args.samples / "counts.json")
    sampling = read(args.samples / "sampling.json")
    use_reset_mitigation = bool((request.get("circuit") or {}).get("use_reset_mitigation", False))
    total_counts = sum(counts["counts"].values())
    shots_ok = (0 < total_counts <= request["shots"] and counts.get("raw_shots") == request["shots"]
                if use_reset_mitigation else total_counts == request["shots"])
    if digest(args.samples / "counts.json") != sampling["counts_sha256"] or not shots_ok:
        raise ValueError("Sampling result does not match its provenance or shot count")
    seed = problem["config"]["seed"] + request["iteration"] * problem["config"]["walkers"] + request["walker"]
    basis = determinant_basis(counts["counts"], problem, request["carryover"], seed)
    output = Path("solution").resolve()
    output.mkdir()
    shutil.copyfile(args.problem / "fcidump.txt", output / "fcidump.txt")
    width = (problem["norb"] + 7) // 8
    (output / "AlphaDets.bin").write_bytes(b"".join(value.to_bytes(width, "big") for value in basis))
    ranks = int(os.environ.get("SLURM_NTASKS", "1"))
    solver = dict(problem["config"]["solver"])
    solver["block"] = min(solver["block"], len(basis) ** 2)
    command = ["mpirun", "-np", str(ranks), "--map-by", "ppr:1:node", str(args.solver), "--task_comm_size", str(ranks),
               "--adet_comm_size", "1", "--bdet_comm_size", "1", "--block", str(solver["block"]),
               "--iteration", str(solver["iteration"]), "--tolerance", str(solver["tolerance"]),
               "--carryover_type", "1", "--carryover_ratio", str(solver["carryover_ratio"]),
               "--dump_matrix_form_wf", "matrixformwf.txt", "--rdm", "0"]
    with (output / "solver.log").open("w") as stream:
        subprocess.run(command, cwd=output, stdout=stream, stderr=subprocess.STDOUT, check=True)
    energy = float(np.loadtxt(output / "davidson_energy.txt")) + problem["nuclear_energy"]
    if not math.isfinite(energy):
        raise ValueError("SBD returned a non-finite energy")
    raw = (output / "carryover.bin").read_bytes()
    if len(raw) % width:
        raise ValueError("Invalid SBD carryover output")
    carryover = [int.from_bytes(raw[i:i + width], "big") >> (8 * width - problem["norb"])
                 for i in range(0, len(raw), width)]
    write(output / "result.json", dict(request, energy=energy, input_carryover=request["carryover"], carryover=carryover,
          basis=basis, sampling=sampling, solver=allocation(), solver_settings=solver, provider=counts["provider"]))
    emit(results=file(output))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--samples", type=Path, required=True)
    parser.add_argument("--solver", type=Path, required=True)
    solve(parser.parse_args())


if __name__ == "__main__":
    main()
