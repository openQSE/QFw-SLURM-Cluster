import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from sqd_io import allocation, digest, emit, file, read, write


def sample(args):
    reservations = json.loads(os.environ.get("QFW_RESERVATIONS", "[]"))
    providers = {"nwqsim": "nwqsim", "fake-iqm": "fake-iqm", "iqm-ornl-20q": "iqm"}
    if (not isinstance(reservations, list) or len(reservations) != 1 or
            not isinstance(reservations[0], list) or len(reservations[0]) != 2 or
            reservations[0][0] not in providers or not all(reservations[0])):
        raise ValueError("Sampling requires one supported QFw reservation")
    request = read(args.request / "request.json")
    if digest(args.request / "circuit.qpy") != request["circuit_sha256"]:
        raise ValueError("Circuit does not match its request")
    output = Path("sample").resolve()
    output.mkdir()
    shutil.copyfile(args.request / "request.json", output / "request.json")
    subprocess.run(["bash", "sample.sh", str(args.sampler), str(args.request / "circuit.qpy"),
                    providers[reservations[0][0]], str(request["shots"]), str(output), sys.prefix], check=True)
    counts = read(output / "counts.json")
    if counts.get("service_id") != reservations[0][0] or counts.get("reservation_id") != reservations[0][1]:
        raise ValueError("Sampler did not use the allocated QFw reservation")
    write(output / "sampling.json", dict(**allocation(), counts_sha256=digest(output / "counts.json")))
    emit(samples=file(output))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--sampler", type=Path, required=True)
    sample(parser.parse_args())


if __name__ == "__main__":
    main()
