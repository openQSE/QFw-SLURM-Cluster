#!/usr/bin/env python3
"""Closed-loop SQD as a COMPSs task graph, with its sampling through QFw.

The same workflow as ``streamflow/sqd``, and the same stage code: this imports
``sqd.py``, a copy of that example's with one change to ``solve`` (see its
header), and calls its ``prepare``, ``propose``, ``solve`` and ``select``. What
changes is how the stages run. StreamFlow submits each stage,
and each walker's sampling, as a Slurm job of its own; here the whole loop runs
inside one allocation, and each stage is a COMPSs task:

	prepare ─► propose ─┬─► sample ─► solve ─┬─► select ─► propose ...
	                    ├─► sample ─► solve ─┤
	                    └─► ...  one per walker

A walker's sampling is a ``QFwClient`` sampler call under the job's
reservation, so it goes through the job's QFw gateway when there is one. The
solve runs SBD as one local MPI rank on the worker that runs the task.

The stage functions write their files into the current directory, so each
task runs in a directory of its own under ``--workdir``; the stages pass each
other paths on the shared filesystem, as StreamFlow's do.
"""

import argparse
import json
import math
import os
import shutil
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from pycompss.api.api import compss_wait_on
from pycompss.api.parameter import COLLECTION_IN
from pycompss.api.task import task

import sqd


@contextmanager
def _stage_directory(directory):
	directory = Path(directory)
	directory.mkdir(parents=True)
	previous = os.getcwd()
	os.chdir(directory)
	try:
		yield directory
	finally:
		os.chdir(previous)


def _outputs(directory):
	return json.loads((Path(directory) / "cwl.output.json").read_text())


def _path(entry):
	return Path(entry["path"])


@task(returns=1)
def prepare(fcidump, config, directory):
	with _stage_directory(directory):
		sqd.prepare(SimpleNamespace(fcidump=Path(fcidump), config=Path(config)))
	outputs = _outputs(directory)
	return {"problem": str(_path(outputs["problem"])),
			"state": str(_path(outputs["state"]))}


@task(returns=1)
def propose(prepared, state, directory):
	with _stage_directory(directory):
		sqd.propose(SimpleNamespace(problem=Path(prepared["problem"]),
									state=Path(state)))
	return [str(_path(entry)) for entry in _outputs(directory)["requests"]]


@task(returns=1)
def sample(requests, walker, directory, provider):
	"""One walker's circuit through QFw, written as ``sqd.solve`` reads it."""
	from qiskit import qpy

	from qfw_compss import QFwClient

	started = time.time()
	request_dir = Path(requests[walker])
	request = sqd.read(request_dir / "request.json")
	if sqd.digest(request_dir / "circuit.qpy") != request["circuit_sha256"]:
		raise ValueError("Circuit does not match its request")
	with (request_dir / "circuit.qpy").open("rb") as stream:
		[circuit] = qpy.load(stream)
	with QFwClient(provider=provider) as qfw:
		result = qfw.sampler(default_shots=request["shots"]).run(
			[circuit]).result()
	# measure_all() names the register "meas". Keys are Qiskit bitstrings,
	# as QFwBackend's get_counts gives them to StreamFlow's sampler.
	counts = result[0].data.meas.get_counts()
	output = Path(directory)
	output.mkdir(parents=True)
	shutil.copyfile(request_dir / "request.json", output / "request.json")
	sqd.write(output / "counts.json", {
		"counts": {str(key): int(value) for key, value in counts.items()},
		"shots": request["shots"],
		"provider": provider,
		"reservation_id": qfw.info.get("reservation_id"),
		"qfw": {key: qfw.info.get(key) for key in
				("via", "warm", "wall_connect_sec", "host")},
		"elapsed_sec": round(time.time() - started, 3),
	})
	sqd.write(output / "sampling.json", dict(
		**sqd.allocation(),
		counts_sha256=sqd.digest(output / "counts.json")))
	return str(output)


@task(returns=1)
def solve(prepared, samples, solver, directory):
	# COMPSs gives this task one core on its worker, and the copy's solve
	# runs SBD as one MPI rank there.
	with _stage_directory(directory):
		sqd.solve(SimpleNamespace(problem=Path(prepared["problem"]),
								  samples=Path(samples),
								  solver=Path(solver)))
	return str(_path(_outputs(directory)["results"]))


