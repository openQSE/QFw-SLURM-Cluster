import hashlib
import json
import os
from pathlib import Path


def read(path):
    return json.loads(Path(path).read_text())


def write(path, value):
    Path(path).write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")


def file(path):
    return {"class": "Directory" if Path(path).is_dir() else "File", "path": str(Path(path).resolve())}


def emit(**outputs):
    write("cwl.output.json", outputs)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def allocation():
    job = os.environ.get("SLURM_JOB_ID", "")
    if not job.isdecimal() or int(job) < 1:
        raise RuntimeError("Run this task inside a Slurm allocation")
    return {"job_id": int(job), "nodes": os.environ["SLURM_JOB_NODELIST"]}
