#!/usr/bin/env python3
"""Compare a matched two-step Ara min/detail pair; never subtract per-probe constants."""
import argparse
import csv
import json
from pathlib import Path

from run_closed_loop import comparison_cartpole, decode_cartpole, require, sha, write_json
from run_cartpole_ara_rvv import read_profiles

def compare(minimum, detailed, clock_hz):
    require(clock_hz > 0, "Clock must be positive")
    entries = []
    for folder, mode in ((minimum, "min"), (detailed, "detail")):
        run = json.loads((folder / "run.json").read_text())
        require(run["status"] == "PASS" and run["profile"] == mode and run["steps"] == 2,
                f"Expected completed two-step {mode} run")
        require(run["variant"] == "unroll" and run["rvv"] and run["memory64"] == 1,
                "Both runs must use RVV, COLBLOCK, unrolling and memory64")
        require("clock_hz" not in run, "Latency feedback changes the workload; use fixed calendar")
        require(sha(folder / "capture.json") == run["capture_sha256"], "Capture hash mismatch")
        require(sha(folder / "cartpole.elf") == run["layout"]["elf_sha256"], "ELF hash mismatch")
        require(sha(folder / "build-manifest.txt") == run["build_manifest_sha256"], "Build manifest hash mismatch")
        rows = decode_cartpole(folder / "capture.json", 2)
        profiles = read_profiles((folder / "console.log").read_text(), mode)
        saved = json.loads((folder / "counters.json").read_text())
        require(len(profiles) == 2 and profiles == saved["steps"], "Counter/log mismatch")
        require(all(p["cycles"] == r["cycles"] for p, r in zip(profiles, rows, strict=True)), "Cycle mismatch")
        entries.append((run, rows))
    a, b = entries
    for key in ("runner_sha256", "python_environment", "reference_sha256", "control_calendar", "sample_period_s"):
        require(a[0][key] == b[0][key], f"Different {key}")
    math = comparison_cartpole(a[1], b[1])
    require(math["all_available_math_fields_exact"],
            f"Different mathematical workload: {math['first_exact_differences']}")
    result = []
    for left, right in zip(a[1], b[1], strict=True):
        c0, c1 = left["cycles"], right["cycles"]
        require(c0 > 0 and c1 > 0, "Invalid cycles")
        result.append(dict(k=left["k"], min_cycles=c0, detail_cycles=c1,
                           delta_cycles=c1-c0, perturbation_percent=100*(c1/c0-1),
                           min_time_ms=1000*c0/clock_hz, detail_time_ms=1000*c1/clock_hz))
    c0=sum(r["min_cycles"] for r in result); c1=sum(r["detail_cycles"] for r in result)
    return dict(status="PASS", math_exact_between_runs=True, clock_hz=clock_hz, steps=result,
                min_cycles_total=c0, detail_cycles_total=c1,
                perturbation_percent_total=100*(c1/c0-1),
                note="Includes serialization, compiler/layout and probe effects. Minimal still includes two cycle reads and the common completion boundary. Do not subtract a constant from each region.")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("minimum", type=Path); p.add_argument("detailed", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--clock-hz", type=int, default=625000000, help="report conversion only; no plant feedback")
    args=p.parse_args()
    report=compare(args.minimum,args.detailed,args.clock_hz)
    args.out.mkdir(parents=True,exist_ok=False)
    write_json(args.out/"comparison.json",report)
    with (args.out/"comparison.csv").open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(report["steps"][0]));w.writeheader();w.writerows(report["steps"])
    print(json.dumps(report,indent=2))


if __name__ == "__main__":
    main()
