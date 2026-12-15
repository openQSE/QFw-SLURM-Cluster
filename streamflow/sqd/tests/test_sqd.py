import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "cwl/scripts"))

from prepare import configuration, prepare
from propose import propose, trial_population
from sample import provider_for_service, sample
from select_walkers import select
from solve import determinant_basis
from sqd_io import allocation, digest, read, write
from sqd_sampler import compile_for_target, filter_reset_mitigation_counts, two_qubit_gate_count


class SQDTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        previous = Path.cwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, previous)
        environment = patch.dict(os.environ, {"SLURM_JOB_ID": "123", "SLURM_JOB_NODELIST": "c1"})
        environment.start()
        self.addCleanup(environment.stop)
        self.config = json.loads((ROOT / "settings.json").read_text())
        self.state = dict(config=self.config, iteration=0, population=np.arange(12).reshape(4, 3).tolist(),
                          energies=[], carryover=[], history=[])

    def test_configuration_rejects_invalid_bounds_and_unknown_keys(self):
        for name, value in (("walkers", 3), ("iterations", 0), ("shots", -1), ("seed", True), ("typo", 1)):
            config = dict(self.config, **{name: value})
            write("config.json", config)
            with self.subTest(name=name), self.assertRaises(ValueError):
                configuration("config.json")

    def test_initial_population_is_preserved_without_aliasing(self):
        result = trial_population(self.state)
        np.testing.assert_array_equal(result, self.state["population"])
        result[0, 0] = 999
        self.assertEqual(self.state["population"][0][0], 0)

    def test_solver_configuration_rejects_invalid_values(self):
        cases = [("block", 0), ("iteration", True), ("tolerance", 0), ("tolerance", float("nan")),
                 ("carryover_ratio", 1.1), ("carryover_ratio", True), ("typo", 1)]
        for name, value in cases:
            config = deepcopy(self.config)
            config["solver"][name] = value
            Path("config.json").write_text(json.dumps(config))
            with self.subTest(name=name, value=value), self.assertRaisesRegex(ValueError, "solver"):
                configuration("config.json")

    def test_mutation_is_reproducible_and_uses_previous_energies(self):
        self.state.update(iteration=1, energies=[0, 1, 2, 3])
        first = trial_population(self.state)
        np.testing.assert_array_equal(first, trial_population(self.state))
        self.state["energies"] = [3, 2, 1, 0]
        self.assertFalse(np.array_equal(first, trial_population(self.state)))

    def test_basis_preserves_carryover_and_respects_dimension(self):
        problem = dict(norb=2, nelec=1, config=dict(dimension=4))
        basis = determinant_basis({"0101": 100}, problem, [2], 24)
        self.assertEqual(basis, [1, 2])
        self.assertLessEqual(len(basis) ** 2, 4)

    def test_basis_rejects_invalid_counts_and_carryover(self):
        problem = dict(norb=2, nelec=1, config=dict(dimension=4))
        for counts in ({}, {"01": 10}, {"01x1": 10}, {"0101": 0}, {"0101": True}):
            with self.subTest(counts=counts), self.assertRaises(ValueError):
                determinant_basis(counts, problem, [], 24)
        with self.assertRaisesRegex(ValueError, "carryover"):
            determinant_basis({"0101": 100}, problem, [3], 24)

    def results(self, energies, iteration=1):
        paths = []
        for index, energy in enumerate(energies):
            path = self.root / f"result-{iteration}-{index}"
            path.mkdir()
            write(path / "result.json", dict(walker=index, iteration=iteration, energy=energy,
                      parameters=[100 + index] * 3, carryover=[2]))
            paths.append(path)
        return paths

    def test_selection_carries_state_into_next_iteration(self):
        write("input.json", self.state)
        select(argparse.Namespace(state=Path("input.json"), results=self.results([-1, -2, -3, -4])))
        state = read("state.json")
        self.assertEqual(state["best_energy"], -4)
        self.assertEqual(state["carryover"], [2])
        self.assertEqual(state["iteration"], 1)
        population = deepcopy(state["population"])
        write("input.json", state)
        select(argparse.Namespace(state=Path("input.json"), results=self.results([0, 0, 0, 0], 2)))
        state = read("state.json")
        self.assertEqual(state["population"], population)
        self.assertEqual(state["best_energy"], -4)
        self.assertEqual(len(state["history"]), 2)
        self.assertEqual(state["iteration"], 2)

    def test_selection_rejects_missing_or_wrong_iteration(self):
        write("input.json", self.state)
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            select(argparse.Namespace(state=Path("input.json"), results=self.results([-1, -2, -3])))
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            select(argparse.Namespace(state=Path("input.json"), results=self.results([-1] * 4, 2)))

    def test_sampling_requires_reservation_and_unchanged_circuit(self):
        with patch.dict(os.environ, {"QFW_RESERVATIONS": "[]"}), self.assertRaisesRegex(ValueError, "reservation"):
            sample(argparse.Namespace())
        (self.root / "circuit.qpy").write_bytes(b"changed")
        write(self.root / "request.json", dict(circuit_sha256="wrong"))
        with patch.dict(os.environ, {"QFW_RESERVATIONS": '[["nwqsim","id"]]'}), self.assertRaisesRegex(ValueError, "Circuit"):
            sample(argparse.Namespace(request=self.root))

    def test_allocation_is_required(self):
        with patch.dict(os.environ, {"SLURM_JOB_ID": ""}), self.assertRaises(RuntimeError):
            allocation()

    def test_h2_preparation_and_lucj_requests(self):
        from qiskit import qpy
        from qiskit.quantum_info import Statevector

        write("config.json", self.config)
        prepare(argparse.Namespace(config=Path("config.json"), fcidump=ROOT / "cwl/data/h2.FCIDUMP"))
        problem = read("problem/problem.json")
        self.assertEqual((problem["norb"], problem["nelec"]), (2, 1))
        propose(argparse.Namespace(problem=Path("problem"), state=Path("state.json")))
        output = read("cwl.output.json")
        self.assertEqual(set(output), {"requests"})
        self.assertEqual([Path(item["path"]).name for item in output["requests"]],
                         ["walker-0", "walker-1", "walker-2", "walker-3"])
        requests = output["requests"]
        self.assertEqual(len(requests), 4)
        for entry in requests:
            directory = Path(entry["path"])
            with (directory / "circuit.qpy").open("rb") as stream:
                circuit, = qpy.load(stream)
            self.assertEqual(circuit.num_qubits, 4)
            self.assertEqual(read(directory / "request.json")["circuit_sha256"], digest(directory / "circuit.qpy"))
            if directory.name == "walker-0":
                probabilities = Statevector.from_instruction(circuit.remove_final_measurements(inplace=False)).probabilities()
                expected = np.zeros(16)
                expected[[5, 6, 9, 10]] = [0.2530308589806405, 0.25697504220178935,
                                          0.25697504220178946, 0.2330190566157809]
                np.testing.assert_allclose(probabilities, expected, atol=1e-8, rtol=0)

    def test_circuit_configuration_defaults_and_validation(self):
        write("config.json", self.config)
        parsed = configuration("config.json")
        self.assertEqual(parsed["circuit"], {
            "n_lucj_layers": 1,
            "use_reset_mitigation": False,
            "optimization_level": 3,
            "sabre_max_iterations": 8,
            "sabre_swap_trials": 10,
            "sabre_layout_trials": 1024,
        })
        custom = deepcopy(self.config)
        custom["circuit"] = {"n_lucj_layers": 2, "use_reset_mitigation": True, "optimization_level": 2}
        write("custom.json", custom)
        parsed_custom = configuration("custom.json")
        self.assertEqual(parsed_custom["circuit"]["n_lucj_layers"], 2)
        self.assertTrue(parsed_custom["circuit"]["use_reset_mitigation"])
        self.assertEqual(parsed_custom["circuit"]["optimization_level"], 2)
        for bad in (
            {"n_lucj_layers": 0},
            {"n_lucj_layers": True},
            {"use_reset_mitigation": 1},
            {"optimization_level": 4},
            {"sabre_layout_trials": 0},
            {"unknown": 1},
        ):
            config = deepcopy(self.config)
            config["circuit"] = bad
            write("bad.json", config)
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "circuit"):
                configuration("bad.json")

    def test_target_aware_and_simulator_compilation_modes(self):
        from qiskit import qpy
        from qiskit.circuit import Parameter
        from qiskit.circuit.library import CZGate, Measure, RGate
        from qiskit.transpiler import Target

        config = deepcopy(self.config)
        config["circuit"] = {"n_lucj_layers": 2, "sabre_layout_trials": 16}
        write("config.json", config)
        prepare(argparse.Namespace(config=Path("config.json"), fcidump=ROOT / "cwl/data/h2.FCIDUMP"))
        propose(argparse.Namespace(problem=Path("problem"), state=Path("state.json")))
        with Path("walker-0/circuit.qpy").open("rb") as stream:
            circuit, = qpy.load(stream)

        # 4-qubit coupled IQM-like target -> target-aware compilation
        edges = [(0, 1), (1, 0), (1, 2), (2, 1), (2, 3), (3, 2), (0, 3), (3, 0)]
        target_4q = Target(num_qubits=4)
        theta, phi = Parameter("theta"), Parameter("phi")
        target_4q.add_instruction(RGate(theta, phi), {(i,): None for i in range(4)})
        target_4q.add_instruction(CZGate(), {edge: None for edge in edges})
        target_4q.add_instruction(Measure(), {(i,): None for i in range(4)})

        compiled, mode = compile_for_target(
            circuit, target_4q, "device: iqm test-4q", "iqm",
            optimization_level=3, max_iterations=4, swap_trials=4, layout_trials=16,
        )
        self.assertEqual(mode, "target-aware")
        self.assertEqual(compiled.num_qubits, 4)
        self.assertTrue(set(compiled.count_ops()).issubset({"r", "cz", "measure", "barrier"}))
        self.assertGreater(two_qubit_gate_count(compiled), 0)

        # Generic simulator target -> generic-basis fallback, no qubit expansion
        sim_compiled, sim_mode = compile_for_target(
            circuit, Target(num_qubits=400), "generic: no metadata", "nwqsim",
            optimization_level=3,
        )
        self.assertEqual(sim_mode, "generic-basis")
        self.assertEqual(sim_compiled.num_qubits, 4)

        # fake-iqm with larger target than circuit -> generic-basis fallback
        target_20q = Target(num_qubits=20)
        target_20q.add_instruction(RGate(theta, phi), {(i,): None for i in range(20)})
        target_20q.add_instruction(CZGate(), {(i, i + 1): None for i in range(19)})
        target_20q.add_instruction(Measure(), {(i,): None for i in range(20)})
        fake_compiled, fake_mode = compile_for_target(
            circuit, target_20q, "device: fake-iqm 20q", "fake-iqm",
            optimization_level=3,
        )
        self.assertEqual(fake_mode, "generic-basis")
        self.assertEqual(fake_compiled.num_qubits, 4)

    def test_reset_mitigation_counts_filtering(self):
        filtered = filter_reset_mitigation_counts({"0000 0101": 70, "0001 0101": 20, "0000 1010": 10})
        self.assertEqual(filtered, {"0101": 70, "1010": 10})
        with self.assertRaisesRegex(RuntimeError, "removed all samples"):
            filter_reset_mitigation_counts({"0001 0101": 10})
        with self.assertRaisesRegex(RuntimeError, "two classical registers"):
            filter_reset_mitigation_counts({"0101": 10})

    def test_provider_for_service_supports_arbitrary_qpu_ids(self):
        self.assertEqual(provider_for_service("nwqsim"), "nwqsim")
        self.assertEqual(provider_for_service("fake-iqm"), "fake-iqm")
        self.assertEqual(provider_for_service("iqm-ornl-20q"), "iqm")
        self.assertEqual(provider_for_service("iqm-emerald-54q"), "iqm")
        self.assertEqual(provider_for_service("ibm-156-nh"), "ibm")
        self.assertEqual(provider_for_service("custom-qpu-30q"), "custom-qpu-30q")
