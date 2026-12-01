"""Validate the experiment matrix and prevent misleading attribution of speedups."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from compare_ara_study import compare_variants, summarize_long
from run_cartpole_ara_study import study_cases
from run_cartpole_ara_rvv import load_reference, variant_settings
from run_closed_loop import sha, write_json


def make_run(folder, variant, colblock, cycles):
    folder.mkdir()
    rvv, unroll, _, _ = variant_settings(variant, colblock)
    profiles = [dict(schema=5, mode="min", k=k, cycles=c, instret=None, events={}, regions={})
                for k, c in enumerate(cycles)]
    rows = [dict(k=k, t_start=k*0.1, t_end=(k+1)*0.1,
                 x_start=[0.0]*4, x_end=[0.0]*4, u_controller=[0.0], u_applied_start=[0.0],
                 w_start=[0.0], solver_status=3, is_feasible=True, cost_available=True, cost=1.0,
                 heap_peak=0, heap_capacity=1024, cycles=c, instret=0) for k, c in enumerate(cycles)]
    write_json(folder/"capture.json", dict(schema=1, controller="cartpole", complete=True, steps=rows))
    write_json(folder/"counters.json", dict(schema=5, steps=profiles))
    (folder/"console.log").write_text("".join("RSHARC_ARA_PROFILE_V1 "+json.dumps(p)+"\n" for p in profiles))
    (folder/"cartpole.elf").write_bytes(b"fixture ELF")
    (folder/"build-manifest.txt").write_text("fixture manifest\n")
    write_json(folder/"run.json", dict(status="PASS", profile="min", variant=variant, rvv=rvv,
               colblock=colblock, slsqp_unroll=unroll, memory64=1, steps=len(rows),
               capture_sha256=sha(folder/"capture.json"), layout=dict(elf_sha256=sha(folder/"cartpole.elf")),
               build_manifest_sha256=sha(folder/"build-manifest.txt"), runner_sha256="same runner",
               python_environment={}, reference_sha256="same reference", control_calendar="fixed", sample_period_s=0.1))


class StudyTest(unittest.TestCase):
    def test_matrix_controls_all_other_optimizations(self):
        cases = study_cases("all")
        self.assertEqual(len(cases), 5)
        self.assertEqual(len(study_cases("short")), 4)
        self.assertEqual(len(study_cases("long")), 1)
        for case in cases:
            rvv, unroll, colblock, name = variant_settings(case["variant"], case["colblock"])
            self.assertEqual(unroll, 1)
            if case["name"] == "scalar-min":
                self.assertFalse(rvv); self.assertEqual(name, "scalar-unroll")
            if case["name"] == "rvv-no-colblock-min":
                self.assertTrue(rvv); self.assertEqual(colblock, 0)
                self.assertEqual(name, "rvv-unroll-no-colblock")
        self.assertEqual(cases[-1]["steps"], 20)
        self.assertEqual(cases[-1]["profile"], "min")
        with self.assertRaises(ValueError):
            variant_settings("scalar-unroll", 1)

    def test_ablation_and_wrong_configuration_rejected(self):
        with tempfile.TemporaryDirectory() as name:
            a, b, c = [Path(name)/label for label in ("scalar", "dot", "full")]
            make_run(a, "scalar-unroll", 0, [10000, 20000])
            make_run(b, "unroll", 0, [5000, 10000])
            make_run(c, "unroll", 1, [4000, 8000])
            report = compare_variants(a, b, c, 625000000)
            self.assertEqual(report["full_speedup_vs_scalar"], 2.5)
            self.assertAlmostEqual(report["dot_axpy_reduction_percent"], 50.0)
            self.assertAlmostEqual(report["colblock_additional_reduction_percent"], 20.0)
            path = b/"run.json"; manifest = json.loads(path.read_text())
            manifest["memory64"] = 0; write_json(path, manifest)
            with self.assertRaisesRegex(ValueError, "Ablation requires"):
                compare_variants(a, b, c, 625000000)
            manifest["memory64"] = 1; manifest["runner_sha256"] = "different runner"; write_json(path, manifest)
            with self.assertRaisesRegex(ValueError, "Different runner_sha256"):
                compare_variants(a, b, c, 625000000)

    def test_long_deadlines_and_solver_diagnostics(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)/"long"
            make_run(folder, "unroll", 1, [60000000]*19+[70000000])
            path = folder/"capture.json"; capture = json.loads(path.read_text())
            capture["steps"][5]["solver_status"] = -1
            capture["steps"][6]["is_feasible"] = False; write_json(path, capture)
            manifest_path = folder/"run.json"; manifest = json.loads(manifest_path.read_text())
            manifest["capture_sha256"] = sha(path); write_json(manifest_path, manifest)
            report = summarize_long(folder, 625000000)
            self.assertEqual(report["max_observed_step"]["k"], 19)
            self.assertEqual(report["over_budget_steps"], [19])
            self.assertEqual(report["solver_error_steps"], [5])
            self.assertEqual(report["infeasible_steps"], [6])
            manifest["clock_hz"] = 625000000; write_json(manifest_path, manifest)
            with self.assertRaisesRegex(ValueError, "Latency feedback"):
                summarize_long(folder, 625000000)

    def test_long_reference_requires_matching_archived_prefix(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name); fixture = root/"referencias/F2-x86"
            fixture.mkdir(parents=True); (root/"planta").mkdir()
            rows = [dict(k=k, t_start=k*0.1, t_end=(k+1)*0.1, x_start=[0.0]*4, x_end=[0.0]*4,
                         u_controller=[0.0], u_applied_start=[0.0], w_start=[0.0], solver_status=3,
                         is_feasible=True, cost_available=True, cost=1.0, heap_peak=0, heap_capacity=0)
                    for k in range(20)]
            capture = fixture/"capture.json"
            write_json(capture, dict(schema=1, controller="cartpole", complete=True, steps=rows[:2]))
            for path in ("src/dynamics/cartpole.py", "src/dynamics/base.py", "src/cartpole/config.json"):
                (root/"planta"/Path(path).name).write_bytes((ROOT/path).read_bytes())
            write_json(root/"manifest.json", dict(archivos_sha256={"referencias/F2-x86/capture.json":sha(capture)},
                       cartpole=dict(umbrales=dict(identicos=["k", "solver_status"], max_abs={"cost":1e-5})) ))
            with self.assertRaisesRegex(ValueError, "require --reference"):
                load_reference(root, 20)
            with patch("run_cartpole_ara_rvv.checked_capture", return_value=rows) as checked:
                _, got, _ = load_reference(root, 20, root/"extended.json")
                self.assertEqual(len(got), 20)
                checked.assert_called_once_with(root/"extended.json", 20, "cartpole")
            changed = copy.deepcopy(rows); changed[0]["cost"] = 10.0
            with patch("run_cartpole_ara_rvv.checked_capture", return_value=changed):
                with self.assertRaisesRegex(ValueError, "disagrees"):
                    load_reference(root, 20, root/"extended.json")


if __name__ == "__main__":
    unittest.main()
