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
    from ffsim.qiskit import PRE_INIT
    from qiskit import ClassicalRegister, QuantumCircuit, QuantumRegister, qpy

    problem, state = read(args.problem / "problem.json"), read(args.state)
    norb, nelec = problem["norb"], problem["nelec"]
    circuit_cfg = {
        "n_lucj_layers": 1,
        "use_reset_mitigation": False,
        "optimization_level": 3,
        "sabre_max_iterations": 8,
        "sabre_swap_trials": 10,
        "sabre_layout_trials": 1024,
        **(problem["config"].get("circuit") or {}),
    }
    n_layers = circuit_cfg["n_lucj_layers"]
    use_reset_mitigation = circuit_cfg["use_reset_mitigation"]
    pairs = ([(i, i + 1) for i in range(norb - 1)], [(i, i) for i in range(0, norb, 4)])
    requests = []
    for index, parameters in enumerate(trial_population(state)):
        directory = Path(f"walker-{index}")
        directory.mkdir()
        qreg = QuantumRegister(2 * norb, name="q")
        creg_meas = ClassicalRegister(2 * norb, name="meas")
        regs = [qreg, creg_meas]
        if use_reset_mitigation:
            creg_test = ClassicalRegister(2 * norb, name="test")
            regs.append(creg_test)
        circuit = QuantumCircuit(*regs)
        if use_reset_mitigation:
            circuit.measure(qreg, creg_test)
            circuit.barrier()
        circuit.append(ffsim.qiskit.PrepareHartreeFockJW(norb, (nelec, nelec)), qreg)
        operator = ffsim.UCJOpSpinBalanced.from_parameters(parameters, norb=norb, n_reps=n_layers,
                    interaction_pairs=pairs, with_final_orbital_rotation=True)
        circuit.append(ffsim.qiskit.UCJOpSpinBalancedJW(operator), qreg)
        circuit.measure(qreg, creg_meas)
        circuit = PRE_INIT.run(circuit)
        with (directory / "circuit.qpy").open("wb") as stream:
            qpy.dump(circuit, stream)
        write(directory / "request.json", dict(walker=index, iteration=state["iteration"] + 1,
              parameters=parameters.tolist(), carryover=state["carryover"], shots=state["config"]["shots"],
              circuit=circuit_cfg, circuit_sha256=digest(directory / "circuit.qpy"), propose=allocation()))
        requests.append(file(directory))
    emit(requests=requests)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--problem", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    propose(parser.parse_args())


if __name__ == "__main__":
    main()
