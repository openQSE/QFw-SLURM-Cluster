"""Tests for qfw_compss that need neither QFw nor COMPSs.

A stub ``qfw_qiskit`` backs the primitives with Qiskit's statevector ones, and
a ``defw-python`` shim runs the child under this interpreter. What is tested
is the qfw_compss side: the session, the child's lifecycle, the request
protocol and the failure paths. Run from QFw-SLURM-Cluster with:

	python3 -m unittest discover -s compss/tests -v
"""

import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
from qiskit import QuantumCircuit
from qiskit.circuit import Parameter
from qiskit.primitives import StatevectorEstimator
from qiskit.quantum_info import SparsePauliOp

COMPSS_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(COMPSS_DIR))

from qfw_compss import QFwClient, QFwError, QFwSession  # noqa: E402
from qfw_compss import _server, launch  # noqa: E402
from qfw_compss._gateway import KEY_ENV, quit_gateway  # noqa: E402
from qfw_compss.launch import build_command  # noqa: E402
from qfw_compss.session import SESSION_ENV  # noqa: E402

STUB = textwrap.dedent('''
	import os
	import time
	from pathlib import Path
	from types import SimpleNamespace
	from qiskit.primitives import StatevectorEstimator, StatevectorSampler

	def _mark(what):
		with open(os.environ["STUB_MARKS"], "a") as marks:
			marks.write(f"{what} {os.getpid()}\\n")

	class QFwBackend:
		def __init__(self, provider=None, service_id=None):
			if provider == "broken":
				raise RuntimeError("no QPM for provider broken")
			self.provider = provider
			self.name = f"stub-{provider}"
			self.options = SimpleNamespace(reservation_id="r-1")
			self.qpm = SimpleNamespace(name="stub-qpm")
			_mark("connect")

		def shutdown(self):
			_mark("shutdown")
			if self.provider == "bad-shutdown":
				raise RuntimeError("QPM binding would not close")
			# Like QFw: me.exit() ends the DEFw process from here.
			os._exit(0)

	class QFwEstimatorV2:
		def __init__(self, backend=None, options=None):
			self._inner = StatevectorEstimator(
				default_precision=(options or {}).get("default_precision", 0.0))

		def run(self, pubs, precision=None):
			if any(getattr(pub[0], "name", "") == "crash" for pub in pubs):
				os._exit(3)
			if any(getattr(pub[0], "name", "") == "hang" for pub in pubs):
				time.sleep(600)
			if any(getattr(pub[0], "name", "") == "fail" for pub in pubs):
				raise ValueError("estimator refused the circuit")
			return self._inner.run(pubs, precision=precision)

	class QFwSamplerV2:
		def __init__(self, backend=None, options=None):
			self._inner = StatevectorSampler(
				default_shots=(options or {}).get("default_shots", 1024))

		def run(self, pubs, shots=None):
			return self._inner.run(pubs, shots=shots)
''')


class NotInTheChild:
	"""Pickled by reference to this module, which the child cannot import."""


def ansatz(name="ansatz"):
	theta = Parameter("theta")
	circuit = QuantumCircuit(2, name=name)
	circuit.ry(theta, 0)
	circuit.cx(0, 1)
	return circuit


