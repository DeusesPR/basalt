#!/usr/bin/env python3
"""Offline sandboxed headless browser verification tool for a single self-contained HTML game."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import secrets
import stat
import struct
import sys
import tempfile
import threading
import time
import zlib
from pathlib import Path
from typing import Any

TOOL_ID = "qwen-playtest"

MAX_HTML_BYTES = 8 * 1024 * 1024       # 8 MiB
MAX_ACTIONS_BYTES = 64 * 1024          # 64 KiB
MAX_ACTIONS_PER_PROFILE = 64
MAX_SCREENSHOTS_PER_PROFILE = 12
MAX_SINGLE_WAIT_MS = 5000
MAX_SINGLE_PRESS_MS = 2000
MAX_SINGLE_DRAG_MS = 3000
MAX_DRAG_STEPS = 40
MAX_TOTAL_TIMED_MS = 15000             # 15 s of scripted delays per profile
PROFILE_WALL_TIMEOUT_S = 25.0
TOTAL_WALL_TIMEOUT_S = 60.0
MAX_LOG_ITEMS = 50
MAX_MSG_CHARS = 500

PROFILES: dict[str, dict[str, Any]] = {
    "desktop": {
        "width": 1280,
        "height": 720,
        "is_mobile": False,
        "has_touch": False,
    },
    "mobile": {
        "width": 390,
        "height": 844,
        "is_mobile": True,
        "has_touch": True,
    },
}

ALLOWED_KEYS: frozenset[str] = frozenset(
    [
        "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight",
        "Space", "Enter", "Escape", "Tab", "Backspace", "Delete",
        "Home", "End", "PageUp", "PageDown",
        "Shift", "ShiftLeft", "ShiftRight",
        "Control", "ControlLeft", "ControlRight",
        "Alt", "AltLeft", "AltRight",
        *(f"Key{chr(c)}" for c in range(ord("A"), ord("Z") + 1)),
        *(f"Digit{d}" for d in range(10)),
        *(chr(c) for c in range(ord("a"), ord("z") + 1)),
        *(chr(c) for c in range(ord("A"), ord("Z") + 1)),
        *(str(d) for d in range(10)),
        "-", "=", "[", "]", ";", "'", ",", ".", "/",
    ]
)

SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,23}$")
URI_LIKE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]{1,15}:")

RESTRICTIVE_CSP = (
    "default-src 'none'; "
    "script-src 'unsafe-inline' blob:; "
    "style-src 'unsafe-inline'; "
    "img-src data: blob:; "
    "media-src data: blob:; "
    "font-src data: blob:; "
    "worker-src blob:; "
    "connect-src 'none'; "
    "frame-src 'none'; "
    "object-src 'none'; "
    "manifest-src 'none'; "
    "base-uri 'none'; "
    "form-action 'none'"
)

PERMISSIONS_POLICY = (
    "accelerometer=(), autoplay=(), camera=(), display-capture=(), "
    "fullscreen=(), geolocation=(), gyroscope=(), hid=(), magnetometer=(), "
    "microphone=(), midi=(), payment=(), serial=(), usb=()"
)

INIT_LOCKDOWN_JS = """
(() => {
  const deny = () => null;
  const rejectPicker = () => Promise.reject(new DOMException("Blocked in offline playtest", "SecurityError"));
  try { Object.defineProperty(window, "open", { value: deny, writable: false, configurable: false }); } catch (_) {}
  try { Object.defineProperty(window, "print", { value: deny, writable: false, configurable: false }); } catch (_) {}
  for (const fn of ["showOpenFilePicker", "showSaveFilePicker", "showDirectoryPicker"]) {
    try { Object.defineProperty(window, fn, { value: rejectPicker, writable: false, configurable: false }); } catch (_) {}
  }
})();
"""

# Canvas element bounds miss text cut off *inside* a perfectly fitted canvas.
# Inspect the last text frame in the disposable test page. Preserve the real
# draw call, skip rotations and keep work and report size bounded.
CANVAS_TEXT_JS = r"""
(() => {
  const proto = globalThis.CanvasRenderingContext2D?.prototype;
  if (!proto) return;
  const records = new WeakMap();
  const measure = proto.measureText, matrix = proto.getTransform;
  for (const method of ["fillText", "strokeText"]) {
    const draw = proto[method];
    proto[method] = function(text, x, y) {
      const result = Reflect.apply(draw, this, arguments);
      try {
        const canvas = this.canvas, time = document.timeline.currentTime;
        let state = records.get(canvas);
        if (!state || time !== state.time || state.w !== canvas.width || state.h !== canvas.height) {
          state = {time, w: canvas.width, h: canvas.height, count: 0, lines: new Map()};
          records.set(canvas, state);
        }
        const max = arguments[3];
        if (++state.count > 80 || typeof text !== "string" || !text || text.length > 512 ||
            !Number.isFinite(x) || !Number.isFinite(y) || this.globalAlpha < 0.05 ||
            (max !== undefined && (!Number.isFinite(max) || max <= 0))) return result;
        const t = matrix.call(this);
        if (t.b || t.c || !t.a || !t.d) return result;
        const m = measure.call(this, text);
        const scale = max && max < m.width ? max / m.width : 1;
        // Ink bounds are relative to the selected text alignment and baseline.
        const x0 = (x - m.actualBoundingBoxLeft * scale) * t.a + t.e;
        const x1 = (x + m.actualBoundingBoxRight * scale) * t.a + t.e;
        const y0 = (y - m.actualBoundingBoxAscent) * t.d + t.f;
        const y1 = (y + m.actualBoundingBoxDescent) * t.d + t.f;
        const left = Math.min(x0, x1), right = Math.max(x0, x1);
        const top = Math.min(y0, y1), bottom = Math.max(y0, y1);
        if (right <= 0 || bottom <= 0 || left >= state.w || top >= state.h ||
            (left >= 0 && top >= 0 && right <= state.w && bottom <= state.h)) return result;
        state.lines.set(text, {left: -left, right: right - state.w, top: -top, bottom: bottom - state.h});
      } catch (_) { /* Diagnostics must not turn a successful draw into an exception. */ }
      return result;
    };
  }
  Object.defineProperty(window, Symbol.for("qwen-playtest.text"), {value: (canvas, bounds) => {
    const s = records.get(canvas), issues = [];
    if (!s || !s.w || !s.h || s.w !== canvas.width || s.h !== canvas.height) return issues;
    for (const [text, edges] of s.lines) {
      const overflow_css_px = {};
      for (const [edge, n] of Object.entries(edges)) {
        const px = n * (edge === "left" || edge === "right" ? bounds.width / s.w : bounds.height / s.h);
        if (Number.isFinite(px) && px > 2) overflow_css_px[edge] = Math.round(px * 10) / 10;
      }
      if (Object.keys(overflow_css_px).length) {
        issues.push({text: text.slice(0, 80).toWellFormed(), overflow_css_px});
        if (issues.length === 8) break;
      }
    }
    return issues;
  }});
})();
"""

SETTLE_RAF_JS = """
() => new Promise((resolve) => {
  let done = false;
  const finish = () => { if (!done) { done = true; resolve(true); } };
  setTimeout(finish, 90);
  if (typeof requestAnimationFrame === "function") {
    requestAnimationFrame(() => requestAnimationFrame(finish));
  } else {
    finish();
  }
})
"""

FIND_CONTROLS_JS = """
() => {
  const vw = Math.max(1, window.innerWidth || 1);
  const vh = Math.max(1, window.innerHeight || 1);
  const startRe = /\\b(start|play|begin|new\\s*game|launch|enter|go|tap\\s*to|click\\s*to)\\b/i;
  const actionRe = /\\b(right|left|up|down|jump|fire|shoot|boost|action|act|dash|move)\\b/i;
  const nodes = Array.from(document.querySelectorAll(
    "button, [role='button'], input[type='button'], input[type='submit']"
  ));
  const visible = [];
  for (const el of nodes.slice(0, 40)) {
    const st = window.getComputedStyle(el);
    if (!st || st.display === "none" || st.visibility === "hidden" || parseFloat(st.opacity || "1") < 0.05) continue;
    if (el.disabled) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 8 || r.height < 8) continue;
    const cx = r.left + r.width / 2;
    const cy = r.top + r.height / 2;
    if (cx < 0 || cy < 0 || cx >= vw || cy >= vh) continue;
    const rawLabel = (el.innerText || el.value || el.getAttribute("aria-label") || el.id || "").trim().replace(/\\s+/g, " ");
    visible.push({
      fx: Math.min(0.999, Math.max(0.001, +(cx / vw).toFixed(4))),
      fy: Math.min(0.999, Math.max(0.001, +(cy / vh).toFixed(4))),
      label: rawLabel.slice(0, 40),
      isStart: startRe.test(rawLabel),
      isAction: actionRe.test(rawLabel)
    });
  }
  let startBtn = visible.find((b) => b.isStart) || null;
  if (!startBtn && visible.length === 1 && !visible[0].isAction) {
    startBtn = visible[0];
  }
  const actionBtns = visible.filter((b) => b.isAction).slice(0, 3);
  return { startBtn, actionBtns, visibleButtonCount: visible.length };
}
"""

LAYOUT_INSPECT_JS = """
() => {
  const vw = Math.max(1, window.innerWidth || 1);
  const vh = Math.max(1, window.innerHeight || 1);
  const de = document.documentElement;
  const sw = de ? de.scrollWidth : vw;
  const sh = de ? de.scrollHeight : vh;
  const canvases = Array.from(document.querySelectorAll("canvas"));
  let primary = null;
  let bestArea = -1;
  for (const c of canvases.slice(0, 16)) {
    const r = c.getBoundingClientRect();
    const area = Math.max(0, r.width) * Math.max(0, r.height);
    if (area > bestArea) {
      bestArea = area;
      const clipped = (
        r.width > 0 && r.height > 0 &&
        (r.left < -1 || r.top < -1 || r.right > vw + 1 || r.bottom > vh + 1)
      );
      primary = {
        x: Math.round(r.left),
        y: Math.round(r.top),
        width: Math.round(r.width),
        height: Math.round(r.height),
        buffer_width: c.width || 0,
        buffer_height: c.height || 0,
        clipped: Boolean(clipped),
        text_overflow: window[Symbol.for("qwen-playtest.text")]?.(c, r) || []
      };
    }
  }
  return {
    title: String(document.title || "").slice(0, 120),
    canvas_count: canvases.length,
    primary_canvas: primary,
    viewport_overflow: {
      x: Math.max(0, Math.round(sw - vw)),
      y: Math.max(0, Math.round(sh - vh))
    }
  };
}
"""

SNAPSHOT_JS = """
async () => {
  if (typeof window.testSnapshot !== "function") {
    return { provided: false, ok: true, raw: null, truncated: false, error: null };
  }
  try {
    const val = await Promise.race([
      Promise.resolve().then(() => window.testSnapshot()),
      new Promise((_, rej) => setTimeout(() => rej(new Error("window.testSnapshot() timed out after 500ms")), 500))
    ]);
    const seen = new WeakSet();
    const json = JSON.stringify(val === undefined ? null : val, function (_k, v) {
      if (typeof v === "bigint") return v.toString();
      if (typeof v === "function" || typeof v === "symbol") return undefined;
      if (v && typeof v === "object") {
        if (seen.has(v)) return "[Circular]";
        seen.add(v);
      }
      return v;
    });
    if (typeof json !== "string") {
      return { provided: true, ok: true, raw: "null", truncated: false, error: null };
    }
    if (json.length > 16384) {
      return { provided: true, ok: true, raw: json.slice(0, 16384), truncated: true, error: null };
    }
    return { provided: true, ok: true, raw: json, truncated: false, error: null };
  } catch (err) {
    return {
      provided: true,
      ok: false,
      raw: null,
      truncated: false,
      error: String(err && (err.stack || err.message || err)).slice(0, 500)
    };
  }
}
"""

HELP_EPILOG = """
Outputs in <out_dir>:
  desktop-01-intro.png, desktop-02-start.png, desktop-03-play.png  (1280x720 keyboard/mouse)
  mobile-01-intro.png,  mobile-02-start.png,  mobile-03-play.png   (390x844 touch)
  report.json  (input_log, screenshot metrics, console_errors, page_errors, testSnapshot)

