"""Unit tests for qwen_pro_solver (zero-oracle AST checks, contract checks, repair & MBR-exec)."""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import qwen_pro_solver as qps  # noqa: E402


class UndefinedNameAnalyzerTests(unittest.TestCase):
    def test_catches_unimported_union_annotation(self):
        code = (
            "class CustomError(Exception):\n"
            "    def __init__(self, msg: Union[bytes, str, None] = None):\n"
            "        self.msg = msg\n"
        )
        issues = qps.check_python_undefined_names(code)
        self.assertTrue(any("Union" in s for s in issues), issues)

    def test_allows_future_annotations(self):
        code = (
            "from __future__ import annotations\n"
            "class Node:\n"
            "    def next(self) -> Node | None:\n"
            "        return None\n"
        )
        self.assertEqual(qps.check_python_undefined_names(code), [])

    def test_allows_closures_comprehensions_and_forward_globals(self):
        code = (
            "def outer(items):\n"
            "    def inner(x):\n"
            "        return helper(x) + offset\n"
            "    offset = 1\n"
            "    return [inner(v) for v in items if v > 0]\n"
            "def helper(x):\n"
            "    return x * 2\n"
        )
        self.assertEqual(qps.check_python_undefined_names(code), [])

    def test_catches_method_referencing_unqualified_class_attr(self):
        code = (
            "class Foo:\n"
            "    VAL = 42\n"
            "    def bar(self):\n"
            "        return VAL\n"
        )
        issues = qps.check_python_undefined_names(code)
        self.assertTrue(any("VAL" in s for s in issues), issues)


class ContractAndGateTests(unittest.TestCase):
    def test_detects_parallel_invented_method_leaving_existing_untouched(self):
        orig = (
            "class Counter:\n"
            "    def items(self):\n"
            "        return self._data.items()\n"
        )
        bad = (
            "class Counter:\n"
            "    def items(self):\n"
            "        return self._data.items()\n"
            "    def report(self):\n"
            "        return sorted(self._data.items())\n"
        )
        issues = qps.check_python_api_contract(orig, bad)
        self.assertTrue(any("report" in s for s in issues), issues)

    def test_multi_fence_flagged(self):
        raw = "```python\ndef f(x): return x\n```\nVerification:\n```python\nassert f(1) == 1\n```"
        g = qps.run_deterministic_gate(raw, expect_single_block=True)
        self.assertFalse(g.ok)
        self.assertTrue(any("code block" in e for e in g.errors))

    def test_visible_check_runs_and_catches_failure(self):
        raw = "```python\ndef add(a, b):\n    return a - b\n```"
        g = qps.run_deterministic_gate(raw, visible_checks=["assert add(2, 3) == 5"])
        self.assertFalse(g.ok)
        self.assertEqual(g.visible_passed, 0)
        self.assertEqual(g.visible_total, 1)


class SolverLoopTests(unittest.TestCase):
    def test_error_repair_and_early_exit(self):
        calls = []

        def fake_call(msgs, **kw):
            calls.append((msgs, kw))
            self.assertNotIn("seed", kw)
            if len(calls) == 1:
                return {
                    "content": "```python\ndef f(x: Union[int, str]):\n    return x\n```",
                    "completion_tokens": 120,
                    "reasoning_tokens": 80,
                    "mean_logprob": -0.02,
                    "min_logprob": -0.3,
                }
            return {
                "content": "```python\nfrom typing import Union\ndef f(x: Union[int, str]):\n    return x\n```",
                "completion_tokens": 140,
                "reasoning_tokens": 90,
                "mean_logprob": -0.02,
                "min_logprob": -0.2,
            }

        res = qps.solve_coding_task(
            [{"role": "user", "content": "Write f.\nassert f(3) == 3\n"}],
            fake_call,
            allow_mbr=True,
        )
        self.assertEqual(res["mode"], "early_exit_repaired")
        self.assertEqual(res["winner"].label, "c_repair")
        self.assertEqual(len(calls), 2)
        self.assertIn("Union", calls[1][0][-1]["content"])

    def test_mbr_exec_picks_consensus_cluster(self):
        g_ok = qps.GateResult(ok=True, language="python", code="def f(x): return x", fence_count=1, visible_passed=1, visible_total=1)
        c1 = qps.Candidate("c1", "", "def f(x): return x + 1", g_ok, mean_logprob=-0.05, probe_outputs=((True, "2"), (True, "3")))
        c2 = qps.Candidate("c2", "", "def f(x): return x", g_ok, mean_logprob=-0.10, probe_outputs=((True, "1"), (True, "2")))
        c3 = qps.Candidate("c3", "", "def f(x): return int(x)", g_ok, mean_logprob=-0.11, probe_outputs=((True, "1"), (True, "2")))
        winner = qps.select_mbr_candidate([c1, c2, c3])
        self.assertIn(winner.label, ("c2", "c3"))
        self.assertEqual(winner.cluster_size, 2)

    def test_mbr_exec_tie_triggers_arbitration(self):
        seq = [
            # c1 passes visible test, low confidence -> enters MBR-exec
            {"content": "```python\ndef f(x):\n    return x * 2\n```", "completion_tokens": 100, "reasoning_tokens": 80, "mean_logprob": -0.2, "min_logprob": -2.0},
            # probe list
            {"content": '["f(0)", "f(3)", "f(-1)"]', "completion_tokens": 40, "reasoning_tokens": 20},
            # c2 agrees with c1
            {"content": "```python\ndef f(x):\n    return x + x\n```", "completion_tokens": 100, "reasoning_tokens": 80, "mean_logprob": -0.2, "min_logprob": -2.0},
            # c3 disagrees
            {"content": "```python\ndef f(x):\n    return x + 3 if x != 0 else 0\n```", "completion_tokens": 100, "reasoning_tokens": 80, "mean_logprob": -0.2, "min_logprob": -2.0},
        ]
        idx = {"i": 0}

        def fake_call(msgs, **kw):
            r = seq[idx["i"]]
            idx["i"] += 1
            return r

        res = qps.solve_coding_task(
            [{"role": "user", "content": "Double x.\nassert f(0) == 0\n"}],
            fake_call,
            allow_mbr=True,
        )
        self.assertEqual(res["mode"], "mbr_exec")
        self.assertIn(res["winner"].label, ("c1", "c2"))
        self.assertEqual(res["winner"].cluster_size, 2)


