"""Chromium checks of the optional text diagnostics in the offline game tester."""

from pathlib import Path
import tempfile
import time
import unittest

from playwright.sync_api import sync_playwright
from test_playtest import cli


class CanvasText(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        api = cls.enterClassContext(sync_playwright())
        cls.browser = api.chromium.launch(
            chromium_sandbox=True, headless=True, args=["--disable-gpu", "--disable-background-networking"]
        )
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        context = self.browser.new_context(offline=True, viewport={"width": 360, "height": 640})
        self.addCleanup(context.close)
        self.page = context.new_page()
        self.page.set_content(
            '<body style="margin:0"><canvas width="720" height="1280" '
            'style="display:block;width:360px;height:640px"></canvas></body>'
        )
        self.page.evaluate(cli.CANVAS_TEXT_JS)
        self.page.evaluate("""() => {
          window.c = document.querySelector('canvas');
          window.g = c.getContext('2d');
          g.scale(2,2); g.font = '20px monospace'; g.textAlign = 'center'
        }""")

    def read(self):
        return self.page.evaluate(cli.LAYOUT_INSPECT_JS)["primary_canvas"]

    def test_detects_ink_not_container_and_converts_to_css_pixels(self):
        self.page.evaluate("""() => {
          g.fillText('M'.repeat(40),180,100);
          g.strokeText('Top',180,5);
          g.save(); g.translate(260,0); g.fillText('Right',100,130); g.restore()
        }""")
        data = self.read()
        self.assertFalse(data["clipped"])
        errors = {x["text"]: x["overflow_css_px"] for x in data["text_overflow"]}
        self.assertIn("top", errors["Top"])
        self.assertGreater(errors["Right"]["right"], 15)
        # Monospace fonts have different advances across machines. Measure in
        # CSS units before the canvas's 2x resolution transform.
        ink = self.page.evaluate("""() => {
          const m = g.measureText('M'.repeat(40));
          return {left:m.actualBoundingBoxLeft, right:m.actualBoundingBoxRight}
        }""")
        for edge in ("left", "right"):
            self.assertAlmostEqual(errors["M" * 40][edge], ink[edge] - 180, delta=0.06)

    def test_skips_fitted_offscreen_transparent_and_rotated_labels(self):
        self.page.evaluate("""() => {
          g.fillText('X'.repeat(70),180,125,320);
          g.fillText('Hidden',-120,200);
          g.save(); g.globalAlpha=0; g.fillText('Faded',0,300); g.restore();
          g.save(); g.rotate(.2); g.fillText('Rotated',0,0); g.restore();
          g.fillText('Short label',180,200);
        }""")
        self.assertEqual(self.read()["text_overflow"], [])

    def test_deduplicated_and_bounded_per_frame(self):
        self.page.evaluate("""() => {
          for(let i=0;i<10;i++)g.strokeText('Left',0,40);
          for(let i=0;i<99;i++)g.fillText('Text '+i,0,70+i);
        }""")
        labels = [e["text"] for e in self.read()["text_overflow"]]
        self.assertEqual(len(labels), 8)
        self.assertEqual(labels.count("Left"), 1)
        self.page.evaluate("() => new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>{"
                           "g.clearRect(0,0,360,640);g.fillText('Fits',180,100);r()})))")
        self.assertEqual(self.read()["text_overflow"], [])

    def test_drawing_survives_and_exceptions_propagate(self):
        result = self.page.evaluate("""() => {
          let count=0;
          const t={toString(){count++;return "label"}};
          g.fillText(t,150,100);
          let threw=false;
          try{g.fillText("missing coordinates")}catch(e){threw=e instanceof TypeError}
          return [count,threw,g.getImageData(0,0,720,320).data.some(x=>x)]
        }""")
        self.assertEqual(result, [1, True, True])

    def test_profile_reports_the_affected_screenshot(self):
        sample = b"""<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">
        <style>body{margin:0}canvas{display:block}</style><canvas width="360" height="640"></canvas>
        <script>let g=document.querySelector('canvas').getContext('2d');
        g.font='bold 42px sans-serif';g.fillText('Instructions for players',80,90)</script>"""
        with tempfile.TemporaryDirectory() as root:
            report = cli.run_profile(
                self.browser, "mobile", dict(width=360, height=640, is_mobile=True, has_touch=True),
                sample, Path(root), [{"type":"screenshot", "name":"intro"}], time.monotonic()+10
            )
            self.assertEqual(report["page_errors"], [])
            self.assertEqual(report["observations"]["clipped_or_overflow_screenshots"], [])
            self.assertEqual(report["observations"]["text_overflow_screenshots"], ["mobile-01-intro.png"])


if __name__ == "__main__":
    unittest.main()
