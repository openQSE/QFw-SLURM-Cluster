import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from sqd_io import allocation, digest, emit, file, read, write


def provider_for_service(service_id):
    for prefix in ("fake-iqm", "nwqsim", "iqm", "ibm", "aws", "pasqal"):
        if service_id == prefix or service_id.startswith(prefix + "-"):
            return prefix
    return service_id


def sample(args):
    reservations = json.loads(os.environ.get("QFW_RESERVATIONS", "[]"))
    if (not isinstance(reservations, list) or len(reservations) != 1 or
            not isinstance(reservations[0], list) or len(reservations[0]) != 2 or
            not all(isinstance(item, str) and item for item in reservations[0])):
        raise ValueError("Sampling requires one valid QFw reservation")
    service_id, reservation_id = reservations[0]
    provider = provider_for_service(service_id)
    request = read(args.request / "request.json")
    if digest(args.request / "circuit.qpy") != request["circuit_sha256"]:
        raise ValueError("Circuit does not match its request")
    output = Path("sample").resolve()
    output.mkdir()
    shutil.copyfile(args.request / "request.json", output / "request.json")
    circuit_cfg = request.get("circuit") or {}
    extra = [
        "--service-id", service_id,
        "--optimization-level", str(circuit_cfg.get("optimization_level", 3)),
        "--sabre-max-iterations", str(circuit_cfg.get("sabre_max_iterations", 8)),
        "--sabre-swap-trials", str(circuit_cfg.get("sabre_swap_trials", 10)),
        "--sabre-layout-trials", str(circuit_cfg.get("sabre_layout_trials", 1024)),
    ]
    if circuit_cfg.get("use_reset_mitigation", False):
        extra.append("--use-reset-mitigation")
    subprocess.run(["bash", "sample.sh", str(args.sampler), str(args.request / "circuit.qpy"),
                    provider, str(request["shots"]), str(output), sys.prefix, *extra],
                   check=True)
    counts = read(output / "counts.json")
    if counts.get("service_id") != service_id or counts.get("reservation_id") != reservation_id:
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
