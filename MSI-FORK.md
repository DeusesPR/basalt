# MSI fork: Basalt for one machine, one model

This is a private fork of Basalt v0.7.3 (branch `msi-5080`). Upstream's contribution rules in CONTRIBUTING.md (support every GPU
and model, one fast path, no per-user flags) do NOT apply here. This fork serves exactly one setup and may delete everything else.

## The one target
- Machine: MSI, RTX 5080 16 GB (sm_120), 32 GB RAM, Windows 11, NVMe SSD (KLEVV C910G 2 TB, about 1.5 GB/s sequential).
- Model: svpak's uncensored Qwen4-35B-A3B, STQ 2.25 bpw, file `C:\LocalAI\bench\basalt-model\Qwen4-35B-A3B-orcarouter-abl-STQ-2.25bpw.basalt` (23.75 GB). Read-only: never edit, move or rewrite it.
- Used through the "Qwen gate" (C:\LocalAI\qwen-gate.exe) as an OpenAI API at http://127.0.0.1:19090/v1, model "qwen4", for T3 Code / OpenCode agent work: tool calls, vision, long context, no refusals.
- Today's launch flags (from the live qwen-gate.cfg): `--max-running 1 --max-context 131072 --kv nvfp4 --ple-io direct --drafter mtp --ram-reserve-mib 4096 --reasoning-effort low --vision dynamic --vram-reserve-mib 8400`.