class ClientTest(unittest.TestCase):
	def setUp(self):
		self.tmp = Path(tempfile.mkdtemp())
		stub = self.tmp / "stub" / "qfw_qiskit"
		stub.mkdir(parents=True)
		(stub / "__init__.py").write_text(STUB)
		shim = self.tmp / "bin" / "defw-python"
		shim.parent.mkdir()
		shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
		shim.chmod(shim.stat().st_mode | stat.S_IXUSR)
		self.marks = self.tmp / "marks"
		environment = {
			"PATH": f"{shim.parent}{os.pathsep}{os.environ['PATH']}",
			"PYTHONPATH": f"{stub.parent}{os.pathsep}{COMPSS_DIR}",
			"STUB_MARKS": str(self.marks),
			"QFW_RESERVATIONS": '[["nwqsim", "r-1"]]',
			"SLURM_PROCID": "0",
			"DEFW_LISTEN_PORT": "4000",
		}
		self.session = QFwSession(environment, self.tmp / "scratch")

	def marked(self, what):
		if not self.marks.exists():
			return []
		return [line.split()[1] for line in self.marks.read_text().splitlines()
				if line.split()[0] == what]

	def clients_left(self):
		clients = self.tmp / "scratch" / "clients"
		return list(clients.iterdir()) if clients.exists() else []

	def test_estimator_matches_statevector(self):
		observables = [SparsePauliOp("ZZ"), SparsePauliOp("XI")]
		values = [[0.3], [1.2]]
		expected = StatevectorEstimator().run(
			[(ansatz(), observables, values)]).result()
		with QFwClient(self.session, provider="nwqsim") as qfw:
			self.assertEqual(qfw.info["host"], os.uname().nodename)
			self.assertEqual(qfw.info["reservation_id"], "r-1")
			estimator = qfw.estimator()
			for _ in range(3):
				result = estimator.run([(ansatz(), observables, values)]).result()
			np.testing.assert_allclose(result[0].data.evs, expected[0].data.evs)
			self.assertEqual(qfw.calls, 3)
		self.assertEqual(len(self.marked("connect")), 1)
		self.assertEqual(self.marked("shutdown"), self.marked("connect"))
		self.assertEqual(self.clients_left(), [])

	def test_sampler(self):
		circuit = QuantumCircuit(1)
		circuit.x(0)
		circuit.measure_all()
		with QFwClient(self.session) as qfw:
			result = qfw.sampler(default_shots=64).run([circuit]).result()
		self.assertEqual(result[0].data.meas.get_counts(), {"1": 64})

	def test_failed_call_keeps_client_usable(self):
		observable = SparsePauliOp("ZZ")
		with self.assertRaises(QFwError) as raised:
			with QFwClient(self.session) as qfw:
				estimator = qfw.estimator()
				with self.assertRaisesRegex(QFwError, "refused the circuit"):
					estimator.run([(ansatz("fail"), observable, [0.1])]).result()
				estimator.run([(ansatz(), observable, [0.1])]).result()
				raise QFwError("the task gives up")
		self.assertIn("gives up", str(raised.exception))
		self.assertEqual(len(self.marked("shutdown")), 1)
		self.assertEqual(len(self.clients_left()), 1)

	def test_child_crash(self):
		with QFwClient(self.session) as qfw:
			with self.assertRaisesRegex(QFwError, "exited with status 3"):
				qfw.estimator().run(
					[(ansatz("crash"), SparsePauliOp("ZZ"), [0.1])]).result()
		self.assertEqual(self.marked("shutdown"), [])
		[left] = self.clients_left()
		self.assertTrue((left / "output.log").exists())

	def test_call_after_child_crash(self):
		with QFwClient(self.session) as qfw:
			pub = (ansatz("crash"), SparsePauliOp("ZZ"), [0.1])
			with self.assertRaises(QFwError):
				qfw.estimator().run([pub]).result()
			with self.assertRaisesRegex(QFwError, "closed"):
				qfw.estimator().run([pub]).result()

	def test_child_killed_between_calls(self):
		with QFwClient(self.session) as qfw:
			os.killpg(qfw._proc.pid, signal.SIGKILL)
			qfw._proc.wait()
			pub = (ansatz(), SparsePauliOp("ZZ"), [0.1])
			with self.assertRaisesRegex(QFwError, "exited with status"):
				qfw.estimator().run([pub]).result()
		self.assertEqual(len(self.clients_left()), 1)

	def test_request_the_child_cannot_unpickle(self):
		with QFwClient(self.session) as qfw:
			with self.assertRaisesRegex(QFwError, "ModuleNotFoundError"):
				qfw._call("estimator", {}, [NotInTheChild()], {})
			qfw.estimator().run(
				[(ansatz(), SparsePauliOp("ZZ"), [0.1])]).result()
		self.assertEqual(len(self.marked("shutdown")), 1)

	def test_hung_child_is_killed(self):
		started = time.time()
		with QFwClient(self.session, call_timeout=2) as qfw:
			pid = qfw._proc.pid
			with self.assertRaisesRegex(QFwError, "no answer"):
				qfw.estimator().run(
					[(ansatz("hang"), SparsePauliOp("ZZ"), [0.1])]).result()
		self.assertLess(time.time() - started, 60)
		with self.assertRaises(ProcessLookupError):
			os.killpg(pid, 0)
		self.assertEqual(len(self.clients_left()), 1)

	def test_connect_failure(self):
		with self.assertRaisesRegex(QFwError, "no QPM for provider broken"):
			QFwClient(self.session, provider="broken")
		self.assertEqual(len(self.clients_left()), 1)

	def test_failed_shutdown_keeps_directory(self):
		with QFwClient(self.session, provider="bad-shutdown"):
			pass
		[left] = self.clients_left()
		self.assertIn("would not close", (left / "output.log").read_text())

	def test_close_twice(self):
		qfw = QFwClient(self.session)
		qfw.close()
		qfw.close()
		with self.assertRaisesRegex(QFwError, "closed"):
			qfw.estimator().run(
				[(ansatz(), SparsePauliOp("ZZ"), [0.1])]).result()

	def test_session_round_trip(self):
		self.assertNotIn("SLURM_PROCID", self.session.environment)
		self.assertNotIn("DEFW_LISTEN_PORT", self.session.environment)
		path = self.tmp / "session.json"
		self.session.save(path)
		self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
		loaded = QFwSession.load(path)
		self.assertEqual(loaded.environment, self.session.environment)
		env = loaded.child_environment(self.tmp / "c" / "logs")
		self.assertNotEqual(env["DEFW_LISTEN_PORT"], "4000")
		self.assertEqual(env["DEFW_LOG_DIR"], str(self.tmp / "c" / "logs"))
		self.assertTrue(env["DEFW_AGENT_NAME"].endswith("_c"))
		self.assertEqual(json.loads(env["QFW_RESERVATIONS"]),
						 [["nwqsim", "r-1"]])


