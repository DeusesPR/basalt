"""Offline CLI preflight checks. These require no browser or model."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SOURCE = Path(__file__).with_name("qwen-playtest.py").resolve()
spec = importlib.util.spec_from_file_location("playtest", SOURCE)
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


class Playtest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.html = self.root / "index.html"
        self.html.write_text("<canvas></canvas>")
        self.out = self.root / "qa"
        self.out.mkdir()
        self.png = self.out / "desktop-01-intro.png"
        self.report = self.out / "report.json"

    def prepare(self):
        return cli.prepare_out_dir(str(self.out), self.html)

    def test_local_input(self):
        self.assertEqual(cli.load_html_input(str(self.html)), (self.html, self.html.read_bytes()))
        for path in ("https://example.invalid/game", "file:///demo.html", r"\\host\share\demo.html", "//host/share"):
            with self.subTest(path=path):
                self.assertTrue(cli.looks_like_uri(path))
        self.assertFalse(cli.looks_like_uri(r"C:\games\demo.html"))
        with self.assertRaises(cli.UsageValidationError):
            cli.prepare_out_dir(str(self.root), self.html)

    def test_foreign_files_and_hardlinks_survive(self):
        self.png.write_bytes(b"user data")
        with self.assertRaises(cli.UsageValidationError):
            self.prepare()
        self.assertEqual(self.png.read_bytes(), b"user data")
        self.report.write_text('{"tool":"other"}')
        with self.assertRaises(cli.UsageValidationError):
            self.prepare()
        os.link(self.png, self.out / "copy.png")
        with self.assertRaises(cli.UsageValidationError):
            cli.safe_write_bytes(self.out, self.png.name, b"replacement")
        self.assertEqual(self.png.read_bytes(), b"user data")

    def test_repeat_large_report_and_reject_modified_capture(self):
        content = b"untouched"
        self.png.write_bytes(content)
        shot = dict(file=self.png.name, bytes=len(content), sha256_16=hashlib.sha256(content).hexdigest()[:16])
        previous = dict(tool=cli.TOOL_ID, profiles={"desktop": {"screenshots": [shot]}}, log="a" * 70000)
        self.report.write_text(json.dumps(previous))
        self.assertEqual(self.prepare(), self.out)
        self.png.write_bytes(b"new image")
        with self.assertRaises(cli.UsageValidationError):
            self.prepare()

    def test_actions_must_be_bounded(self):
        for invalid in ([{"type": "tap", "x": 2, "y": 0.3}], [{"type": "press", "key": "Meta+F"}],
                        [{"type": "wait", "ms": 5000}] * 4, [{"type": "eval"}]):
            with self.subTest(action=invalid), self.assertRaises(cli.UsageValidationError):
                cli.parse_action_list(invalid, "desktop")
        valid = [{"type": "press", "key": "Enter", "ms": 50}]
        self.assertEqual(cli.parse_action_list(valid, "desktop"), valid)

    def test_cli_deadline_works_even_when_the_renderer_never_returns(self):
        script = """
import runpy, sys, time
run = runpy.run_path(sys.argv[1])['run_cli']
run.__globals__.update(TOTAL_WALL_TIMEOUT_S=0.15, main=lambda: time.sleep(10))
run()
"""
        res = subprocess.run([sys.executable, "-B", "-c", script, str(SOURCE)], capture_output=True, timeout=5)
        self.assertEqual(res.returncode, 1)
        self.assertIn(b"wall time exceeded", res.stderr)


if __name__ == "__main__":
    unittest.main()
