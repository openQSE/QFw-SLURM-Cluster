import argparse
from pathlib import Path

import numpy as np

from sqd_io import allocation, digest, emit, file, read, write


def trial_population(state):
    population = np.asarray(state["population"], dtype=float)
    if state["iteration"] == 0:
        return population.copy()
    rng = np.random.default_rng(state["config"]["seed"] + state["iteration"])
    best = population[int(np.argmin(state["energies"]))]
    candidates = []
    for current in population:
        a, b, c, d = rng.choice(len(population), 4, replace=False)
        mutant = best + 0.6 * (population[a] - population[b] + population[c] - population[d])
        mask = rng.random(population.shape[1]) < 0.9
        mask[rng.integers(population.shape[1])] = True
        candidates.append(np.where(mask, mutant, current))
    return np.asarray(candidates)


def propose(args):
    import ffsim
    from qiskit import QuantumCircuit, qpy, transpile

    problem, state = read(args.problem / "problem.json"), read(args.state)
    norb, nelec = problem["norb"], problem["nelec"]
    pairs = ([(i, i + 1) for i in range(norb - 1)], [(i, i) for i in range(0, norb, 4)])
    requests = []
    for index, parameters in enumerate(trial_population(state)):
        directory = Path(f"walker-{index}")
        directory.mkdir()
        circuit = QuantumCircuit(2 * norb)
        circuit.append(ffsim.qiskit.PrepareHartreeFockJW(norb, (nelec, nelec)), circuit.qubits)
        operator = ffsim.UCJOpSpinBalanced.from_parameters(parameters, norb=norb, n_reps=1,
                    interaction_pairs=pairs, with_final_orbital_rotation=True)
        circuit.append(ffsim.qiskit.UCJOpSpinBalancedJW(operator), circuit.qubits)
        circuit.measure_all()
        circuit = transpile(circuit, basis_gates=["rz", "sx", "x", "cx"],
                            optimization_level=1, seed_transpiler=problem["config"]["seed"] + index)
        with (directory / "circuit.qpy").open("wb") as stream:
            qpy.dump(circuit, stream)
        write(directory / "request.json", dict(walker=index, iteration=state["iteration"] + 1,
              parameters=parameters.tolist(), carryover=state["carryover"], shots=state["config"]["shots"],
              circuit_sha256=digest(directory / "circuit.qpy"), propose=allocation()))
        requests.append(file(directory))
    emit(requests=requests)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    propose(parser.parse_args())


if __name__ == "__main__":
    main()