class GatewayTest(unittest.TestCase):
	"""A real _gateway.py under the defw-python shim, with the stub QFw."""

	setUp = ClientTest.setUp
	marked = ClientTest.marked
	clients_left = ClientTest.clients_left

	def start_gateway(self, key="ab" * 32):
		address_file = self.tmp / "gateway.json"
		env = dict(self.session.environment, **{KEY_ENV: key})
		self.log = (self.tmp / "gateway.log").open("wb")
		self.addCleanup(self.log.close)
		self.gateway = subprocess.Popen(
			["defw-python", str(COMPSS_DIR / "qfw_compss" / "_gateway.py"),
			 str(address_file)],
			env=dict(os.environ, **env), stdout=self.log,
			stderr=subprocess.STDOUT)
		self.addCleanup(self.kill_gateway)
		deadline = time.time() + 60
		while not address_file.exists():
			self.assertIsNone(self.gateway.poll(), self.gateway_log())
			self.assertLess(time.time(), deadline)
			time.sleep(0.05)
		address = json.loads(address_file.read_text())["address"]
		self.session.gateway = {"address": address, "key": key,
								"log": str(self.tmp / "gateway.log")}
		self.address_file = address_file

	def gateway_log(self):
		path = self.tmp / "gateway.log"
		return path.read_text() if path.exists() else ""

	def kill_gateway(self):
		if self.gateway.poll() is None:
			self.gateway.kill()
			self.gateway.wait()

	def quit(self):
		quit_gateway(self.session.gateway["address"],
					 bytes.fromhex(self.session.gateway["key"]))
		self.assertEqual(self.gateway.wait(timeout=30), 0, self.gateway_log())

	def test_backend_is_reused_and_shut_down_once(self):
		self.start_gateway()
		observable = SparsePauliOp("ZZ")
		expected = StatevectorEstimator().run(
			[(ansatz(), observable, [0.3])]).result()[0].data.evs
		warm = []
		for _ in range(3):
			with QFwClient(self.session) as qfw:
				self.assertEqual(qfw.info["via"], "gateway")
				self.assertEqual(qfw.info["pid"], self.gateway.pid)
				warm.append(qfw.info["warm"])
				result = qfw.estimator().run(
					[(ansatz(), observable, [0.3])]).result()
				np.testing.assert_allclose(result[0].data.evs, expected)
		self.assertEqual(warm, [False, True, True])
		self.assertEqual(self.marked("connect"), [str(self.gateway.pid)])
		self.assertEqual(self.marked("shutdown"), [])
		self.assertEqual(self.clients_left(), [])
		self.quit()
		self.assertEqual(self.marked("shutdown"), [str(self.gateway.pid)])
		self.assertFalse(self.address_file.exists())

	def test_concurrent_clients_get_backends_of_their_own(self):
		self.start_gateway()
		first = QFwClient(self.session)
		second = QFwClient(self.session)
		with first, second:
			self.assertFalse(first.info["warm"])
			self.assertFalse(second.info["warm"])
		self.assertEqual(len(self.marked("connect")), 2)
		with QFwClient(self.session) as qfw:
			self.assertTrue(qfw.info["warm"])
		self.quit()
		self.assertEqual(len(self.marked("shutdown")), 1)

	def test_backends_are_kept_per_provider(self):
		self.start_gateway()
		with QFwClient(self.session, provider="nwqsim"):
			pass
		with QFwClient(self.session, provider="fake-iqm") as qfw:
			self.assertFalse(qfw.info["warm"])
		self.assertEqual(len(self.marked("connect")), 2)

	def test_failures_leave_the_gateway_serving(self):
		self.start_gateway()
		with self.assertRaisesRegex(QFwError, "no QPM for provider broken"):
			QFwClient(self.session, provider="broken")
		with QFwClient(self.session) as qfw:
			estimator = qfw.estimator()
			with self.assertRaisesRegex(QFwError, "refused the circuit"):
				estimator.run(
					[(ansatz("fail"), SparsePauliOp("ZZ"), [0.1])]).result()
			with self.assertRaisesRegex(QFwError, "ModuleNotFoundError"):
				qfw._call("estimator", {}, [NotInTheChild()], {})
			estimator.run([(ansatz(), SparsePauliOp("ZZ"), [0.1])]).result()
		self.assertIsNone(self.gateway.poll())

	def test_sampler(self):
		self.start_gateway()
		circuit = QuantumCircuit(1)
		circuit.x(0)
		circuit.measure_all()
		with QFwClient(self.session, gateway=True) as qfw:
			result = qfw.sampler(default_shots=64).run([circuit]).result()
		self.assertEqual(result[0].data.meas.get_counts(), {"1": 64})

	def test_wrong_key(self):
		self.start_gateway()
		self.session.gateway["key"] = "cd" * 32
		with self.assertRaisesRegex(QFwError, "cannot reach the QFw gateway"):
			QFwClient(self.session, gateway=True)
		with QFwClient(self.session) as qfw:
			self.assertEqual(qfw.info["via"], "child")
			self.assertIn("AuthenticationError", qfw.info["gateway_error"])
		self.assertEqual(self.marked("connect"), self.marked("shutdown"))

	def test_gateway_gone_falls_back_to_a_child(self):
		self.start_gateway()
		self.quit()
		with QFwClient(self.session) as qfw:
			self.assertEqual(qfw.info["via"], "child")
			self.assertNotEqual(qfw.info["pid"], self.gateway.pid)
		with self.assertRaisesRegex(QFwError, "cannot reach"):
			QFwClient(self.session, gateway=True)

	def test_gateway_dies_under_a_client(self):
		self.start_gateway()
		with QFwClient(self.session) as qfw:
			self.kill_gateway()
			with self.assertRaisesRegex(QFwError, "closed the connection"):
				qfw.estimator().run(
					[(ansatz(), SparsePauliOp("ZZ"), [0.1])]).result()

	def test_hung_call_times_out(self):
		self.start_gateway()
		started = time.time()
		with QFwClient(self.session, call_timeout=2) as qfw:
			with self.assertRaisesRegex(QFwError, "no answer from the QFw gateway"):
				qfw.estimator().run(
					[(ansatz("hang"), SparsePauliOp("ZZ"), [0.1])]).result()
		self.assertLess(time.time() - started, 30)
		# The gateway still serves other clients meanwhile.
		with QFwClient(self.session) as other:
			self.assertFalse(other.info["warm"])

	def test_gateway_false_always_starts_a_child(self):
		self.start_gateway()
		with QFwClient(self.session, gateway=False) as qfw:
			self.assertEqual(qfw.info["via"], "child")

	def test_launcher_starts_and_stops_it_through_qfw_srun(self):
		# A qfw-srun that drops its own options and runs the rest under
		# defw-python, as the real one does inside the job step.
		srun = self.tmp / "bin" / "qfw-srun"
		srun.write_text('#!/bin/sh\nwhile case "$1" in --*) true;; *) false;; '
						'esac; do shift; done\nexec defw-python "$@"\n')
		srun.chmod(srun.stat().st_mode | stat.S_IXUSR)
		env = dict(self.session.environment)
		with mock.patch.dict(os.environ, env), mock.patch("builtins.print"):
			proc, entry = launch._start_gateway(self.tmp / "gw", None, "c1")
			self.addCleanup(lambda: proc.poll() is None and proc.kill())
			self.session.gateway = entry
			with QFwClient(self.session, gateway=True) as qfw:
				self.assertEqual(qfw.info["via"], "gateway")
			launch._stop_gateway(proc, entry)
		self.assertEqual(proc.returncode, 0)
		self.assertEqual(len(self.marked("shutdown")), 1)
		self.assertIn("stopping after 1 clients and 1 backends",
					  Path(entry["log"]).read_text())

	def test_session_keeps_the_gateway_but_never_shows_the_key(self):
		self.start_gateway()
		path = self.tmp / "session.json"
		self.session.save(path)
		loaded = QFwSession.load(path)
		self.assertEqual(loaded.gateway, self.session.gateway)
		self.assertNotIn(self.session.gateway["key"], repr(loaded))


