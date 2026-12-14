import argparse
import math
from pathlib import Path

import numpy as np

from sqd_io import allocation, digest, emit, file, read, write


def configuration(path):
    config = read(path)
    limits = {"walkers": 4, "iterations": 1, "shots": 1, "dimension": 1, "seed": 0}
    if set(config) != set(limits) | {"solver"} or any(type(config[k]) is not int or config[k] < v for k, v in limits.items()):
        raise ValueError("Expected integer walkers>=4, iterations>=1, shots>=1, dimension>=1 and seed>=0")
    solver = config["solver"]
    if (not isinstance(solver, dict) or set(solver) != {"block", "iteration", "tolerance", "carryover_ratio"} or
            any(type(solver[k]) is not int or solver[k] < 1 for k in ("block", "iteration")) or
            any(type(solver[k]) not in (int, float) or not math.isfinite(solver[k]) or solver[k] <= 0
                for k in ("tolerance", "carryover_ratio")) or solver["carryover_ratio"] > 1):
        raise ValueError("Expected positive solver block, iteration, tolerance and carryover_ratio<=1")
    return config


def prepare(args):
    import ffsim
    from pyscf import ao2mo, cc
    from pyscf.tools import fcidump

    config = configuration(args.config)
    mf = fcidump.to_scf(str(args.fcidump))
    mf.verbose = 0
    mf.kernel()
    if not mf.converged or mf.mol.spin != 0 or mf.mol.nelectron % 2:
        raise ValueError("This example requires converged closed-shell RHF integrals")
    coupled = cc.CCSD(mf).run(verbose=0)
    if not coupled.converged:
        raise ValueError("CCSD initialization did not converge")
    orbitals = mf.mo_coeff
    norb = orbitals.shape[1]
    nelec = mf.mol.nelectron // 2
    if not 1 <= norb <= 30:
        raise ValueError("This example supports up to 30 spatial orbitals")
    h1 = orbitals.T @ mf.get_hcore() @ orbitals
    h2 = ao2mo.restore(1, ao2mo.kernel(mf._eri, orbitals), norb)
    pairs = ([(i, i + 1) for i in range(norb - 1)], [(i, i) for i in range(0, norb, 4)])
    rng = np.random.default_rng(config["seed"])
    population = []
    for index in range(config["walkers"]):
        t2 = coupled.t2 if index == 0 else coupled.t2 + rng.uniform(-0.1, 0.1, coupled.t2.shape)
        expanded = ffsim.UCJOpSpinBalanced.from_t_amplitudes(t2, n_reps=2, interaction_pairs=pairs)
        operator = ffsim.UCJOpSpinBalanced(diag_coulomb_mats=expanded.diag_coulomb_mats[:-1],
                    orbital_rotations=expanded.orbital_rotations[:-1],
                    final_orbital_rotation=expanded.orbital_rotations[-1])
        population.append(operator.to_parameters(interaction_pairs=pairs).tolist())
    problem = Path("problem")
    problem.mkdir()
    fcidump.from_integrals(str(problem / "fcidump.txt"), h1, h2, norb, (nelec, nelec))
    write(problem / "problem.json", dict(config=config, norb=norb, nelec=nelec,
          nuclear_energy=float(mf.energy_nuc()), input_sha256=digest(args.fcidump), prepare=allocation()))
    write("state.json", dict(config=config, fcidump_sha256=digest(args.fcidump), iteration=0,
          population=population, energies=[], carryover=[], history=[]))
    emit(problem=file(problem), state=file("state.json"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--fcidump", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    prepare(parser.parse_args())


if __name__ == "__main__":
    main()
