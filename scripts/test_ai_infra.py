"""Exercise the diagnostic helpers offline. No accelerator or credentials required."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

KIT = Path(__file__).resolve().parents[1] / "plugins/gpu-infer-kit/skills"


def example(skill, filename):
    text = (KIT / skill / "references" / filename).read_text(encoding="utf-8")
    return json.loads(text.split(chr(96) * 3 + "json\n")[1].split(chr(96) * 3)[0])


class HelperTest(unittest.TestCase):
    def run_case(self, skill, name, data, *flags, rc=0):
        with tempfile.TemporaryDirectory() as tmp:
            args = []
            if data is not None:
                f = Path(tmp) / "case.json"
                f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8-sig")
                args.append(str(f))
            result = subprocess.run(
                [sys.executable, "-I", "-B", str(KIT / skill / "scripts" / (name + ".py")), *args, *flags],
                cwd=tmp, capture_output=True, encoding="utf-8")
            self.assertEqual(result.returncode, rc, result.stderr + result.stdout)
            if rc != 2:
                return json.loads(result.stdout)
            self.assertNotIn("Traceback", result.stderr)


class LookupTests(unittest.TestCase):
    def lookup(self, text, rc=0):
        path = KIT / "ai-infra/scripts/plan_lookup.py"
        result = subprocess.run([sys.executable, "-I", "-B", str(path)],
                                input=text.encode("utf-8-sig"), capture_output=True)
        self.assertEqual(result.returncode, rc, result.stderr)
        self.assertNotIn(b"PRIVATE-SAMPLE", result.stdout + result.stderr)
        if not rc:
            return json.loads(result.stdout.decode("utf8"))["candidates"]

    def test_mixed_and_unicode(self):
        items = self.lookup("PRIVATE-SAMPLE 首 token 变慢，训练时 NCCL 超时")
        self.assertEqual({s["topic"] for s in items}, {"latency", "distributed"})
        self.assertTrue(all(len(q) <= 30 for s in items for q in s["terms"]))

    def test_ambiguous_and_unrelated(self):
        self.assertFalse(self.lookup("PRIVATE-SAMPLE 电脑卡了"))
        self.assertFalse(self.lookup("Linux 内核回退"))
        self.lookup("PRIVATE-SAMPLE" * 30, rc=2)

    def test_domain_signals(self):
        for text, topic in (("长请求OOM了", "memory"), ("看下TTFT怎么了", "latency"),
                            ("爆显存", "memory"), ("INT4 精度异常", "quantization"),
                            ("算子分派", "operator"), ("loss spike", "training"),
                            ("接口返回空", "request")):
            with self.subTest(text=text):
                self.assertIn(topic, {x["topic"] for x in self.lookup(text)})


class ComparisonTests(HelperTest):
    def setUp(self):
        self.pair = example("ai-infra", "comparison.md")

    def compare(self, rc=0):
        return self.run_case("ai-infra", "compare_runs", self.pair, rc=rc)

    def test_latency(self):
        out = self.compare()
        self.assertEqual(out["ratio"], 11/8)
        self.assertAlmostEqual(out["improvement_pct"], 300/11)
        self.assertEqual(out["runs"]["candidate"]["mad"], 1)
        self.assertEqual(out["comparison"]["before"], 11)

    def test_handoff_to_learn(self):
        event = dict(kind="optimization", topic="latency", scope="simulated layer",
                     observation="extra copies", action="reuse a buffer", result="lower median",
                     verification="repeat the fixture", boundary="simulation only",
                     evidence="synthetic pair one", step="compare timings", repeatable=True,
                     comparison=self.compare()["comparison"])
        facts = {"schema": "learn-session/0.1", "tasks": [
            dict(task="demo-ab", skill="ai-infra", status="passed", events=[event])]}
        with tempfile.TemporaryDirectory() as work:
            proc = subprocess.run([sys.executable, "-I", "-B", str(KIT.parents[2] / "scripts/rsi.py"),
                                   "learn", "task", "demo-ab", "--state", str(Path(work) / "state"),
                                   "--input", "-"], input=json.dumps(facts).encode(), cwd=work,
                                  capture_output=True, check=True)
            counts = json.loads(proc.stdout)["counts"]
            self.assertEqual((counts["knowledge"], counts["skills"]), (1, 1))

    def test_throughput_and_regression(self):
        self.pair.update(metric="throughput", unit="tokens/s", direction="higher")
        out = self.compare()
        self.assertLess(out["improvement_pct"], 0)
        self.assertNotIn("comparison", out)
        self.pair["candidate"]["samples"] = [12, 22, 25]
        self.assertEqual(self.compare()["ratio"], 2)

    def test_invalid_measurements(self):
        for values in [[1, 2], [0, 2, 3], [True, 2, 3], [float("nan"), 2, 3], [1, 2, -3]]:
            with self.subTest(values=values):
                self.pair["baseline"]["samples"] = values
                self.compare(2)

    def test_controls_and_guardrails(self):
        for change in ({"config": {"device": "B"}}, {"config": {"graph": "off"}},
                       {"checks": {"success": False}}, {"checks": {"correctness": False}},
                       {"checks": {"quality": True}}, {"config": {"implementation": "original"}}):
            with self.subTest(change=change):
                self.setUp()
                for section, fields in change.items():
                    self.pair["candidate"][section].update(fields)
                out = self.compare(1)
                self.assertNotIn("ratio", out)
                self.assertNotIn("comparison", out)

    def test_change_scope_is_blocked(self):
        self.pair["candidate"]["config"].update(self.pair["baseline"]["config"])
        self.pair["factor"] = "scope"
        self.pair["candidate"]["config"]["scope"] = "service"
        self.assertTrue(self.compare(1)["blockers"])

    def test_each_sequence_rounds_separately(self):
        args = "--layers 32 --kv-heads 8 --head-dim 128 --element-bytes 2 --block-size 16".split()
        out = self.run_case("ai-infra", "kv_budget", None, *args, "2047", "2049")
        self.assertEqual(out["logical_bytes"], 512 * 2**20)
        self.assertEqual(out["block_data_mib"], 514)
        self.assertEqual(out["allocated_slots"], 4112)
        self.run_case("ai-infra", "kv_budget", None, *args, "-1", rc=2)


class TensorTests(HelperTest):
    def setUp(self):
        self.case = example("kernel-dev", "correctness.md")

    def check(self, rc=0, a="0", r="0"):
        return self.run_case("kernel-dev", "check_tensor", self.case, "--atol", a, "--rtol", r, rc=rc)

    def test_channel_swap(self):
        self.assertTrue(self.check()["passed"])
        self.case["actual"]["values"][-2:] = [1, 3]
        out = self.check(1)
        self.assertEqual((out["first_failure"], out["failed"]), ([1, 0], 2))

    def test_mixed_tolerance(self):
        self.case["actual"]["values"] = [1.125, 5.25, 3, 1]
        self.assertTrue(self.check(a="0.125", r="0.025")["passed"])
        self.assertEqual(self.check(1, a="0.125")["first_failure"], [0, 1])

    def test_bad_values(self):
        for value in ["Inf", "-Inf", "NaN", float("nan")]:
            self.case["actual"]["values"][1] = value
            self.assertEqual(self.check(1)["nonfinite_pairs"], 1)
        self.case["actual"]["values"][1] = True
        self.check(2)

    def test_no_silent_reshape(self):
        self.case["actual"]["shape"] = [4]
        self.assertEqual(self.check(1)["reason"], "metadata")

    def test_invalid_tolerance_and_empty(self):
        self.check(2, a="-1")
        self.check(2, r="nan")
        for side in self.case.values():
            side.update(shape=[0], values=[])
        self.check(2)

    def test_large_integer_exact(self):
        for side in self.case.values():
            side.update(shape=[], values=[2**58], dtype="int64")
        self.case["actual"]["values"][0] += 1
        self.assertEqual(self.check(1)["first_failure"], [])
        self.check(2, r="0.01")


class RankTests(HelperTest):
    def setUp(self):
        self.case = example("train-debug", "distributed.md")

    def window(self, rc=1):
        return self.run_case("train-debug", "rank_window", self.case, rc=rc)

    def test_differing_collectives(self):
        out = self.window()
        self.assertEqual(out["signature_status"], "different")
        self.assertEqual(out["entered"], [2])
        self.assertEqual(out["signature_groups"], [[0], [2]])

    def test_unordered_rows_and_missing_rank(self):
        a = self.case["events"][0]
        b = dict(a, rank=2)
        self.case.update(end=9, events=[dict(b, seq=9, state="entered"), b, a, dict(a, seq=8)])
        out = self.window()
        self.assertEqual((out["first_seq"], out["missing"], out["signature_status"]), (8, [2], "incomplete"))
        self.case["events"].append(dict(b, seq=8, state="failed"))
        self.assertEqual(self.window()["failed"], [2])

    def test_all_missing_and_aligned(self):
        a = self.case["events"][0]
        self.case.update(end=8, events=[a, dict(a, rank=2)])
        self.assertEqual(self.window()["missing"], [0, 2])
        self.case["end"] = 7
        self.assertEqual(self.window(0)["sequences"], 1)

    def test_reject_mixed_or_duplicate(self):
        source = deepcopy(self.case)
        for field, value in [("run", "other"), ("group", "other"), ("seq", 8), ("rank", 1),
                             ("rank", 0), ("seq", True), ("state", "unknown")]:
            self.case = deepcopy(source)
            self.case["events"][1][field] = value
            self.window(2)


if __name__ == "__main__":
    unittest.main()