class WholeCircuitsTest(unittest.TestCase):
	"""The workaround for DEFw v2 dropping OpenQASM 2 of 64 KiB or more."""

	def setUp(self):
		self.sent = []
		qpm = SimpleNamespace(
			qpm_properties={"x": 1},
			async_run=lambda info, **kw: self.sent.append((info, kw)) or "cid",
			sync_run=lambda info, **kw: self.sent.append((info, kw)) or "done")
		self.qpm = _server._WholeCircuits(qpm)

	def test_long_qasm_goes_in_the_circuit_field(self):
		qasm = "OPENQASM 2.0;\n" + "x q[0];\n" * 9000
		self.assertGreaterEqual(len(qasm), _server.LONG_QASM)
		info = {"qasm": qasm, "num_shots": 10}
		self.assertEqual(self.qpm.async_run(info, reservation_id=7), "cid")
		sent, kwargs = self.sent[0]
		self.assertEqual(sent, {"num_shots": 10, "circuit": {
			"format": "openqasm2", "data": qasm}})
		self.assertEqual(kwargs, {"reservation_id": 7})
		# The caller's info is left as it was.
		self.assertEqual(info["qasm"], qasm)
		self.qpm.sync_run(info)
		self.assertIn("circuit", self.sent[1][0])

	def test_short_qasm_and_other_formats_pass_unchanged(self):
		short = {"qasm": "OPENQASM 2.0;", "num_shots": 1}
		qpy = {"circuit": {"format": "qpy", "data": "AAAA"}, "qasm": "x" * 70000}
		for info in (short, qpy, None):
			self.qpm.async_run(info)
			self.assertIs(self.sent[-1][0], info)

	def test_other_attributes_reach_the_client(self):
		self.assertEqual(self.qpm.qpm_properties, {"x": 1})


