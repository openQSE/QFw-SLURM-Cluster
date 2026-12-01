"""One defw-python process that serves every QFwClient of a job.

Without it, each :class:`~qfw_compss.client.QFwClient` starts a
``defw-python`` child: a new DEFw process, a QPM lookup through the
directory, a connection to the QPM and a completion-event registration. That
costs seconds per task. ``qfw-compss-launch`` instead starts this gateway
once, under ``qfw-srun`` on the master node, before COMPSs::

	qfw-srun --nodes=1 --ntasks=1 --nodelist=<master> -- _gateway.py FILE

It listens on a TCP port of its own and writes ``{"address": [host, port]}``
to FILE. A client connects with ``multiprocessing.connection.Client`` and the
key the launcher passed in ``$QFW_COMPSS_GATEWAY_KEY``, and then has the same
conversation it would have with its own child (see ``_server``). Each
connection gets a thread and a backend of its own from a pool, so tasks run
side by side as they do with children. When a client closes, its backend
goes back to the pool still connected, and the next client to ask for the
same provider and service gets it at once.

The key is checked before anything is unpickled. ``{"op": "quit"}`` as the
first request on a connection ends the gateway; the launcher sends it when
COMPSs has finished.
"""

import json
import os
import socket
import sys
import threading
import time
import traceback
from multiprocessing.connection import (
	AuthenticationError,
	Client,
	Listener,
	answer_challenge,
	deliver_challenge,
)
from pathlib import Path

if __package__ in (None, ""):
	# qfw-srun runs this file by its path.
	sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
	from qfw_compss._server import serve
else:
	from ._server import serve


KEY_ENV = "QFW_COMPSS_GATEWAY_KEY"


def _log(message):
	print(f"{time.strftime('%H:%M:%S')} qfw-compss-gateway: {message}",
		  file=sys.stderr, flush=True)


class BackendPool:
	"""Connected backends, lent to one client at a time.

	A ``QFwBackend`` holds one QFw job at a time, so it is never shared by
	two clients at once. The pool grows to as many backends per provider as
	there are clients at the same time, which is at most COMPSs' task slots.
	"""

	def __init__(self):
		self._lock = threading.Lock()
		self._idle = {}
		self._keys = {}
		self._all = []

	def acquire(self, provider, service_id):
		key = (provider, service_id)
		with self._lock:
			idle = self._idle.get(key)
			if idle:
				return idle.pop(), True
		from qfw_qiskit import QFwBackend

		started = time.time()
		backend = QFwBackend(provider=provider, service_id=service_id)
		with self._lock:
			self._keys[id(backend)] = key
			self._all.append(backend)
			count = len(self._all)
		_log(f"connected backend {count} to {provider!r} "
			 f"in {time.time() - started:.2f}s")
		return backend, False

	def release(self, backend):
		with self._lock:
			key = self._keys[id(backend)]
			self._idle.setdefault(key, []).append(backend)

	def close(self):
		"""Unregister every backend, then end the DEFw process.

		``QFwBackend.shutdown`` ends the whole process with ``me.exit()``, so
		only the last backend calls it. The others first drop their QPM
		completion-event registrations, which ``shutdown`` would have done.
		"""
		with self._lock:
			backends = list(self._all)
		for backend in backends[:-1]:
			unregister = getattr(backend, "_unregister_completion_events", None)
			if unregister is not None:
				try:
					unregister()
				except Exception:
					traceback.print_exc()
		if backends:
			backends[-1].shutdown()


class Gateway:
	def __init__(self, key, host=None):
		self.key = key
		self.pool = BackendPool()
		self.stopping = threading.Event()
		self.listener = Listener((host or socket.gethostname(), 0))
		self.address = self.listener.address
		self.clients = 0

	def _handle(self, conn):
		with conn:
			try:
				deliver_challenge(conn, self.key)
				answer_challenge(conn, self.key)
			except (AuthenticationError, EOFError, OSError):
				return
			try:
				first = conn.recv()
			except (EOFError, OSError):
				return
			if isinstance(first, dict) and first.get("op") == "quit":
				conn.send(("ok", None))
				self.stop()
				return
			self.clients += 1
			replay = _Replay(first, conn)
			serve(replay, conn, self.pool)

	def stop(self):
		self.stopping.set()
		# Wake the accept() in serve_forever. The connection fails the key
		# check and is dropped.
		try:
			socket.create_connection(self.address, timeout=5).close()
		except OSError:
			pass

	def serve_forever(self):
		while not self.stopping.is_set():
			try:
				conn = self.listener.accept()
			except OSError:
				if self.stopping.is_set():
					break
				continue
			threading.Thread(
				target=self._handle, args=(conn,), daemon=True).start()
		self.listener.close()


class _Replay:
	"""A connection's ``recv`` that first returns a request already read."""

	def __init__(self, first, conn):
		self._first = [first]
		self._conn = conn

	def recv(self):
		if self._first:
			return self._first.pop()
		return self._conn.recv()


def quit_gateway(address, key, timeout=60):
	"""Ask the gateway at ``address`` to end; the launcher calls this."""
	conn = Client(tuple(address), authkey=key)
	with conn:
		conn.send({"op": "quit"})
		if conn.poll(timeout):
			conn.recv()


def main(argv=None):
	argv = sys.argv[1:] if argv is None else argv
	if len(argv) != 1:
		print("usage: _gateway.py ADDRESS_FILE", file=sys.stderr)
		return 2
	key = os.environ.pop(KEY_ENV, None)
	if not key:
		print(f"_gateway.py: {KEY_ENV} is not set", file=sys.stderr)
		return 2
	gateway = Gateway(bytes.fromhex(key))
	address_file = Path(argv[0])
	tmp = address_file.with_suffix(address_file.suffix + ".tmp")
	fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
	with os.fdopen(fd, "w") as stream:
		json.dump({"address": list(gateway.address), "pid": os.getpid()},
				  stream)
	tmp.rename(address_file)
	_log(f"listening on {gateway.address[0]}:{gateway.address[1]}")
	try:
		gateway.serve_forever()
	finally:
		address_file.unlink(missing_ok=True)
		_log(f"stopping after {gateway.clients} clients and "
			 f"{len(gateway.pool._all)} backends")
		gateway.pool.close()
	return 0


if __name__ == "__main__":
	sys.exit(main())
