import argparse
import math
from pathlib import Path

from sqd_io import allocation, emit, file, read, write


def select(args):
    state = read(args.state)
    results = sorted((read(path / "result.json") for path in args.results), key=lambda result: result["walker"])
    if (len(results) != state["config"]["walkers"] or
            [result["walker"] for result in results] != list(range(len(results))) or
            any(result["iteration"] != state["iteration"] + 1 or not math.isfinite(result["energy"]) for result in results)):
        raise ValueError("Incomplete or invalid walker results")
    best = min(results, key=lambda result: result["energy"])
    if not state["energies"] or best["energy"] < min(state["energies"]):
        state["carryover"] = best["carryover"]
    for result in results:
        index = result["walker"]
        if not state["energies"] or result["energy"] < state["energies"][index]:
            state["population"][index] = result["parameters"]
    state["energies"] = [min(state["energies"][i], result["energy"]) if state["energies"] else result["energy"]
                         for i, result in enumerate(results)]
    state["iteration"] += 1
    state["best_energy"] = min(state["energies"])
    state["history"].append(dict(iteration=state["iteration"], walkers=results, selection=allocation()))
    write("state.json", state)
    emit(next_state=file("state.json"), iteration_number=state["iteration"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--results", nargs="+", type=Path, required=True)
    select(parser.parse_args())


if __name__ == "__main__":
    main()