class LaunchTest(unittest.TestCase):
	def test_master_port_is_outside_the_ephemeral_range(self):
		port = launch._free_master_port()
		self.assertGreaterEqual(port, 30000)
		self.assertLess(port, 32000)

	def args(self, **overrides):
		values = dict(
			sc_cfg="qfw-cluster", cpus_per_node=4, worker_in_master_cpus=0,
			worker_in_master_memory=2048, working_dir="/w", log_dir="/l",
			log_level="off", pythonpath=["/app/src"], launch_option=[], tracing=False,
			application="/x/app.py", arguments=["--flag", "1"], master_port=30001)
		values.update(overrides)
		return SimpleNamespace(**values)

	def test_master_is_not_a_worker(self):
		command = build_command(self.args(), ["c1", "c2", "c3"], "c1")
		self.assertIn("--worker_nodes=c2 c3", command)
		self.assertIn("--master_port=30001", command)
		self.assertIn("--worker_in_master_cpus=0", command)
		self.assertIn("--pythonpath=/x:/app/src", command)
		self.assertEqual(command[-3:], ["/x/app.py", "--flag", "1"])

	def test_tracing_is_off_unless_asked_for(self):
		hosts = ["c1", "c2"]
		self.assertNotIn("--tracing=true", build_command(self.args(), hosts, "c1"))
		self.assertIn(
			"--tracing=true", build_command(self.args(tracing=True), hosts, "c1"))

	def test_single_node_runs_tasks_on_the_master(self):
		command = build_command(self.args(), ["c1"], "c1")
		self.assertIn("--worker_nodes=", command)
		self.assertIn("--worker_in_master_cpus=4", command)


