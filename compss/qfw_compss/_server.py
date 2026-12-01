"""The defw-python side of a :class:`~qfw_compss.client.QFwClient`.

Runs under ``defw-python``, never directly: it and ``_gateway`` are the only
modules of ``qfw_compss`` that import ``qfw_qiskit``. A client sends, in order:

	{"op": "connect", "provider": ..., "service_id": ...}
	{"op": "run", "primitive": "estimator" | "sampler", "options": {...},
	 "pubs": [...], "kwargs": {...}}                      (any number)
	{"op": "close"}

Each request gets one ``("ok", payload)`` or ``("error", traceback)`` reply.
After an error in ``connect`` the conversation ends; after an error in ``run``
it goes on, so the task decides what to do.

The same conversation runs in two places. In a child of its own, which the
client starts with the pipe descriptors in ``QFW_COMPSS_FDS``, the backend is
made on ``connect`` and shut down when the conversation ends, and that ends
the process. In the job's gateway (``_gateway``), one conversation per
connection, the backend comes from a pool and goes back to it, so the next
client finds it connected.
"""

import json
import os
import sys
import time
import traceback
from multiprocessing.connection import Connection


class OwnBackend:
	"""The child's one backend: made on ``connect``, shut down at the end."""

	def __init__(self):
		self.backend = None

	def acquire(self, provider, service_id):
		from qfw_qiskit import QFwBackend

		self.backend = QFwBackend(provider=provider, service_id=service_id)
		return self.backend, False

	def release(self, backend):
		pass

	def close(self):
		# QFwBackend.shutdown ends this process.
		if self.backend is not None:
			self.backend.shutdown()


def _primitive(cache, backend, kind, options):
	key = (kind, json.dumps(options, sort_keys=True, default=repr))
	if key not in cache:
		from qfw_qiskit import QFwEstimatorV2, QFwSamplerV2

		cls = {"estimator": QFwEstimatorV2, "sampler": QFwSamplerV2}[kind]
		cache[key] = cls(backend=backend, options=options or None)
	return cache[key]


def serve(recv, send, backends):
	"""Answer one client until it closes; 0 if it closed cleanly, else 1.

	``backends`` lends the backend: :class:`OwnBackend` in a child, the
	gateway's pool in the gateway. It gets the backend back however the
	conversation ends.
	"""
	backend = None
	primitives = {}
	try:
		while True:
			try:
				request = recv.recv()
			except (EOFError, OSError):
				return 1
			except Exception:
				# For example a pub with a class this process cannot import.
				traceback.print_exc()
				send.send(("error", traceback.format_exc()))
				continue
			op = request["op"]
			try:
				if op == "connect":
					if backend is not None:
						raise ValueError("already connected")
					started = time.time()
					backend, warm = backends.acquire(
						request["provider"], request.get("service_id"))
					send.send(("ok", {
						"host": os.uname().nodename,
						"pid": os.getpid(),
						"backend": str(backend.name),
						"reservation_id": getattr(
							backend.options, "reservation_id", None),
						"connect_sec": round(time.time() - started, 3),
						"warm": warm,
					}))
				elif op == "run":
					if backend is None:
						raise ValueError("run before connect")
					primitive = _primitive(
						primitives, backend, request["primitive"],
						request["options"])
					job = primitive.run(request["pubs"], **request["kwargs"])
					send.send(("ok", job.result()))
				elif op == "close":
					# Back in the gateway's pool before the client hears
					# back, so its next client finds it there.
					if backend is not None:
						backends.release(backend)
						backend = None
					# In a child, QFwBackend.shutdown ends the process, so
					# answer first. The client learns the outcome from the
					# exit status.
					send.send(("ok", None))
					return 0
				else:
					raise ValueError(f"unknown request {op!r}")
			except (BrokenPipeError, ConnectionError):
				# The client is gone; nobody is left to answer.
				return 1
			except Exception:
				traceback.print_exc()
				send.send(("error", traceback.format_exc()))
				if op != "run":
					return 1
	finally:
		if backend is not None:
			backends.release(backend)


def main():
	req_fd, rep_fd = (int(fd) for fd in os.environ["QFW_COMPSS_FDS"].split(","))
	recv = Connection(req_fd, writable=False)
	send = Connection(rep_fd, readable=False)
	backends = OwnBackend()
	try:
		return serve(recv, send, backends)
	finally:
		backends.close()


if __name__ == "__main__":
	sys.exit(main())