@task(results=COLLECTION_IN, returns=1)
def select(state, results, directory):
	with _stage_directory(directory):
		sqd.select(SimpleNamespace(state=Path(state),
								   results=[Path(path) for path in results]))
	return str(_path(_outputs(directory)["next_state"]))


def main():
	parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
	parser.add_argument("--fcidump", required=True, type=Path)
	parser.add_argument("--config", required=True, type=Path,
						help="settings JSON, as streamflow/sqd's settings.json")
	parser.add_argument("--solver", required=True, type=Path,
						help="the SBD diag binary")
	parser.add_argument("--workdir", required=True, type=Path,
						help="new directory for every stage's files")
	parser.add_argument("--provider", default="nwqsim")
	parser.add_argument("--reference", type=Path,
						help="PySCF reference JSON with fci_total_energy_hartree")
	parser.add_argument("--output", required=True, type=Path,
						help="JSON file for the final state and the timings")
	args = parser.parse_args()

	config = sqd.configuration(args.config)
	workdir = args.workdir.resolve()
	workdir.mkdir(parents=True)
	started = time.time()

	prepared = prepare(str(args.fcidump.resolve()), str(args.config.resolve()),
					   str(workdir / "prepare"))
	# Every task needs the prepared problem, so wait for it once and pass the
	# plain value on. A future that was waited on must not be passed again.
	prepared = compss_wait_on(prepared)
	state = prepared["state"]
	for iteration in range(1, config["iterations"] + 1):
		step = workdir / f"iteration-{iteration}"
		requests = propose(prepared, state, str(step / "propose"))
		results = []
		for walker in range(config["walkers"]):
			samples = sample(requests, walker,
							 str(step / f"sample-{walker}"), args.provider)
			results.append(solve(prepared, samples, str(args.solver.resolve()),
								 str(step / f"solve-{walker}")))
		state = select(state, results, str(step / "select"))
	state = compss_wait_on(state)
	elapsed = time.time() - started

	final = sqd.read(state)
	walkers = [walker for entry in final["history"] for walker in entry["walkers"]]
	samples = [sqd.read(workdir / f"iteration-{walker['iteration']}" /
						f"sample-{walker['walker']}" / "counts.json")
			   for walker in walkers]
	opens = sorted(entry["qfw"]["wall_connect_sec"] for entry in samples)
	record = {
		"best_energy": final["best_energy"],
		"elapsed_sec": round(elapsed, 3),
		"state": str(state),
		"qfw_clients": {
			"via": sorted({entry["qfw"]["via"] for entry in samples}),
			"warm": sum(bool(entry["qfw"]["warm"]) for entry in samples),
			"count": len(samples),
			"open_sec_median": opens[len(opens) // 2],
			"open_sec_max": opens[-1],
		},
	}
	print(f"sqd: {config['walkers']} walkers, {config['iterations']} "
		  f"iterations, {len(samples)} sampled circuits in {elapsed:.0f} s")
	print(f"sqd: QFw clients via {', '.join(record['qfw_clients']['via'])}; "
		  f"{record['qfw_clients']['warm']} of {len(samples)} reused a connected "
		  f"backend; opening one took {record['qfw_clients']['open_sec_median']:.2f} s "
		  f"(median), {record['qfw_clients']['open_sec_max']:.2f} s at most")
	print(f"sqd: best energy {final['best_energy']:.10f} Hartree")
	if args.reference:
		reference = sqd.read(args.reference)
		fci = reference["fci_total_energy_hartree"]
		record["fci_energy"] = fci
		record["error_hartree"] = final["best_energy"] - fci
		print(f"sqd: FCI reference {fci:.10f} Hartree; "
			  f"error {record['error_hartree']:+.2e} Hartree")
	if not math.isfinite(final["best_energy"]):
		raise SystemExit("sqd: the best energy is not finite")
	sqd.write(args.output, record)
	print(f"sqd: results in {args.output}")


if __name__ == "__main__":
	main()