class LaunchMainTest(unittest.TestCase):
	def test_session_reaches_compss_and_is_removed(self):
		tmp = Path(tempfile.mkdtemp())
		seen = {}

		def fake_run(command, **kwargs):
			if command[0] == "scontrol":
				return SimpleNamespace(stdout="c1 c2\n", returncode=0)
			path = Path(kwargs["env"][SESSION_ENV])
			seen["session"] = QFwSession.load(path)
			seen["path"] = path
			return SimpleNamespace(returncode=7)

		session = QFwSession({"QFW_RESERVATIONS": "x"}, tmp / "qfw")
		environment = {"SLURM_JOB_NODELIST": "c[1-2]", "SLURM_JOB_ID": "5"}
		self.addCleanup(os.chdir, os.getcwd())
		os.chdir(tmp)
		with mock.patch.object(launch.subprocess, "run", fake_run), \
				mock.patch.object(QFwSession, "capture", return_value=session), \
				mock.patch.object(launch.socket, "gethostname", return_value="c1"), \
				mock.patch.dict(os.environ, environment):
			status = launch.main(["--working-dir", "w", "--no-gateway", "/x/app.py"])
		self.assertEqual(status, 7)
		self.assertTrue(seen["path"].is_absolute())
		self.assertEqual(seen["session"].environment["QFW_RESERVATIONS"], "x")
		self.assertFalse(seen["path"].exists())

	def test_gateway_is_in_the_session_and_stopped_after_compss(self):
		tmp = Path(tempfile.mkdtemp())
		seen = {}
		entry = {"address": ["c1", 4321], "key": "ab" * 32, "log": "/l"}
		proc = object()

		def fake_run(command, **kwargs):
			if command[0] == "scontrol":
				return SimpleNamespace(stdout="c1 c2\n", returncode=0)
			seen["session"] = QFwSession.load(kwargs["env"][SESSION_ENV])
			self.assertNotIn(launch.KEY_ENV, kwargs["env"])
			return SimpleNamespace(returncode=0)

		session = QFwSession({"QFW_RESERVATIONS": "x"}, tmp / "qfw")
		environment = {"SLURM_JOB_NODELIST": "c[1-2]", "SLURM_JOB_ID": "5"}
		self.addCleanup(os.chdir, os.getcwd())
		os.chdir(tmp)
		with mock.patch.object(launch.subprocess, "run", fake_run), \
				mock.patch.object(QFwSession, "capture", return_value=session), \
				mock.patch.object(launch, "_start_gateway",
								  return_value=(proc, entry)) as start, \
				mock.patch.object(launch, "_stop_gateway") as stop, \
				mock.patch.object(launch.socket, "gethostname", return_value="c1"), \
				mock.patch.dict(os.environ, environment), \
				mock.patch("builtins.print"):
			self.assertEqual(launch.main(["--working-dir", "w", "/x/app.py"]), 0)
		self.assertEqual(start.call_args.args[2], "c1")
		self.assertEqual(seen["session"].gateway, entry)
		stop.assert_called_once_with(proc, entry)

	def test_no_gateway(self):
		tmp = Path(tempfile.mkdtemp())

		def fake_run(command, **kwargs):
			if command[0] == "scontrol":
				return SimpleNamespace(stdout="c1\n", returncode=0)
			self.assertIsNone(QFwSession.load(kwargs["env"][SESSION_ENV]).gateway)
			return SimpleNamespace(returncode=0)

		session = QFwSession({}, tmp / "qfw")
		self.addCleanup(os.chdir, os.getcwd())
		os.chdir(tmp)
		with mock.patch.object(launch.subprocess, "run", fake_run), \
				mock.patch.object(QFwSession, "capture", return_value=session), \
				mock.patch.object(launch, "_start_gateway") as start, \
				mock.patch.object(launch.socket, "gethostname", return_value="c1"), \
				mock.patch.dict(os.environ, {"SLURM_JOB_NODELIST": "c1"}), \
				mock.patch("builtins.print"):
			launch.main(["--working-dir", "w", "--no-gateway", "/x/app.py"])
		start.assert_not_called()

	def run_traced(self, tmp, merge_status=0, extrae=True):
		home = tmp / "compss"
		if extrae:
			mpi2prv = home / "Dependencies" / "extrae" / "bin" / "mpi2prv"
			mpi2prv.parent.mkdir(parents=True)
			mpi2prv.touch()
		calls = []

		def fake_run(command, **kwargs):
			if command[0] == "scontrol":
				return SimpleNamespace(stdout="c1 c2\n", returncode=0)
			calls.append(command)
			if command[0].endswith("launch_compss"):
				(tmp / "w" / ".COMPSs" / "5" / "trace").mkdir(parents=True)
				return SimpleNamespace(returncode=3)
			return SimpleNamespace(returncode=merge_status, stdout="merge output")

		session = QFwSession({}, tmp / "qfw")
		environment = {"SLURM_JOB_NODELIST": "c[1-2]", "SLURM_JOB_ID": "5",
					   "COMPSS_HOME": str(home)}
		self.addCleanup(os.chdir, os.getcwd())
		os.chdir(tmp)
		with mock.patch.object(launch.subprocess, "run", fake_run), \
				mock.patch.object(QFwSession, "capture", return_value=session), \
				mock.patch.object(launch.socket, "gethostname", return_value="c1"), \
				mock.patch.dict(os.environ, environment):
			status = launch.main(["--working-dir", "w", "--no-gateway",
								  "--tracing", "/x/app.py"])
		return status, calls

	def test_trace_is_merged_and_the_status_is_the_applications(self):
		for merge_status in (0, 1):
			tmp = Path(tempfile.mkdtemp()).resolve()
			with mock.patch("builtins.print"):
				status, calls = self.run_traced(tmp, merge_status)
			self.assertEqual(status, 3)
			self.assertTrue(calls[1][0].endswith("compss_gentrace"))
			self.assertEqual(
				calls[1][1], str(tmp / "w" / ".COMPSs" / "5" / "trace"))

	def test_tracing_without_extrae_stops_before_starting(self):
		tmp = Path(tempfile.mkdtemp()).resolve()
		with self.assertRaisesRegex(SystemExit, "with-compss-tracing"):
			self.run_traced(tmp, extrae=False)


if __name__ == "__main__":
	unittest.main()