Optional game hook:
  If the HTML game defines window.testSnapshot(), it is called at every screenshot step
  and its JSON-serializable return value (<= 16 KiB) is recorded in report.json.

Custom --actions <actions.json> format:
  Either a JSON array of actions (run on both desktop and mobile), or an object:
    { "actions": [ ... ] }
    { "desktop": [ ... ], "mobile": [ ... ] }

  Supported action objects (no JS eval; fractional coordinates x,y in 0.0..1.0):
    { "type": "press", "key": "ArrowRight", "ms": 80 }         (ms: 0..2000, default 60)
    { "type": "down",  "key": "ArrowRight" }
    { "type": "up",    "key": "ArrowRight" }
    { "type": "tap",   "x": 0.5, "y": 0.55 }                   (mouse click on desktop, touch tap on mobile)
    { "type": "drag",  "x1": 0.25, "y1": 0.7, "x2": 0.75, "y2": 0.7, "ms": 200, "steps": 10 }
                                                               (also accepts fromX/fromY/toX/toY; ms: 0..3000)
    { "type": "wait",  "ms": 250 }                             (ms: 0..5000)
    { "type": "screenshot", "name": "after-move" }             (name: [A-Za-z0-9_-]{1,24})

Bounds & isolation:
  - Single local .html/.htm file <= 8 MiB; actions JSON <= 64 KiB
  - Max 64 actions, 12 screenshots, and 15000 ms scripted waits per profile; 60 s run cap
  - Loaded via route.fulfill on a fresh random https://*.invalid origin (no HTTP server, offline)
  - Restrictive CSP (inline/data/blob only), all external/file/subpath requests aborted,
    service workers and popups blocked, ephemeral browser contexts, Chromium sandbox enabled

