# Contributing

Contributions that improve speed, lower Windows/Linux RAM or VRAM overhead, smooth out desktop GPU coexistence, or expand 16 GB Blackwell model support are welcome!

## What Every PR Should Include

1. **Clear measurement:** Report before/after numbers on a side port (cold load / warm reload time, `basalt.exe` private & locked RAM working set, and ABBA-ordered prompt prefill & generation tok/s at a recorded GPU power limit).
2. **Quality verification:** Confirm greedy output parity on fixed prompts, tool calls, and dynamic vision/video (or include a measured KLD/top-1 comparison if a change intentionally alters numerical rounding).
3. **Clean commits:** Use concise commit titles (`area: what changed`), avoid personal paths or hardcoded usernames, and keep changes focused.

See the **Open Ideas for Contributors** section in [README.md](README.md) for high-impact places to jump in.