## Main goal: free system RAM
Stock Basalt keeps most of the experts that do not fit on the card in a pinned host copy (docs say 11.5 to 13.6 GiB of host RAM with
`--ple-io direct`; the live gate also assumes about 14 GB). With 32 GB total and other AI tools running beside it, that is the cost
to cut. Success = the same answers at the same or better speed while the Qwen process holds clearly less RAM (target: under 6 GiB
private/locked, stretch goal lower), and a fast unload that gives back everything.
Ideas to test, not facts (read the code and measure before trusting any of them): file-mapped experts instead of a pinned copy
(`--mmap-experts` exists for Flash-Next only, see `src/core/expert_source.cpp`, `src/models/qwen4exp/load/sources.cpp`);
a small hot-expert cache chosen from the shipped profile (`data/profiles/qwen4exp-40x256.prof`); putting more experts on the
card by trimming other VRAM (vision tower loaded only on demand, smaller drafter, KV in `--kv-resident` mode); reading cold experts
from the SSD with direct I/O; a smaller `ram-reserve` handshake with the gate; removing code for every other model and GPU.
Rule for the RAM claim: measure private working set AND locked/pinned memory (Windows `Get-Process` WorkingSet, PrivateMemorySize64, plus
the engine's own start log "RAM floor" lines) before and after, same prompt, same context, cold start.

## Hard rules
1. **Never touch the live setup.** Do not edit, stop, restart or replace anything in `C:\LocalAI` (qwen-gate, its cfg, basalt-engine,
   bench\basalt, bench\basalt-model) or the "Qwen4 Gate" scheduled task. Read it freely. All builds go to `C:\Projects\basalt-msi\build`.
2. **Test on a side port** (for example 18080) with `basalt.exe` built from this fork, never on 19090/19095. Only one model-sized process fits in
   RAM/VRAM at once: check `http://127.0.0.1:19090/gate/status` first. If the live Qwen is loaded, ask the gate to unload it
   (`POST /gate/unload`; that endpoint is the gate's own documented control) or wait, then run the test, then leave the card free.
   Never leave a test engine running when you finish.
3. **Swap into live only with the owner's say-so.** The way: copy the built engine folder to `C:\LocalAI\bench\basalt-msi-<date>`, change
   `engine=`/args in a copy of `qwen-gate.cfg`, keep `qwen-gate.cfg.basalt-active` as the way back. Propose it; do not do it unasked.
4. Quality gate before any RAM win counts: greedy outputs identical to the stock v0.7.3 build on the fixed prompt set (see `MSI-WORK\prompts`),
   tool-call and vision smoke tests pass, no refusal regressions. A change that alters numerics needs a measured KLD/top-1 note.
5. **No push, no PR, no publish anywhere** (GitHub, HF) without the owner's approval. No amends or force-pushes: new commits only.
   Plain commit messages in the style `area: what it does`; **no Co-Authored-By or "Generated with" lines**.
6. Keep measurements and scratch outside the repo, in `C:\Projects\basalt-msi-work` (called MSI-WORK above): baseline numbers, logs, prompt set.
7. The owner is not technical. Report in plain language: what changed, the RAM number before and after, whether anything got slower. Make the
   technical calls yourself; ask only for things only the owner can decide (swapping into the live setup, installs, accounts).

## Toolchain state (checked 2026-12-15)
Present: git, Python 3.12, MSVC cl 14.44 (in C:\SlothMod\tools\msvc, not a normal VS install), Node. **Missing: CUDA 13 toolkit (nvcc), CMake, Ninja.**
Basalt builds with CUDA 13 + CMake 3.24+ + Ninja + an x64 VS 2022 prompt (docs/building.md, docs/platforms.md#building-on-windows). Installing these
is the first task and needs the owner's go-ahead (CUDA is a multi-GB install). Until then, work that needs no build: reading the code, designing the
change, writing the baseline measurement scripts, capturing today's RAM numbers from the stock `basalt.exe` in `C:\LocalAI\bench\basalt` on a side port.
A prebuilt stock `basalt.exe` (v0.7.3, same source as this tree) is in `C:\LocalAI\bench\basalt\basalt-v0.7.3-windows-x64\bin` and can be used as the A side of A/B tests.

## Orchestration (T3 Code)
Work in this project is meant to be split across the owner's models, each in its own worktree/thread, one writer per set of files:
Claude Code and Codex for engine code and review, Antigravity/Gemini and Grok for read-only research and second opinions, and the
local Qwen4 (via OpenCode, model "This PC (Qwen4)") only for small jobs, since a test engine and the live Qwen cannot both be loaded.
Suggested split: (a) baseline + measurement harness, (b) RAM design from the code, (c) implementation, (d) quality/parity checks, (e) cleanup of unneeded models/GPUs.

## Status (2026-12-15)
- Toolchain: built without admin rights, see C:\Projects\tools (buildenv.cmd, configure.cmd, build.cmd). CUDA 13.5 from NVIDIA's
  redist zips, cmake/ninja from pip, the portable MSVC reached through C:\Projects\tools\vs (nvcc refuses it otherwise:
  "Host compiler targets unsupported OS"). Fork venv: .venv (requirements.txt). Built output: bin\.
- Live since 2026-12-15 08:40 ("msi2", owner delegated the call to me plus a four-model council, see
  C:\Projects\basalt-msi-work\council): C:\LocalAI\bench\basalt-msi-20261215-2 via basalt-engine-msi2.exe, args = msi1 with
  `--vram-reserve-mib 1000` (was 8400), gate vram_ceiling_mib 15200, yield_extra_vram_mib 1500. Way back:
  C:\LocalAI\SWITCH-BACK-TO-MSI1.cmd (qwen-gate.cfg.before-msi2). msi1 (01:35-08:40) was reserve 8400, 36% of experts on the card.
- msi2 results: all 10240 experts on the card (zero-doorbell graph), code/reason decode ~2x (write_code 201 -> 491, reason
  381 -> 586), 134k prompt 22.0 s -> 13.7 s, decode after it 114 -> 227-282 tok/s; 249,865-token prompt keeps 10240/10240 slots
  at reserve 1000 (1500 evicts 294 at 232k, decode 179 vs 236). Load 27-36 s -> 15-20 s: the loader read the mapped pack
  unbuffered, which NTFS serializes (queue depth 1); cached reads load the cards' share in 6 s (commit f52eb0b6b), and the
  start-up warm-up is capped at 4096 tokens (b52fa7769). Outputs identical to msi1/stock-at-100% on the fixed prompts.
- RAM results (msi1, still true for msi2; C:\Projects\basalt-msi-work\logs, scripts\compare.py): stock holds 12-13 GiB (8.8 locked experts + 3.7 private);
  live holds about 4 GiB that cannot be reclaimed (1.2 locked + 2.8 private) plus reclaimable file cache. With a 10 GiB RAM
  hog stock stopped every request (RAM guard); the fork kept answering at 85-95% speed. Speed otherwise within run-to-run
  noise (which is large: use medians and back-to-back runs). 134,545-token prompt at 262144 context: read in 21 s.
- Stock is not deterministic run to run on open-ended greedy prompts (see BASELINE-SUMMARY.md); gate on the stable ones.
- Live since 2026-12-15 09:53 ("msi3"): native embedding table (515 MiB) moved to VRAM (`f65747759`) and `--checkpoint-pool-mib 384`. Way back: `C:\LocalAI\SWITCH-BACK-TO-MSI2.cmd`.
- Staged and ABBA-verified on side port 18080 (2026-12-15, "msi4", four-model 2-round council in `C:\Projects\basalt-msi-work\council\rev-r1-*` and `rev-r2-*`, swap script staged in `C:\Projects\basalt-msi-work\msi4\swap_msi4.ps1`, awaiting owner say-so):
  - **RAM (-1.00 GiB unreclaimable pinned complement, 0 MiB locked):** skips the 1 GiB CUDA-pinned cache complement whenever all 10240 experts fit in VRAM; `basalt.exe` resident working set after prompts + 2048x2048 image is **2.67 GiB** (`2444 MiB` private, `0 MiB` locked), down from `8.01 GiB` total working set in MSI3 and `12-13 GiB` stock. Lowered `--ram-reserve-mib` from `4096` to `2048` so a 10 GiB RAM hog (~3.8 GiB free RAM) no longer triggers false `RAM low` request stops (`gen_rust` 319 tok/s, 26k `agent_code_read` 226 tok/s under 10 GiB hog).
  - **Lossless conversation persistence across unloads:** `basalt-engine-msi4.exe` keeps a lightweight `python -m serve.server --lazy` router warm (0 MiB VRAM when unloaded) and watches `qwen-gate`'s `TerminateProcess` via an anonymous-pipe `--guard` helper that triggers graceful `POST /unload` (`QUIT` with `stale=1` exact exit flush to `C:\LocalAI\cache\qwen-conv` + 77.1 MiB `ple_row_cache.bin`). In ABBA testing (`msi4-abba-results.json`), resuming a 40,616-token coding session after a full unload dropped from **8.59 s** (full re-read in MSI3) to **0.36 s** (**23.6x faster**, bitwise-identical SHA-256).
  - **Faster cold start, reload, and loan refills:** disk-cached `--list-flags`/`--gpu-plan`, direct Python `--lazy` launch, deferred vision start-up encode, single 1..8 solo CUDA graph set (-48 MiB VRAM), 1-pass 1025-token repeating warm-up with PLE cache bypass, own-first prompt buffers (`reserve + 240 MiB` floor, 2.1x faster short-prompt TTFT), and multi-threaded file-order `Loader` bulk refills (`vision` cold TTFT 10.09 s -> 1.52 s; 26k `agent_code_read` ABBA TTFT 5.22 s -> 4.71 s; wrapper cold load 19.23 s -> 12.98 s; warm reload 16.12 s -> 11.68 s). 7/7 exact greedy SHA-256 parity on `prompts.json` vs `live-msi3-prompts.json`.
  - **GPU sharing fixes (staged in `swap_msi4.ps1` + `basalt-engine-msi4.cs`):** direct `nvml.dll` VRAM check (<1 ms), respects `--n-cpu-moe` on shared reloads, `share_full_vram_mib=13200` (was stale `7700`), `yield_extra_vram_mib=900`, `check_seconds=3`, `need_free_ram_mib=4500`.