class AmbientAndJavaScriptTests(unittest.TestCase):
    def test_ambient_predefined_allows_helper_but_still_catches_unimported_union(self):
        prompt = (
            "Repair the Python unit below.\n"
            "Available definitions (already loaded):\n"
            "```python\nBASE = 10\ndef helper(v): return v + BASE\n```\n"
            "Current unit:\n"
            "```python\ndef compute(x):\n    return helper(x)\n```\n"
            "Return the complete replacement for compute in one Python code block."
        )
        lang, ambient, src, single_unit = qps.infer_prompt_context(prompt, "auto")
        self.assertEqual(lang, "python")
        self.assertTrue(single_unit)
        self.assertIn("helper", qps.collect_top_level_names(ambient))
        self.assertIsNotNone(src)

        g_ok = qps.run_deterministic_gate(
            "```python\ndef compute(x):\n    return helper(x) + 1\n```",
            language=lang,
            ambient_code=ambient,
            source_context=src,
            single_unit=single_unit,
        )
        self.assertTrue(g_ok.ok, g_ok.summary_error)

        g_bad = qps.run_deterministic_gate(
            "```python\ndef compute(x: Union[int, str]):\n    return helper(x)\n```",
            language=lang,
            ambient_code=ambient,
            source_context=src,
            single_unit=single_unit,
        )
        self.assertFalse(g_bad.ok)
        self.assertTrue(any("Union" in s for s in g_bad.undefined_names), g_bad.undefined_names)

        g_extra = qps.run_deterministic_gate(
            "```python\ndef compute(x): return helper(x)\ndef extra(): return 1\n```",
            language=lang,
            ambient_code=ambient,
            source_context=src,
            single_unit=single_unit,
        )
        self.assertFalse(g_extra.ok)
        self.assertTrue(any("extra" in s for s in g_extra.contract_issues), g_extra.contract_issues)

    def test_javascript_mbr_exec_consensus_unicode(self):
        prompt = "Write a JavaScript function `charCount(s)` returning Unicode code point length.\n```js\nexport function charCount(s) {}\n```"
        lang, _, _, _ = qps.infer_prompt_context(prompt, "auto")
        self.assertEqual(lang, "javascript")
        seq = [
            {"content": "```js\nexport function charCount(s) { return s.length; }\n```", "completion_tokens": 50, "reasoning_tokens": 40, "mean_logprob": -0.1, "min_logprob": -0.5},
            {"content": '["charCount(\'\')", "charCount(\'abc\')", "charCount(\'🌕🌕\')"]', "completion_tokens": 30, "reasoning_tokens": 10},
            {"content": "```js\nexport function charCount(s) { return [...s].length; }\n```", "completion_tokens": 50, "reasoning_tokens": 40, "mean_logprob": -0.12, "min_logprob": -0.6},
            {"content": "```js\nexport function charCount(s) { return Array.from(s).length; }\n```", "completion_tokens": 50, "reasoning_tokens": 40, "mean_logprob": -0.13, "min_logprob": -0.7},
        ]
        idx = {"i": 0}

        def fake_call(msgs, **kw):
            r = seq[idx["i"]]
            idx["i"] += 1
            return r

        res = qps.solve_coding_task([{"role": "user", "content": prompt}], fake_call, allow_mbr=True)
        self.assertEqual(res["mode"], "mbr_exec")
        self.assertIn(res["winner"].label, ("c2", "c3"))
        self.assertEqual(res["winner"].cluster_size, 2)

    def test_indented_assert_in_source_context_not_extracted(self):
        prompt = (
            "Repair the Python unit below.\n"
            "Current unit:\n"
            "```python\n"
            "def solve(x):\n"
            "    assert x >= 0\n"
            "    return x\n"
            "```\n"
            "assert solve(3) == 3\n"
        )
        checks = qps.extract_visible_checks_from_prompt(prompt)
        self.assertEqual(checks, ["assert solve(3) == 3"])

    def test_js_visible_check_and_web_url_global(self):
        prompt = (
            "Repair the JavaScript function below.\n"
            "```js\nfunction getHost(u) { return ''; }\n```\n"
            'Failing test: getHost("https://example.com/path") should return "example.com".\n'
            "Return only the function in one JavaScript code block."
        )
        checks = qps.extract_visible_js_checks_from_prompt(prompt)
        self.assertEqual(checks, [('getHost("https://example.com/path")', '"example.com"')])
        g_ok = qps.run_deterministic_gate(
            "```js\nfunction getHost(u) { return new URL(u).hostname; }\n```",
            language="javascript",
            visible_js_checks=checks,
        )
        self.assertTrue(g_ok.ok, g_ok.summary_error)
        self.assertEqual(g_ok.visible_passed, 1)
        g_bad = qps.run_deterministic_gate(
            "```js\nfunction getHost(u) { return 'wrong.com'; }\n```",
            language="javascript",
            visible_js_checks=checks,
        )
        self.assertFalse(g_bad.ok)
        self.assertIn("wrong.com", g_bad.visible_error)
        sigs, crashes, hard = qps.run_js_probes(
            "function getHost(u) { return new URL(u).hostname; }",
            ['getHost("https://example.org/a")'],
        )
        self.assertEqual(sigs, ((True, '"example.org"'),))
        self.assertEqual((crashes, hard), (0, 0))

    def test_domain_valueerror_consensus_beats_nonraising_outlier(self):
        g_ok = qps.GateResult(ok=True, language="python", code="def f(x): pass", fence_count=1)
        c1 = qps.Candidate(
            "c1", "", "def f(x): return 0", g_ok, mean_logprob=-0.05,
            probe_outputs=((True, "0"),), crashes=0, hard_crashes=0,
        )
        c2 = qps.Candidate(
            "c2", "", "def f(x): raise ValueError('bad')", g_ok, mean_logprob=-0.10,
            probe_outputs=((False, "ValueError"),), crashes=1, hard_crashes=0,
        )
        c3 = qps.Candidate(
            "c3", "", "def f(x): raise ValueError('bad')", g_ok, mean_logprob=-0.11,
            probe_outputs=((False, "ValueError"),), crashes=1, hard_crashes=0,
        )
        winner = qps.select_mbr_candidate([c1, c2, c3])
        self.assertIn(winner.label, ("c2", "c3"))
        self.assertEqual(winner.cluster_size, 2)

    def test_html_language_classified_other_and_no_double_user_messages(self):
        lang, _, _, _ = qps.infer_prompt_context("Create an HTML document:\n```html\n<!doctype html><html></html>\n```", "auto")
        self.assertEqual(lang, "other")
        seen_roles = []
        seq = [
            {"content": "```python\ndef f(x): return x\n```", "completion_tokens": 20, "reasoning_tokens": 20, "mean_logprob": -0.2, "min_logprob": -2.0},
            {"content": '["f(0)"]', "completion_tokens": 10, "reasoning_tokens": 5},
            {"content": "```python\ndef f(x): return x + 1\n```", "completion_tokens": 20, "reasoning_tokens": 20, "mean_logprob": -0.2, "min_logprob": -2.0},
            {"content": "```python\ndef f(x): return x + 2\n```", "completion_tokens": 20, "reasoning_tokens": 20, "mean_logprob": -0.2, "min_logprob": -2.0},
            {"content": "```python\ndef f(x): return x\n```", "completion_tokens": 20, "reasoning_tokens": 20, "mean_logprob": -0.1, "min_logprob": -1.0},
        ]
        idx = {"i": 0}

        def fake_call(msgs, **kw):
            seen_roles.append([m["role"] for m in msgs])
            r = seq[idx["i"]]
            idx["i"] += 1
            return r

        res = qps.solve_coding_task([{"role": "user", "content": "Identity function f(x)."}], fake_call, allow_mbr=True)
        for roles in seen_roles:
            self.assertNotIn(["user", "user"], [roles[i:i+2] for i in range(len(roles) - 1)])
        self.assertEqual(res["mode"], "mbr_exec")


if __name__ == "__main__":
    unittest.main()