Exit codes:
  0  Run completed with zero page errors (inspect screenshots & report.json; zero errors != pass)
  1  Page error (uncaught JS exception, unhandled rejection, syntax error, crash, or timeout)
  2  Invalid CLI usage, bounds exceeded, or unsafe input/output path
"""


class UsageValidationError(Exception):
    """Raised on invalid CLI inputs, bounds violations, or unsafe paths (exit code 2)."""


class PlaytestTimeoutError(Exception):
    """Raised when wall-clock deadline is exceeded (exit code 1)."""


def trunc(text: Any, limit: int = MAX_MSG_CHARS) -> str:
    s = str(text)
    return s if len(s) <= limit else s[: limit - 3] + "..."


def append_bounded(items: list[Any], entry: Any, limit: int = MAX_LOG_ITEMS) -> None:
    if len(items) < limit:
        items.append(entry)


def looks_like_uri(raw: str) -> bool:
    # e.g. "C:\foo" has a single letter before ':', whereas URLs have >=2 chars ("http:", "file:", "data:")
    path = raw.strip()
    return path.replace("\\", "/").startswith("//") or bool(URI_LIKE_RE.match(path))


def is_reparse_or_symlink(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    if stat.S_ISLNK(st.st_mode):
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(attrs & reparse_flag)


def check_deadline(deadline: float, label: str) -> None:
    if time.monotonic() > deadline:
        raise PlaytestTimeoutError(f"Playtest exceeded time budget during {label}")


def validate_frac(val: Any, field: str, idx: int) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
        raise UsageValidationError(f"Action #{idx}: '{field}' must be a finite number in 0.0..1.0")
    f = float(val)
    if f < 0.0 or f > 1.0:
        raise UsageValidationError(f"Action #{idx}: '{field}'={f} out of range 0.0..1.0")
    return f


def validate_int_range(val: Any, field: str, lo: int, hi: int, idx: int) -> int:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
        raise UsageValidationError(f"Action #{idx}: '{field}' must be an integer in {lo}..{hi}")
    if isinstance(val, float) and not val.is_integer():
        raise UsageValidationError(f"Action #{idx}: '{field}' must be a whole number in {lo}..{hi}")
    iv = int(val)
    if iv < lo or iv > hi:
        raise UsageValidationError(f"Action #{idx}: '{field}'={iv} out of range {lo}..{hi}")
    return iv


def validate_key(val: Any, idx: int) -> str:
    if not isinstance(val, str):
        raise UsageValidationError(f"Action #{idx}: 'key' must be a string")
    key = "Space" if val == " " else val
    if key not in ALLOWED_KEYS:
        raise UsageValidationError(
            f"Action #{idx}: unsupported key '{trunc(val, 40)}'. "
            "Use standard single keys like ArrowRight, ArrowUp, Space, Enter, Escape, KeyA..KeyZ, Digit0..Digit9, a..z."
        )
    return key


def parse_action_list(raw_list: Any, section: str) -> list[dict[str, Any]]:
    if not isinstance(raw_list, list):
        raise UsageValidationError(f"Actions '{section}' must be a JSON array")
    if len(raw_list) == 0:
        raise UsageValidationError(f"Actions '{section}' must not be empty")
    if len(raw_list) > MAX_ACTIONS_PER_PROFILE:
        raise UsageValidationError(
            f"Actions '{section}' has {len(raw_list)} items (max {MAX_ACTIONS_PER_PROFILE})"
        )

    normalized: list[dict[str, Any]] = []
    timed_ms = 0
    shot_count = 0

    for idx, item in enumerate(raw_list, start=1):
        if not isinstance(item, dict):
            raise UsageValidationError(f"{section} action #{idx} must be a JSON object")
        atype = item.get("type")
        if not isinstance(atype, str):
            raise UsageValidationError(f"{section} action #{idx} missing string 'type'")

        if atype == "press":
            extra = set(item.keys()) - {"type", "key", "ms"}
            if extra:
                raise UsageValidationError(f"{section} action #{idx} ('press') has unknown keys: {sorted(extra)}")
            key = validate_key(item.get("key"), idx)
            ms = validate_int_range(item.get("ms", 60), "ms", 0, MAX_SINGLE_PRESS_MS, idx)
            timed_ms += ms
            normalized.append({"type": "press", "key": key, "ms": ms})

        elif atype in ("down", "up"):
            extra = set(item.keys()) - {"type", "key"}
            if extra:
                raise UsageValidationError(f"{section} action #{idx} ('{atype}') has unknown keys: {sorted(extra)}")
            key = validate_key(item.get("key"), idx)
            normalized.append({"type": atype, "key": key})

        elif atype == "tap":
            extra = set(item.keys()) - {"type", "x", "y"}
            if extra:
                raise UsageValidationError(f"{section} action #{idx} ('tap') has unknown keys: {sorted(extra)}")
            x = validate_frac(item.get("x"), "x", idx)
            y = validate_frac(item.get("y"), "y", idx)
            normalized.append({"type": "tap", "x": x, "y": y})

        elif atype == "drag":
            allowed = {"type", "x1", "y1", "x2", "y2", "fromX", "fromY", "toX", "toY", "ms", "steps"}
            extra = set(item.keys()) - allowed
            if extra:
                raise UsageValidationError(f"{section} action #{idx} ('drag') has unknown keys: {sorted(extra)}")
            has_xy = any(k in item for k in ("x1", "y1", "x2", "y2"))
            has_from_to = any(k in item for k in ("fromX", "fromY", "toX", "toY"))
            if has_xy and has_from_to:
                raise UsageValidationError(
                    f"{section} action #{idx} ('drag'): use either x1/y1/x2/y2 or fromX/fromY/toX/toY, not both"
                )
            if has_from_to:
                x1 = validate_frac(item.get("fromX"), "fromX", idx)
                y1 = validate_frac(item.get("fromY"), "fromY", idx)
                x2 = validate_frac(item.get("toX"), "toX", idx)
                y2 = validate_frac(item.get("toY"), "toY", idx)
            else:
                x1 = validate_frac(item.get("x1"), "x1", idx)
                y1 = validate_frac(item.get("y1"), "y1", idx)
                x2 = validate_frac(item.get("x2"), "x2", idx)
                y2 = validate_frac(item.get("y2"), "y2", idx)
            ms = validate_int_range(item.get("ms", 180), "ms", 0, MAX_SINGLE_DRAG_MS, idx)
            steps = validate_int_range(item.get("steps", 10), "steps", 1, MAX_DRAG_STEPS, idx)
            timed_ms += ms
            normalized.append(
                {"type": "drag", "x1": x1, "y1": y1, "x2": x2, "y2": y2, "ms": ms, "steps": steps}
            )

        elif atype == "wait":
            extra = set(item.keys()) - {"type", "ms"}
            if extra:
                raise UsageValidationError(f"{section} action #{idx} ('wait') has unknown keys: {sorted(extra)}")
            ms = validate_int_range(item.get("ms"), "ms", 0, MAX_SINGLE_WAIT_MS, idx)
            timed_ms += ms
            normalized.append({"type": "wait", "ms": ms})

        elif atype == "screenshot":
            extra = set(item.keys()) - {"type", "name"}
            if extra:
                raise UsageValidationError(f"{section} action #{idx} ('screenshot') has unknown keys: {sorted(extra)}")
            name = item.get("name", f"shot{shot_count + 1}")
            if not isinstance(name, str) or not SLUG_RE.match(name):
                raise UsageValidationError(
                    f"{section} action #{idx} ('screenshot'): 'name' must match {SLUG_RE.pattern}"
                )
            shot_count += 1
            if shot_count > MAX_SCREENSHOTS_PER_PROFILE:
                raise UsageValidationError(
                    f"{section}: too many screenshots (max {MAX_SCREENSHOTS_PER_PROFILE})"
                )
            normalized.append({"type": "screenshot", "name": name.lower()})

        else:
            raise UsageValidationError(
                f"{section} action #{idx}: unsupported type '{trunc(atype, 32)}' "
                "(expected press, down, up, tap, drag, wait, or screenshot)"
            )

        if timed_ms > MAX_TOTAL_TIMED_MS:
            raise UsageValidationError(
                f"{section}: total timed duration {timed_ms}ms exceeds limit {MAX_TOTAL_TIMED_MS}ms"
            )

    return normalized


def load_custom_actions(actions_arg: str) -> dict[str, list[dict[str, Any]]]:
    if looks_like_uri(actions_arg):
        raise UsageValidationError("--actions must be a local JSON file path, not a URI")
    p = Path(actions_arg)
    if is_reparse_or_symlink(p):
        raise UsageValidationError("--actions path must not be a symlink or reparse point")
    if not p.exists() or not p.is_file():
        raise UsageValidationError(f"--actions file not found: {p}")
    size = p.stat().st_size
    if size <= 0:
        raise UsageValidationError("--actions file is empty")
    if size > MAX_ACTIONS_BYTES:
        raise UsageValidationError(f"--actions file exceeds {MAX_ACTIONS_BYTES} bytes ({size} bytes)")
    raw_bytes = p.read_bytes()
    if len(raw_bytes) > MAX_ACTIONS_BYTES:
        raise UsageValidationError(f"--actions file exceeds {MAX_ACTIONS_BYTES} bytes")
    try:
        doc = json.loads(raw_bytes.decode("utf-8-sig"))
    except Exception as exc:
        raise UsageValidationError(f"--actions invalid UTF-8 JSON: {exc}") from exc

    if isinstance(doc, list):
        seq = parse_action_list(doc, "actions")
        return {"desktop": seq, "mobile": list(seq)}

    if isinstance(doc, dict):
        allowed_top = {"actions", "desktop", "mobile"}
        extra = set(doc.keys()) - allowed_top
        if extra:
            raise UsageValidationError(
                f"--actions top-level object has unknown keys {sorted(extra)} (allowed: actions, desktop, mobile)"
            )
        if "actions" in doc and ("desktop" in doc or "mobile" in doc):
            raise UsageValidationError(
                "--actions object cannot combine 'actions' with 'desktop'/'mobile'; use one style"
            )
        if "actions" in doc:
            seq = parse_action_list(doc["actions"], "actions")
            return {"desktop": seq, "mobile": list(seq)}
        plan: dict[str, list[dict[str, Any]]] = {}
        if "desktop" in doc:
            plan["desktop"] = parse_action_list(doc["desktop"], "desktop")
        if "mobile" in doc:
            plan["mobile"] = parse_action_list(doc["mobile"], "mobile")
        if not plan:
            raise UsageValidationError("--actions object must contain 'actions', 'desktop', or 'mobile'")
        return plan

    raise UsageValidationError("--actions JSON root must be an array or object")


def load_html_input(html_arg: str) -> tuple[Path, bytes]:
    if looks_like_uri(html_arg):
        raise UsageValidationError("HTML input must be a local .html/.htm file path, not a URL")
    p = Path(html_arg)
    if is_reparse_or_symlink(p):
        raise UsageValidationError("HTML input must not be a symlink or reparse point")
    if not p.exists() or not p.is_file():
        raise UsageValidationError(f"HTML file not found: {p}")
    if p.suffix.lower() not in (".html", ".htm"):
        raise UsageValidationError(f"HTML input must have .html or .htm extension (got '{p.suffix}')")
    size = p.stat().st_size
    if size <= 0:
        raise UsageValidationError("HTML file is empty")
    if size > MAX_HTML_BYTES:
        raise UsageValidationError(f"HTML file exceeds {MAX_HTML_BYTES} bytes ({size} bytes)")
    with p.open("rb") as fh:
        data = fh.read(MAX_HTML_BYTES + 1)
    if len(data) > MAX_HTML_BYTES:
        raise UsageValidationError(f"HTML file exceeds {MAX_HTML_BYTES} bytes")
    return p.resolve(), data


def prepare_out_dir(out_arg: str, html_resolved: Path) -> Path:
    if not out_arg or not out_arg.strip():
        raise UsageValidationError("out_dir must not be empty")
    if looks_like_uri(out_arg):
        raise UsageValidationError("out_dir must be a local directory path, not a URI")
    out_raw = Path(out_arg)
    if is_reparse_or_symlink(out_raw):
        raise UsageValidationError("out_dir must not be a symlink or reparse point")
    if out_raw.exists() and not out_raw.is_dir():
        raise UsageValidationError(f"out_dir exists and is not a directory: {out_raw}")

    out_resolved = out_raw.resolve()
    if out_resolved == out_resolved.parent:
        raise UsageValidationError(f"Refusing to use filesystem root as out_dir: {out_resolved}")
    try:
        if out_resolved == Path.home().resolve():
            raise UsageValidationError("Refusing to use user home directory directly as out_dir")
    except RuntimeError:
        pass
    if out_resolved == html_resolved.parent:
        raise UsageValidationError(
            "out_dir must be a dedicated subfolder (e.g. 'qa'), not the directory containing the HTML file"
        )
    if (out_resolved / ".git").exists():
        raise UsageValidationError("Refusing to use a repository root containing .git as out_dir")

    report_path = out_resolved / "report.json"
    previous = {}
    if report_path.exists():
        if is_reparse_or_symlink(report_path) or not report_path.is_file() or report_path.stat().st_nlink != 1:
            raise UsageValidationError(f"Refusing to overwrite non-regular report.json in {out_resolved}")
        try:
            # A long action plan can include 24 snapshots of up to 16 KiB each.
            if report_path.stat().st_size > 4 * 1024 * 1024:
                raise ValueError("report too large")
            existing = json.loads(report_path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            raise UsageValidationError(
                f"Refusing to overwrite existing unrecognized report.json in {out_resolved}"
            ) from exc
        if not isinstance(existing, dict) or existing.get("tool") != TOOL_ID:
            raise UsageValidationError(
                f"Refusing to overwrite existing report.json not created by {TOOL_ID}"
            )

        try:
            for profile in existing["profiles"].values():
                for shot in profile["screenshots"]:
                    previous[shot["file"]] = (shot["bytes"], shot["sha256_16"])
        except (KeyError, TypeError, AttributeError) as exc:
            raise UsageValidationError(f"Unrecognized screenshot list in {report_path}") from exc

    # Check all existing captures before the first write. Keep unrelated or edited screenshots intact.
    out_resolved.mkdir(parents=True, exist_ok=True)
    for item in out_resolved.iterdir():
        if not re.fullmatch(r"(desktop|mobile)-\d{2}-.+\.png", item.name, re.IGNORECASE):
            continue
        if (item.name not in previous or is_reparse_or_symlink(item) or not item.is_file()
                or item.stat().st_nlink != 1 or item.stat().st_size > 16 * 1024 * 1024
                or previous[item.name] != (item.stat().st_size, hashlib.sha256(item.read_bytes()).hexdigest()[:16])):
            raise UsageValidationError(f"Existing screenshot is unrelated or changed: {item}. Choose a fresh output folder.")
    return out_resolved


def safe_write_bytes(out_dir: Path, filename: str, content: bytes) -> Path:
    if "/" in filename or "\\" in filename or ".." in filename:
        raise UsageValidationError(f"Unsafe output filename: {filename}")
    target = out_dir / filename
    if is_reparse_or_symlink(target):
        raise UsageValidationError(f"Refusing to write through symlink/reparse point: {target}")
    if target.exists() and (not target.is_file() or target.stat().st_nlink != 1):
        raise UsageValidationError(f"Refusing to overwrite non-file path: {target}")
    if target.resolve().parent != out_dir:
        raise UsageValidationError(f"Output path escaped out_dir: {target}")
    temp = tempfile.NamedTemporaryFile(dir=out_dir, delete=False)
    try:
        with temp:
            temp.write(content)
        os.replace(temp.name, target)
    finally:
        Path(temp.name).unlink(missing_ok=True)
    return target


def analyze_png(data: bytes, prev_grid: bytes | None) -> tuple[dict[str, Any], bytes | None]:
    sha16 = hashlib.sha256(data).hexdigest()[:16]
    base: dict[str, Any] = {
        "bytes": len(data),
        "sha256_16": sha16,
    }
    try:
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            return base, None
        pos = 8
        w = h = bit_depth = color_type = interlace = 0
        idat = bytearray()
        while pos + 8 <= len(data):
            length, ctype = struct.unpack(">I4s", data[pos : pos + 8])
            end = pos + 8 + length
            if end + 4 > len(data):
                break
            chunk = data[pos + 8 : end]
            pos = end + 4
            if ctype == b"IHDR" and len(chunk) >= 13:
                w, h, bit_depth, color_type, _, _, interlace = struct.unpack(">IIBBBBB", chunk[:13])
            elif ctype == b"IDAT":
                idat.extend(chunk)
            elif ctype == b"IEND":
                break

        base["width"] = w
        base["height"] = h
        channels = {2: 3, 6: 4}.get(color_type, 0)
        if bit_depth != 8 or interlace != 0 or channels == 0 or w <= 0 or h <= 0 or w > 4096 or h > 4096:
            return base, None

        stride = w * channels
        expected = h * (1 + stride)
        raw = zlib.decompress(bytes(idat), zlib.MAX_WBITS, expected)
        if len(raw) < expected:
            return base, None

        gx = 64
        gy = 36
        sample_ys = {int(i * (h - 1) / max(1, gy - 1)) for i in range(gy)} if h > 1 else {0}
        sample_xs = [int(i * (w - 1) / max(1, gx - 1)) for i in range(gx)] if w > 1 else [0]

        prev_row = bytearray(stride)
        cur_row = bytearray(stride)
        grid = bytearray()
        buckets: set[tuple[int, int, int]] = set()
        min_luma = 255
        max_luma = 0
        idx = 0
        bpp = channels

        for y in range(h):
            ftype = raw[idx]
            row = memoryview(raw)[idx + 1 : idx + 1 + stride]
            idx += 1 + stride
            if ftype == 0:
                cur_row[:] = row
            elif ftype == 1:
                cur_row[:bpp] = row[:bpp]
                for i in range(bpp, stride):
                    cur_row[i] = (row[i] + cur_row[i - bpp]) & 0xFF
            elif ftype == 2:
                for i in range(stride):
                    cur_row[i] = (row[i] + prev_row[i]) & 0xFF
            elif ftype == 3:
                for i in range(bpp):
                    cur_row[i] = (row[i] + (prev_row[i] >> 1)) & 0xFF
                for i in range(bpp, stride):
                    cur_row[i] = (row[i] + ((cur_row[i - bpp] + prev_row[i]) >> 1)) & 0xFF
            elif ftype == 4:
                for i in range(bpp):
                    cur_row[i] = (row[i] + prev_row[i]) & 0xFF
                for i in range(bpp, stride):
                    a = cur_row[i - bpp]
                    b = prev_row[i]
                    c = prev_row[i - bpp]
                    p = a + b - c
                    pa = p - a if p >= a else a - p
                    pb = p - b if p >= b else b - p
                    pc = p - c if p >= c else c - p
                    pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                    cur_row[i] = (row[i] + pr) & 0xFF
            else:
                return base, None

            if y in sample_ys:
                for x in sample_xs:
                    o = x * bpp
                    r, g, bl = cur_row[o], cur_row[o + 1], cur_row[o + 2]
                    grid.extend((r, g, bl))
                    buckets.add((r >> 4, g >> 4, bl >> 4))
                    luma = (r * 77 + g * 150 + bl * 29) >> 8
                    if luma < min_luma:
                        min_luma = luma
                    if luma > max_luma:
                        max_luma = luma
            prev_row, cur_row = cur_row, prev_row

        grid_bytes = bytes(grid)
        diff_ratio: float | None = None
        changed: bool | None = None
        if prev_grid is not None and len(prev_grid) == len(grid_bytes) and len(grid_bytes) > 0:
            pts = len(grid_bytes) // 3
            diff_pts = 0
            for p_i in range(0, len(grid_bytes), 3):
                if (
                    abs(grid_bytes[p_i] - prev_grid[p_i]) > 6
                    or abs(grid_bytes[p_i + 1] - prev_grid[p_i + 1]) > 6
                    or abs(grid_bytes[p_i + 2] - prev_grid[p_i + 2]) > 6
                ):
                    diff_pts += 1
            diff_ratio = round(diff_pts / max(1, pts), 4)
            changed = diff_pts > 0

        base.update(
            {
                "distinct_color_buckets": len(buckets),
                "luma_range": [min_luma, max_luma],
                "looks_blank": len(buckets) <= 1 or (max_luma - min_luma) < 4,
                "changed_from_prev": changed,
                "grid_diff_ratio": diff_ratio,
            }
        )
        return base, grid_bytes
    except Exception:
        return base, None


def to_px(frac: float, span: int) -> float:
    return round(max(0.0, min(float(span - 1), frac * span)), 1)


def run_profile(
    browser: Any,
    profile_name: str,
    cfg: dict[str, Any],
    html_bytes: bytes,
    out_dir: Path,
    custom_actions: list[dict[str, Any]] | None,
    global_deadline: float,
) -> dict[str, Any]:
    width = int(cfg["width"])
    height = int(cfg["height"])
    is_mobile = bool(cfg["is_mobile"])
    has_touch = bool(cfg["has_touch"])

    origin = f"https://playtest-{secrets.token_hex(16)}.invalid"
    target_url = f"{origin}/index.html"

    input_log: list[dict[str, Any]] = []
    screenshots: list[dict[str, Any]] = []
    console_errors: list[dict[str, Any]] = []
    console_warnings: list[dict[str, Any]] = []
    page_errors: list[str] = []
    blocked_requests: list[dict[str, str]] = []
    dialogs_dismissed: list[dict[str, str]] = []
    blocked_popups = 0
    seen_popup_ids: set[int] = set()
    snapshot_ever_provided = False
    prev_grid: bytes | None = None
    held_keys: list[str] = []
    t_start = time.monotonic()

    def rel_ms() -> int:
        return int(round((time.monotonic() - t_start) * 1000))

    def log_input(kind: str, **details: Any) -> None:
        entry = {"t_ms": rel_ms(), "action": kind, **details}
        append_bounded(input_log, entry, limit=200)

    context = browser.new_context(
        viewport={"width": width, "height": height},
        screen={"width": width, "height": height},
        device_scale_factor=1,
        is_mobile=is_mobile,
        has_touch=has_touch,
        offline=True,
        service_workers="block",
        accept_downloads=False,
        bypass_csp=False,
        permissions=[],
        java_script_enabled=True,
    )
    context.set_default_timeout(6000)
    context.set_default_navigation_timeout(12000)

    try:
        page = context.new_page()
        profile_deadline = min(global_deadline, time.monotonic() + PROFILE_WALL_TIMEOUT_S)

        def on_extra_page(pg: Any) -> None:
            nonlocal blocked_popups
            if pg != page and id(pg) not in seen_popup_ids:
                seen_popup_ids.add(id(pg))
                blocked_popups += 1
                try:
                    pg.close()
                except Exception:
                    pass

        context.on("page", on_extra_page)
        page.on("popup", on_extra_page)

        def on_dialog(dialog: Any) -> None:
            append_bounded(
                dialogs_dismissed,
                {"type": trunc(dialog.type, 32), "message": trunc(dialog.message, 200)},
            )
            try:
                dialog.dismiss()
            except Exception:
                pass

        page.on("dialog", on_dialog)

        def on_console(msg: Any) -> None:
            mtype = msg.type
            if mtype == "error":
                loc = msg.location or {}
                append_bounded(
                    console_errors,
                    {
                        "text": trunc(msg.text),
                        "line": loc.get("lineNumber"),
                    },
                )
            elif mtype == "warning":
                append_bounded(console_warnings, {"text": trunc(msg.text)})

        page.on("console", on_console)
        page.on("pageerror", lambda err: append_bounded(page_errors, trunc(err)))
        page.on("crash", lambda: append_bounded(page_errors, "Renderer page crashed"))

        def handle_route(route: Any) -> None:
            req = route.request
            if (
                req.url == target_url
                and req.method == "GET"
                and req.is_navigation_request()
                and req.frame == page.main_frame
            ):
                route.fulfill(
                    status=200,
                    content_type="text/html; charset=utf-8",
                    headers={
                        "Content-Security-Policy": RESTRICTIVE_CSP,
                        "Permissions-Policy": PERMISSIONS_POLICY,
                        "Cache-Control": "no-store",
                        "X-Content-Type-Options": "nosniff",
                        "Cross-Origin-Opener-Policy": "same-origin",
                        "Cross-Origin-Resource-Policy": "same-origin",
                    },
                    body=html_bytes,
                )
            else:
                append_bounded(
                    blocked_requests,
                    {
                        "method": trunc(req.method, 16),
                        "resource_type": trunc(req.resource_type, 24),
                        "url": trunc(req.url, 240),
                    },
                )
                route.abort("blockedbyclient")

        context.route("**/*", handle_route)
        page.add_init_script(INIT_LOCKDOWN_JS + CANVAS_TEXT_JS)

        cdp = context.new_cdp_session(page) if has_touch else None

        def wait_ms(ms: int, record: bool = True) -> None:
            check_deadline(profile_deadline, f"{profile_name}:wait")
            if ms > 0:
                page.wait_for_timeout(ms)
            if record:
                log_input("wait", ms=ms)

        def do_tap(fx: float, fy: float, hint: str | None = None) -> None:
            check_deadline(profile_deadline, f"{profile_name}:tap")
            px = to_px(fx, width)
            py = to_px(fy, height)
            if has_touch:
                page.touchscreen.tap(px, py)
                mode = "touch_tap"
            else:
                page.mouse.click(px, py)
                mode = "mouse_click"
            extra: dict[str, Any] = {"x": round(fx, 4), "y": round(fy, 4), "px": px, "py": py, "via": mode}
            if hint:
                extra["target_hint"] = hint
            log_input("tap", **extra)

        def do_drag(x1: float, y1: float, x2: float, y2: float, ms: int, steps: int) -> None:
            check_deadline(profile_deadline, f"{profile_name}:drag")
            px1, py1 = to_px(x1, width), to_px(y1, height)
            px2, py2 = to_px(x2, width), to_px(y2, height)
            step_delay = ms / max(1, steps)
            if has_touch and cdp is not None:
                cdp.send(
                    "Input.dispatchTouchEvent",
                    {"type": "touchStart", "touchPoints": [{"x": px1, "y": py1, "id": 1}]},
                )
                for i in range(1, steps + 1):
                    check_deadline(profile_deadline, f"{profile_name}:touch_drag")
                    if step_delay >= 1:
                        page.wait_for_timeout(step_delay)
                    cx = round(px1 + (px2 - px1) * (i / steps), 1)
                    cy = round(py1 + (py2 - py1) * (i / steps), 1)
                    cdp.send(
                        "Input.dispatchTouchEvent",
                        {"type": "touchMove", "touchPoints": [{"x": cx, "y": cy, "id": 1}]},
                    )
                cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
                via = "touch_drag"
            else:
                page.mouse.move(px1, py1)
                page.mouse.down()
                for i in range(1, steps + 1):
                    check_deadline(profile_deadline, f"{profile_name}:mouse_drag")
                    if step_delay >= 1:
                        page.wait_for_timeout(step_delay)
                    cx = round(px1 + (px2 - px1) * (i / steps), 1)
                    cy = round(py1 + (py2 - py1) * (i / steps), 1)
                    page.mouse.move(cx, cy)
                page.mouse.up()
                via = "mouse_drag"
            log_input(
                "drag",
                x1=round(x1, 4),
                y1=round(y1, 4),
                x2=round(x2, 4),
                y2=round(y2, 4),
                ms=ms,
                steps=steps,
                via=via,
            )

        def do_down(key: str) -> None:
            check_deadline(profile_deadline, f"{profile_name}:down")
            page.keyboard.down(key)
            if key not in held_keys:
                held_keys.append(key)
            log_input("down", key=key)

        def do_up(key: str) -> None:
            check_deadline(profile_deadline, f"{profile_name}:up")
            page.keyboard.up(key)
            if key in held_keys:
                held_keys.remove(key)
            log_input("up", key=key)

        def do_press(key: str, ms: int) -> None:
            check_deadline(profile_deadline, f"{profile_name}:press")
            page.keyboard.press(key, delay=ms)
            log_input("press", key=key, ms=ms)

        def capture_step(step_slug: str) -> None:
            nonlocal prev_grid, snapshot_ever_provided
            check_deadline(profile_deadline, f"{profile_name}:screenshot:{step_slug}")
            try:
                page.evaluate(SETTLE_RAF_JS)
            except Exception:
                pass
            idx = len(screenshots) + 1
            fname = f"{profile_name}-{idx:02d}-{step_slug}.png"
            png_bytes = page.screenshot(type="png", full_page=False)
            safe_write_bytes(out_dir, fname, png_bytes)
            stats, prev_grid = analyze_png(png_bytes, prev_grid)

            layout: dict[str, Any] | None = None
            try:
                layout = page.evaluate(LAYOUT_INSPECT_JS)
            except Exception as exc:
                append_bounded(page_errors, f"Layout check failed: {trunc(exc)}")

            snap_value: Any = None
            snap_truncated = False
            try:
                snap_res = page.evaluate(SNAPSHOT_JS)
                if isinstance(snap_res, dict) and snap_res.get("provided"):
                    snapshot_ever_provided = True
                    if not snap_res.get("ok", False):
                        err_txt = snap_res.get("error") or "window.testSnapshot() threw an error"
                        append_bounded(page_errors, f"window.testSnapshot(): {trunc(err_txt)}")
                    else:
                        snap_truncated = bool(snap_res.get("truncated"))
                        raw_json = snap_res.get("raw")
                        if isinstance(raw_json, str):
                            if snap_truncated:
                                snap_value = {"_truncated_json_prefix": raw_json}
                            else:
                                try:
                                    snap_value = json.loads(raw_json)
                                except Exception:
                                    snap_value = raw_json
            except Exception as exc:
                append_bounded(page_errors, f"Snapshot read failed: {trunc(exc)}")

            shot_entry: dict[str, Any] = {
                "step": step_slug,
                "file": fname,
                **stats,
                "layout": layout,
                "test_snapshot": snap_value,
            }
            if snap_truncated:
                shot_entry["test_snapshot_truncated"] = True
            screenshots.append(shot_entry)
            log_input("screenshot", step=step_slug, file=fname)

        check_deadline(profile_deadline, f"{profile_name}:goto")
        page.goto(target_url, wait_until="load")

        if custom_actions is None:
            # 1) Intro
            wait_ms(260)
            capture_step("intro")

            # 2) Start
            controls: dict[str, Any] = {}
            try:
                controls = page.evaluate(FIND_CONTROLS_JS) or {}
            except Exception:
                controls = {}
            start_btn = controls.get("startBtn") if isinstance(controls, dict) else None

            if isinstance(start_btn, dict):
                do_tap(float(start_btn["fx"]), float(start_btn["fy"]), hint=start_btn.get("label") or "button")
            elif has_touch:
                do_tap(0.5, 0.5, hint="viewport_center")
            else:
                do_tap(0.5, 0.5, hint="viewport_center")
                do_press("Enter", 45)
                wait_ms(60)
                do_press("Space", 45)

            wait_ms(260)
            capture_step("start")

            # 3) Play (keyboard on desktop, touch on mobile)
            if not has_touch:
                for key, hold in (("ArrowRight", 160), ("ArrowUp", 120)):
                    do_down(key)
                    wait_ms(hold)
                    do_up(key)
                do_press("Space", 80)
                for key, hold in (("KeyD", 140), ("KeyW", 100)):
                    do_down(key)
                    wait_ms(hold)
                    do_up(key)
                wait_ms(120)
            else:
                post_start_controls: dict[str, Any] = {}
                try:
                    post_start_controls = page.evaluate(FIND_CONTROLS_JS) or {}
                except Exception:
                    post_start_controls = {}
                act_btns = (
                    post_start_controls.get("actionBtns")
                    if isinstance(post_start_controls, dict)
                    else None
                ) or []
                for btn in act_btns[:2]:
                    if isinstance(btn, dict):
                        do_tap(float(btn["fx"]), float(btn["fy"]), hint=btn.get("label") or "touch_control")
                        wait_ms(110)
                do_tap(0.65, 0.55, hint="playfield")
                wait_ms(110)
                do_drag(0.25, 0.65, 0.78, 0.50, ms=240, steps=10)
                wait_ms(90)
                do_tap(0.50, 0.45, hint="playfield")
                wait_ms(140)

            capture_step("play")
        else:
            for act in custom_actions:
                atype = act["type"]
                if atype == "press":
                    do_press(act["key"], act["ms"])
                elif atype == "down":
                    do_down(act["key"])
                elif atype == "up":
                    do_up(act["key"])
                elif atype == "tap":
                    do_tap(act["x"], act["y"])
                elif atype == "drag":
                    do_drag(act["x1"], act["y1"], act["x2"], act["y2"], act["ms"], act["steps"])
                elif atype == "wait":
                    wait_ms(act["ms"])
                elif atype == "screenshot":
                    capture_step(act["name"])

            if not screenshots:
                capture_step("final")

        for k in list(held_keys):
            try:
                page.keyboard.up(k)
            except Exception:
                pass
        held_keys.clear()

    except Exception as exc:
        append_bounded(page_errors, f"Runner error ({profile_name}): {trunc(exc)}")
    finally:
        try:
            context.close()
        except Exception:
            pass

    unique_hashes = {s.get("sha256_16") for s in screenshots if s.get("sha256_16")}
    blank_files = [s["file"] for s in screenshots if s.get("looks_blank")]
    clipped_files = [
        s["file"]
        for s in screenshots
        if isinstance(s.get("layout"), dict)
        and (
            (isinstance(s["layout"].get("primary_canvas"), dict) and s["layout"]["primary_canvas"].get("clipped"))
            or (
                isinstance(s["layout"].get("viewport_overflow"), dict)
                and (
                    s["layout"]["viewport_overflow"].get("x", 0) > 2
                    or s["layout"]["viewport_overflow"].get("y", 0) > 2
                )
            )
        )
    ]

    snap_reprs = [
        json.dumps(s.get("test_snapshot"), sort_keys=True)
        for s in screenshots
        if s.get("test_snapshot") is not None
    ]
    snapshot_changed = len(set(snap_reprs)) > 1 if snapshot_ever_provided and len(snap_reprs) >= 2 else None

    observations: dict[str, Any] = {
        "screenshot_count": len(screenshots),
        "unique_screenshots": len(unique_hashes),
        "blank_screenshots": blank_files,
        "clipped_or_overflow_screenshots": clipped_files,
        "text_overflow_screenshots": [
            s["file"] for s in screenshots
            if ((s.get("layout") or {}).get("primary_canvas") or {}).get("text_overflow")
        ],
        "snapshot_changed_across_steps": snapshot_changed,
    }
    if custom_actions is None and len(screenshots) >= 3:
        observations["frame_changed_on_start"] = bool(screenshots[1].get("changed_from_prev"))
        observations["frame_changed_on_play"] = bool(screenshots[2].get("changed_from_prev"))

    return {
        "viewport": {
            "width": width,
            "height": height,
            "is_mobile": is_mobile,
            "has_touch": has_touch,
        },
        "test_snapshot_provided": snapshot_ever_provided,
        "observations": observations,
        "screenshots": screenshots,
        "input_log": input_log,
        "console_errors": console_errors,
        "console_warnings": console_warnings,
        "page_errors": page_errors,
        "blocked_requests": blocked_requests,
        "blocked_popups": blocked_popups,
        "dialogs_dismissed": dialogs_dismissed,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qwen-playtest.cmd",
        description=(
            "Offline sandboxed headless Chromium verification tool for a single self-contained HTML game. "
            "Captures desktop (1280x720) and mobile (390x844) screenshots and writes report.json."
        ),
        epilog=HELP_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("html", help="Path to a single local self-contained .html/.htm game file (<= 8 MiB)")
    parser.add_argument("out_dir", help="Dedicated output folder for PNG screenshots and report.json (e.g. qa)")
    parser.add_argument(
        "--actions",
        metavar="ACTIONS_JSON",
        default=None,
        help="Optional bounded JSON file specifying custom press/down/up/tap/drag/wait/screenshot steps",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        return 0 if code == 0 else 2

    try:
        html_path, html_bytes = load_html_input(args.html)
        custom_plan = load_custom_actions(args.actions) if args.actions else None
        out_dir = prepare_out_dir(args.out_dir, html_path)
    except UsageValidationError as exc:
        print(f"qwen-playtest: error: {exc}", file=sys.stderr)
        return 2

    from playwright.sync_api import sync_playwright

    active_profiles = list(PROFILES.keys()) if custom_plan is None else [p for p in PROFILES if p in custom_plan]

    profile_reports: dict[str, Any] = {}
    launch_error: str | None = None

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                headless=True,
                chromium_sandbox=True,
                timeout=25000,
                args=[
                    "--disable-extensions",
                    "--disable-background-networking",
                    "--disable-sync",
                    "--disable-default-apps",
                    "--no-first-run",
                    "--mute-audio",
                    "--block-new-web-contents",
                ],
            )
            global_deadline = time.monotonic() + TOTAL_WALL_TIMEOUT_S
            try:
                for pname in active_profiles:
                    p_actions = custom_plan[pname] if custom_plan is not None else None
                    profile_reports[pname] = run_profile(
                        browser=browser,
                        profile_name=pname,
                        cfg=PROFILES[pname],
                        html_bytes=html_bytes,
                        out_dir=out_dir,
                        custom_actions=p_actions,
                        global_deadline=global_deadline,
                    )
            finally:
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception as exc:
        launch_error = trunc(exc)

    total_shots = sum(len(r["screenshots"]) for r in profile_reports.values())
    total_page_errors = sum(len(r["page_errors"]) for r in profile_reports.values()) + (1 if launch_error else 0)
    total_console_errors = sum(len(r["console_errors"]) for r in profile_reports.values())
    total_blocked = sum(len(r["blocked_requests"]) for r in profile_reports.values())

    warnings: list[str] = []
    if launch_error:
        warnings.append(f"browser_error: {launch_error}")
    for pname, rep in profile_reports.items():
        obs = rep["observations"]
        if obs["blank_screenshots"]:
            warnings.append(f"{pname}: blank/uniform frame(s) detected: {', '.join(obs['blank_screenshots'])}")
        if obs["screenshot_count"] >= 2 and obs["unique_screenshots"] <= 1:
            warnings.append(f"{pname}: all {obs['screenshot_count']} screenshots are identical (screen did not change)")
        elif custom_plan is None and obs.get("frame_changed_on_play") is False:
            warnings.append(f"{pname}: play screenshot unchanged from start screenshot (check input handling)")
        if obs["clipped_or_overflow_screenshots"]:
            warnings.append(
                f"{pname}: viewport overflow or canvas clipping in {', '.join(obs['clipped_or_overflow_screenshots'])}"
            )
        if obs["text_overflow_screenshots"]:
            warnings.append(
                f"Check {pname} for cut-off canvas text in {', '.join(obs['text_overflow_screenshots'])}. "
                "See layout.primary_canvas.text_overflow in report.json for text and edges in CSS pixels."
            )
        if rep["test_snapshot_provided"] and obs["snapshot_changed_across_steps"] is False:
            warnings.append(f"{pname}: window.testSnapshot() returned identical state across steps")
        if rep["blocked_requests"]:
            warnings.append(
                f"{pname}: {len(rep['blocked_requests'])} external/subresource request(s) aborted (game must be self-contained)"
            )
        if rep["console_errors"]:
            warnings.append(f"{pname}: {len(rep['console_errors'])} console.error message(s) logged")

    exit_code = 1 if total_page_errors > 0 or total_shots == 0 else 0

    report: dict[str, Any] = {
        "tool": TOOL_ID,
        "html_file": str(html_path),
        "out_dir": str(out_dir),
        "mode": "custom" if custom_plan is not None else "default",
        "run_completed": launch_error is None,
        "exit_code": exit_code,
        "has_page_errors": total_page_errors > 0,
        "totals": {
            "screenshots": total_shots,
            "page_errors": total_page_errors,
            "console_errors": total_console_errors,
            "blocked_requests": total_blocked,
        },
        "warnings": warnings,
        "verification_note": (
            "Zero JS exceptions is NOT a pass verdict. Inspect the PNG screenshots, "
            "frame change ratios, layout overflow checks, and testSnapshot state in this report "
            "to verify actual visual hierarchy, readability, controls, and gameplay rules."
        ),
        "profiles": profile_reports,
    }
    if launch_error:
        report["launch_error"] = launch_error

    report_bytes = (json.dumps(report, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    safe_write_bytes(out_dir, "report.json", report_bytes)

    shot_names = [s["file"] for r in profile_reports.values() for s in r["screenshots"]]
    print(
        f"qwen-playtest: wrote {len(shot_names)} screenshot(s) and report.json to {out_dir} "
        f"(page_errors={total_page_errors}, console_errors={total_console_errors}, warnings={len(warnings)})"
    )
    if shot_names:
        print("  screenshots: " + ", ".join(shot_names))
    if warnings:
        for w in warnings:
            print(f"  warning: {w}")
    if total_page_errors == 0:
        print("  note: no uncaught page errors; inspect screenshots and report.json to verify gameplay.")
    else:
        print("  error: uncaught page error(s) recorded in report.json.", file=sys.stderr)

    return exit_code


def run_cli() -> int:
    # An unresponsive renderer can block synchronous page.evaluate, including its own JS timers.
    # Closing this CLI's pipes also tells our private Playwright driver to close its browser.
    def stop_stalled_run() -> None:
        try:
            os.write(2, b"qwen-playtest: wall time exceeded. Browser output may be incomplete.\n")
        finally:
            os._exit(1)

    timer = threading.Timer(TOTAL_WALL_TIMEOUT_S, stop_stalled_run)
    timer.daemon = True
    timer.start()
    try:
        return main()
    finally:
        timer.cancel()


if __name__ == "__main__":
    raise SystemExit(run_cli())
